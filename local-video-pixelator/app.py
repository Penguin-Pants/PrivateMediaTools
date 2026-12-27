"""One private, local editing session on loopback."""

import bisect
import errno
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

try:
    import uvicorn
    from fastapi import FastAPI, HTTPException, Request, Response
    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import FileResponse, JSONResponse
    from pydantic import BaseModel, Field
    from starlette.exceptions import HTTPException as StarletteHTTPException

    import jobfile
    import recovery
    from media import Clip, Notice, SpaceNeeded, export, run, video
    from quicktime import MovieError
    from tracking import full_range_detector

except (ImportError, OSError):
    if __name__ == "__main__":
        sys.exit(
            "Pixelator is missing required files. Repeat the setup steps in README.md and try again."
        )
    raise

PAGE = "local-video-pixelator-index.html"
DESIGN = Path(__file__).with_name("design")
# Windows can map .css to a wrong type, so the types are fixed here.
DESIGN_TYPES = {".css": "text/css", ".woff2": "font/woff2"}
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
token = secrets.token_urlsafe(32)
origin = ""
clips = []
lock = threading.RLock()
app.state.job = jobfile.from_environment()  # the folder of the job from the launcher
cancel = threading.Event()
queue = []  # videos that the queue scans, in order
queue_stop = threading.Event()
queue_running = False
queue_progress = 0
foreground = threading.Event()  # set while the editor itself scans a video
job = {"busy": False, "progress": 0, "message": "Choose Open video to begin."}
last = time.monotonic()


@dataclass
class Waiting:
    """One video of the scan queue."""

    id: str
    name: str
    path: (
        Path | None
    )  # None for a video of the open job. The job names its current file.
    state: str = "waiting"  # then scanning, and ready, failed, stopped or saved


class Edit(BaseModel):
    index: int = Field(ge=0, default=0)
    frame: int = Field(ge=0, default=0)
    block: int = Field(ge=4, le=128, default=32)
    track: int = Field(ge=0, default=0)
    offset: int = Field(ge=0, le=2**31 - 1, default=0)
    end: int | None = Field(ge=0, default=None)
    revision: str | None = None
    item: str | None = None
    box: tuple[float, float, float, float] | None = None


SESSION = "This session is unavailable. Reopen Pixelator to start a new one."
UNEXPECTED = "Pixelator could not finish that action. Try again or reopen the app."
STARTUP = (
    "Pixelator could not start. Check the installation instructions and try again."
)
BROWSER = "The editor could not open. Enable a supported browser and restart Pixelator."

STAGES = {
    "Checking compatibility": "Checking that sound and other tracks can be preserved",
    "Recovering timing": "Correcting track timing without repeating pixelation",
    "Encoding": "Applying pixelation",
    "Encoding on the graphics card": "Applying pixelation with the graphics card",
    "Remuxing": "Combining the video with its original sound and other tracks",
    "Repairing track headers": "Restoring video details",
    "Copying tags": "Copying the original video details",
    "Copying": "Copying the video without pixelation",
    "Verifying tracks and frames": "Checking the picture, sound and timing",
    "Comparing metadata and dates": "Checking video details and file dates",
    "Publishing verified output": "Saving the finished video",
}
REASONS = {
    "Late first detection": "Check the frames before this face was first seen.",
    "Scene changed": "The scene changed. Check whether the face appears again.",
    "Track lost": "Tracking stopped. Add a box if the face is still visible.",
    "Long gap since detection": "The face has been hard to see. Check that the box still covers it.",
    "Faces crossing": "Two faces came close. Check that the box stayed on the right person.",
    "Ambiguous match": "The faces were hard to tell apart. Check which person is covered.",
    "Detection gap": "The face briefly disappeared. Check the boxes between sightings.",
    "Conflicting motion": "The face may have changed direction. Check the box position.",
    "No reliable motion": "The box stayed in place. Add a box if the face moved.",
}


def public_error(exc, action):
    if isinstance(exc, (Notice, SpaceNeeded)):
        return exc.message
    if isinstance(exc, jobfile.JobError):
        return str(exc)
    if isinstance(exc, MovieError):
        return "Some video details could not be preserved. Try a fresh copy of the original."
    if isinstance(exc, FileExistsError):
        return "A file with this name already exists in pixelated. Move or rename that copy before exporting again."
    if isinstance(exc, PermissionError):
        return "Access was denied. Close other apps using the video and check your folder permissions."
    if isinstance(exc, FileNotFoundError):
        return "A required file is missing. Check that the original is still there and the app is fully installed."
    if isinstance(exc, OSError) and (
        exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) in (39, 112)
    ):
        return "The drive ran out of space. Free up space on the video and system drives, then try again."
    return {
        "pick": "The file picker could not open. Restart Pixelator and choose a video again.",
        "open": "The video could not be scanned. Check that it plays and try a fresh MP4 or MOV copy.",
        "export": "The export could not finish. Check that the original plays and the folder is writable, then retry.",
        "follow": "Tracking stopped. Try drawing a box on a clearer frame.",
        "preview": "This frame could not be shown. Try a nearby frame or reopen the video.",
        "report": "The comparison could not be opened. Try opening the report again.",
    }.get(action, UNEXPECTED)


class PublicHTTP(HTTPException):
    """Only these application-authored messages may reach the client."""


def problem(status, message):
    return JSONResponse(
        {"message": message},
        status_code=status,
        headers={"Cache-Control": "no-store", "X-Editor-Notice": "1"},
    )


@app.exception_handler(StarletteHTTPException)
async def http_problem(request, exc):
    if isinstance(exc, PublicHTTP):
        return problem(exc.status_code, exc.detail)
    return problem(
        exc.status_code,
        "This page or action is unavailable. Open the editor from Pixelator.",
    )


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    return problem(422, "The selection is invalid. Refresh the editor and try again.")


class PickerTimeout(InterruptedError):
    pass


@app.middleware("http")
async def guard(request: Request, call_next):
    global last
    if request.headers.get("host") != origin.removeprefix("http://"):
        return problem(403, SESSION)
    if request.method != "GET":
        if request.headers.get("origin") != origin or not secrets.compare_digest(
            request.headers.get("x-session", "").encode(), token.encode()
        ):
            return problem(403, SESSION)
        # The list of scanned videos stays while its page is open.
        if request.url.path != "/status" or queue:
            last = time.monotonic()
    try:
        response = await call_next(request)
    except Exception as exc:  # noqa: BLE001 - prevent framework diagnostics in responses
        return problem(
            500,
            public_error(exc, "report" if request.url.path == "/report" else "request"),
        )
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src blob: data:; connect-src 'self'; frame-ancestors 'none'",
        }
    )
    return response


@app.get("/" + PAGE)
def page():
    return FileResponse(Path(__file__).with_name(PAGE))


@app.get("/design/{name:path}")
def design(name: str):
    for path in DESIGN.rglob("*"):
        if path.suffix in DESIGN_TYPES and path.relative_to(DESIGN).as_posix() == name:
            return FileResponse(path, media_type=DESIGN_TYPES[path.suffix])
    raise HTTPException(404)


def check_picker():
    check()
    if time.monotonic() - last >= 300:
        raise PickerTimeout


def choose():
    code = """import tkinter as tk, json
from tkinter.filedialog import askopenfilename
root=tk.Tk()
root.withdraw()
root.attributes('-topmost',True)
print(json.dumps(askopenfilename(parent=root,title='Choose one or more videos', filetypes=[('Videos', '*.mp4 *.mov *.MP4 *.MOV')], multiple=True)))
root.destroy()"""

    return json.loads(run(check_picker, sys.executable, "-c", code))


def check():
    if cancel.is_set():
        raise InterruptedError("Cancelled")


def job_videos():
    """List the videos of the job that the launcher opened."""
    folder = app.state.job
    if not folder:
        return {"name": None, "items": []}
    found = []
    for item in jobfile.items(jobfile.open_ready(folder), "video"):
        try:
            missing = not jobfile.resolve(folder, item.get("current")).is_file()
        except jobfile.JobError:
            missing = True
        found.append(
            {
                "id": item["id"],
                "name": str(item.get("current")).rsplit("/", 1)[-1],
                "status": item.get("status"),
                "missing": missing,
            }
        )
    return {"name": folder.name, "items": found}


def job_file(folder, item_id=None, path=None):
    """Return the path and the job details of one video. Find it by its id or by its path."""
    for item in jobfile.items(jobfile.open_ready(folder), "video"):
        if item_id is None or item["id"] == item_id:
            found = jobfile.resolve(folder, item.get("current"))
            if path is None or found == path:
                return found, (Path(folder), item["id"], item["current"])
    raise jobfile.JobError(
        "This is not the current file of a video in the job. Choose the video from the job."
    )


def returned_frames(clip):
    """Match returned times to presentation timestamps, including variable frame rates."""
    if not clip.job or not clip.pts:
        return []
    folder, key, current = clip.job
    try:
        job = jobfile.open_ready(folder)
        item = next(i for i in jobfile.items(job, "video") if i["id"] == key)
        check = item.get("check")
        if not isinstance(check, dict) or not check.get("sent") or item.get("status") != "new":
            return []
        finished = item.get("covered") or current
        stat = jobfile.resolve(folder, finished).stat()
        if (
            current != item.get("current")
            or check.get("sourceFile") != current
            or clip.stamp != clip.signature()
            or check.get("sourceStamp") != "-".join(map(str, clip.stamp))
            or check.get("file") != finished
            or check.get("stamp") != f"{stat.st_size}-{stat.st_mtime_ns}-{stat.st_ino}"
        ):
            return []
    except (OSError, StopIteration, jobfile.JobError):
        return []
    ticks = clip.pts
    base = float(Fraction(video(clip.info)["time_base"]))
    frames = set()
    for face in check.get("faces") or []:
        if not isinstance(face, dict) or face.get("covered"):
            continue
        seconds = face.get("time")
        if type(seconds) not in (int, float) or not 0 <= seconds <= (ticks[-1] - ticks[0]) * base + 0.001:
            continue
        target = ticks[0] + seconds / base
        n = min(len(ticks) - 1, bisect.bisect_left(ticks, target))
        if n and target - ticks[n - 1] < ticks[n] - target:
            n -= 1
        frames.add(n)
    return sorted(frames)


def chosen_job(path):
    """A video that the user picks inside a job folder belongs to that job."""
    path = path.resolve(strict=True)
    folder = path.parent.parent
    if (
        path.parent.name in ("originals", "edited", "covered")
        and (folder / "job.json").is_file()
    ):
        return job_file(folder, path=path)
    return path, None


def check_queue():
    """Stop the queue, or hold it while the editor scans a video."""
    while not queue_stop.is_set():
        if not foreground.is_set():
            return
        time.sleep(0.05)
    raise InterruptedError("Stopped")


def locate(item):
    """Return the path and the job details of a video in the list."""
    entry = next((q for q in queue if q.id == item and q.path), None)
    if entry:
        check_file(entry.path)
        return chosen_job(entry.path)
    path, member = job_file(app.state.job, item)
    check_file(path)
    return path, member


def check_file(path):
    if (
        path.suffix.lower() not in (".mov", ".mp4")
        or path.is_symlink()
        or not path.is_file()
    ):
        raise Notice(
            "Invalid selection",
            "Choose an existing MP4 or MOV file directly, without using a shortcut.",
        )


def scan_clip(clip, stop, progress, begin=lambda: None):
    """Use the kept scan, or scan the video and keep the result. Returns True for a kept scan."""
    recovery.identify(clip, stop)
    if recovery.load_scan(clip, stop):
        return True
    begin()
    with full_range_detector() as detector:
        stop()
        clip.scan(detector, stop, progress)
    clip.check_source()
    try:
        recovery.save_scan(clip)
    except (OSError, ValueError):
        clip.save_error = "Could not keep this scan. Check the available space. Pixelator scans the video again next time."
    return False


def add_to_queue(entries):
    """Add videos to the queue and start it if necessary."""
    global queue_running
    with lock:
        for new in entries:
            old = next(
                (q for q in queue if q.id == new.id or new.path and q.path == new.path),
                None,
            )
            if old is None:
                queue.append(new)
            elif old.state != "scanning":
                old.state = "waiting"
        if not queue_running:
            queue_running = True
            threading.Thread(target=run_queue, daemon=True).start()


def add_files(paths):
    entries = []
    # The Windows dialog does not give the files in the order that it shows.
    for path in sorted(map(Path, paths), key=lambda p: p.name.casefold()):
        item = None
        if app.state.job:
            try:
                member = chosen_job(path)[1]
                if member and member[0] == app.state.job.resolve():
                    item = member[1]
            except (OSError, jobfile.JobError):
                pass  # The scan reports the problem of this file.
        entries.append(
            Waiting(item or secrets.token_hex(6), path.name, None if item else path)
        )
    add_to_queue(entries)


def add_rest():
    """Queue every video of the job that is not checked yet, and each stopped video."""
    ready = {q.id for q in queue if q.state == "ready"}
    add_to_queue(
        Waiting(i["id"], i["name"], None)
        for i in job_videos()["items"]
        if i["status"] == "new" and not i["missing"] and i["id"] not in ready
    )
    add_to_queue([q for q in queue if q.path and q.state == "stopped"])
    return {}


def run_queue():
    """Scan the waiting videos, one after another. The results stay on this device."""
    global last, queue_progress, queue_running

    def progress(fraction):
        global queue_progress
        queue_progress = fraction

    while True:
        with lock:
            entry = next((q for q in queue if q.state == "waiting"), None)
            if entry is None:
                last = time.monotonic()
                queue_running = False
                return
            entry.state = "scanning"
            queue_progress = 0
            queue_stop.clear()
        clip = None
        try:
            path, member = locate(entry.id)
            clip = Clip(path, job=member)
            scan_clip(clip, check_queue, progress)
            state = "ready" if clip.scanned else "failed"
        except InterruptedError:
            state = "stopped"
        except Exception:  # noqa: BLE001 - the user sees the reason when they open the video
            state = "failed"
        finally:
            if clip:
                clip.report.db.close()
        with lock:
            entry.state = state


def save_job(clip, block, progress):
    """Save the copy in the job. Without a box, only mark the video as checked. Returns the message."""
    if not clip.has_edits():
        clip.check_source()
        jobfile.set_clear(*clip.job)
        return "Marked as checked in the job. All faces remain visible, so there is no covered copy."
    export(
        clip,
        block,
        check,
        progress,
        clip.job[0].resolve(strict=True) / "covered",
        lambda target: jobfile.save_covered(*clip.job, target, clip.path.name),
    )
    return "Saved in the covered folder of the job. Review the video before sharing."


def work(action, block, frame=0, end=None, item=None):
    global last
    clip = None

    def progress(fraction):
        job["progress"] = fraction

    def begin():
        foreground.set()
        job["message"] = "Looking for faces"

    progress.stage = lambda label: job.update(message=STAGES[label])
    step = "pick" if action == "open" else action
    try:
        if action == "open":
            if item:
                step = "open"
                path, member = locate(item)
            else:
                selected = app.state.file_picker()
            check()
            if not item and not selected:
                job["message"] = "No video selected. Choose Open video to try again."
                return
            step = "open"
            if not item:
                # A picker gives one path or a list of paths.
                chosen = [selected] if isinstance(selected, str) else selected
                if len(chosen) > 1:
                    add_files(chosen)
                    job.update(
                        progress=1,
                        message=f"Added {len(chosen)} videos. Choose one in the list when its scan is ready.",
                    )
                    return
                path = Path(chosen[0])
                check_file(path)
                path, member = chosen_job(path)
            clip = Clip(path, job=member)
            with lock:
                for old in clips:
                    old.report.db.close()
                clips[:] = [clip]
            job["message"] = "Opening the video…"
            kept = scan_clip(clip, check, progress, begin)
            foreground.clear()
            for entry in queue:
                if entry.id == item and entry.state in ("failed", "stopped"):
                    entry.state = "ready"
            job["message"] = "Checking for saved edits"
            recovery.load(clip)
        else:
            if len(clips) != 1 or clips[0].status not in ("Ready", "Export failed"):
                raise Notice(
                    "Not ready",
                    "Open a video and wait for the scan to finish before exporting.",
                )
            clip = clips[0]
            if action == "export":
                clip.error = ""
            if action == "follow":
                end = clip.track_forward(frame, check, progress, end)
                recovery.save(clip, frame, block)
                job.update(
                    progress=1,
                    message=f"Added Face {len(clip.tracks)} through frame {end + 1}. Check that the box follows the right person.",
                )
                return
            if clip.pts and frame < len(clip.pts):
                recovery.save(clip, frame, block)
            job["message"] = "Checking space for the export"
            if clip.job:
                message = save_job(clip, block, progress)
            else:
                export(clip, block, check, progress)
        clip.error = ""
        if action == "open":
            message = (
                "Scan complete. Check which faces are selected."
                if clip.tracks
                else "Scan complete. No faces found. Use Add box to cover a face."
            )
            if clip.saved:
                message = (
                    "Restored local edits. Check the selected faces before exporting."
                )
            elif kept:
                message = "Loaded the saved scan. " + message.removeprefix(
                    "Scan complete. "
                )
        else:
            for entry in queue:
                if entry.path and entry.path.resolve() == clip.path:
                    entry.state = "saved"
        if action == "open" or clip.job:
            pass
        elif not clip.has_edits():
            message = "Saved an unchanged copy in the pixelated folder. All faces remain visible."
        else:
            message = "Saved in the pixelated folder. Review the video before sharing."
        job.update(progress=1, message=message)
    except InterruptedError as exc:
        if clip and action == "open":
            clip.status = "Cancelled"
        if isinstance(exc, PickerTimeout):
            job["message"] = (
                "The file picker timed out. Choose Open video to try again."
            )
        else:
            job["message"] = {
                "pick": "No video selected. Choose Open video to try again.",
                "open": "Scan cancelled. Reopen the video to scan it again.",
                "follow": "Tracking cancelled. Your original box is still available.",
                "export": "Export cancelled. Your edits are still here.",
            }[step]
    except Exception as exc:  # noqa: BLE001 - report worker failures to the editor
        if clip and action != "follow":
            clip.status = "Scan failed" if action == "open" else "Export failed"
            clip.error = public_error(exc, step)
        job["message"] = public_error(exc, step)
    finally:
        foreground.clear()
        last = time.monotonic()
        job["busy"] = False


@app.post("/crop")
def crop(e: Edit):
    """Return one small face image. Decode outside the lock so seeking stays fast."""
    changed = "The video or edits changed. Refresh the page before trying again."
    with lock:
        if job["busy"]:
            raise PublicHTTP(
                409, "Wait for the current task to finish or choose Cancel."
            )
        if e.index >= len(clips):
            raise PublicHTTP(
                404,
                "That video is no longer open. Choose Open video to select it again.",
            )
        c = clips[e.index]
        if e.revision != c.revision:
            raise PublicHTTP(409, changed)
        if c.status not in ("Ready", "Export failed", "Exported") or e.track >= len(
            c.tracks
        ):
            raise PublicHTTP(400, "This face image could not be shown.")
        track = c.tracks[e.track]
        frames = c.portrait_frames(e.track)
    try:
        data = c.portrait(frames)
    except Exception as exc:
        raise PublicHTTP(422, "This face image could not be shown.") from exc
    with lock:
        # Another video or an undo may have replaced this face in the meantime.
        if not any(c is o for o in clips) or not any(track is t for t in c.tracks):
            raise PublicHTTP(409, changed)
    return Response(data, media_type="image/jpeg")


@app.post("/{action}")
def command(action: str, e: Edit):
    with lock:
        if action == "status":
            return dict(
                job,
                files=[
                    {
                        "name": c.path.name,
                        "status": c.status,
                        "error": getattr(c, "error", ""),
                        "count": len(c.tracks),
                        "job": bool(c.job),
                    }
                    for c in clips
                ],
                queue=[{"id": q.id, "name": q.name, "state": q.state} for q in queue],
                queue_progress=queue_progress,
            )
        if action == "stop":
            queue_stop.set()
            for entry in queue:
                if entry.state == "waiting":
                    entry.state = "stopped"
            return {}
        if action == "cancel":
            cancel.set()
            return {}
        if action == "activity":
            return {}
        if action in ("job", "scan"):
            try:
                return job_videos() if action == "job" else add_rest()
            except jobfile.JobError as exc:
                raise PublicHTTP(409, str(exc)) from exc
        if job["busy"]:
            raise PublicHTTP(
                409, "Wait for the current task to finish or choose Cancel."
            )
        if e.revision is not None and (not clips or e.revision != clips[0].revision):
            raise PublicHTTP(
                409, "The video or edits changed. Refresh the page before trying again."
            )
        if action == "open" and any(
            q.id == e.item and q.state == "scanning" for q in queue
        ):
            raise PublicHTTP(
                409, "This video is scanning now. Open it when the scan is ready."
            )
        if action == "follow" and (
            e.index >= len(clips)
            or clips[e.index].status not in ("Ready", "Export failed")
            or e.frame >= len(clips[e.index].pts) - 1
            or not clips[e.index].manual.get(e.frame)
        ):
            raise PublicHTTP(
                400,
                "Draw a box on a frame before the last one, then choose Track forward.",
            )
        if action in ("open", "export", "follow"):
            cancel.clear()
            job.update(
                busy=True,
                progress=0,
                message={
                    "open": "Opening the video…"
                    if e.item
                    else "Choose an MP4 or MOV file…",
                    "export": "Preparing to save your video…",
                    "follow": "Following the selected box…",
                }[action],
            )
            threading.Thread(
                target=work, args=(action, e.block, e.frame, e.end, e.item), daemon=True
            ).start()
            return {}
        if e.index >= len(clips):
            raise PublicHTTP(
                404,
                "That video is no longer open. Choose Open video to select it again.",
            )
        c = clips[e.index]
        if action == "diagnostic":
            # Never include file names, metadata, exception text or media.
            return {
                "result": c.status,
                "movie_clock": c.timeline[0] if c.timeline else None,
                "frames": len(c.pts),
                "timing": c.diagnostic,
                "packet_fields": [
                    "presentation_seconds",
                    "decode_seconds",
                    "duration_seconds",
                    "padding_marker",
                ],
            }
        if action == "report":
            return c.report.page(e.offset)
        if c.status not in ("Ready", "Export failed", "Exported"):
            raise PublicHTTP(
                400, "The preview is unavailable. Open a video and let the scan finish."
            )
        if action == "info":
            return {
                "video": c.identity,
                "revision": c.revision,
                "saved": c.saved,
                "scanned": c.scanned,
                "saveError": c.save_error,
                "frame": c.frame,
                "block": c.block,
                "issues": [
                    {
                        "track": r["track"],
                        "start": r["start"],
                        "end": r["end"],
                        "reason": REASONS.get(
                            r["reason"], "Check that the face is covered."
                        ),
                    }
                    for r in c.review()
                ],
                "canUndoTrack": bool(c.corrections),
                "times": c.pts,
                "returned": returned_frames(c),
                "base": video(c.info)["time_base"],
                "tracks": [(min(t), max(t)) for t in c.tracks],
                "trackRanges": c.coverage(),
                "disabled": list(c.disabled),
                "manual": {i: len(b) for i, b in c.manual.items() if b},
                "changes": len(c.report),
            }
        if e.frame >= len(c.pts):
            raise PublicHTTP(
                400, "This frame is outside the video. Choose a frame on the timeline."
            )
        if action == "forget":
            try:
                recovery.delete(c)
            except OSError as exc:
                raise PublicHTTP(
                    409,
                    "Cannot delete saved edits. Check folder permissions and try again.",
                ) from exc
            return {}
        if action == "settings" and c.status != "Exported":
            recovery.save(c, e.frame, e.block)
            return {"saved": c.saved, "error": c.save_error}
        if action == "position":
            recovery.save(c, e.frame, e.block, position_only=True)
            return {"error": c.save_error}
        if action == "preview":
            try:
                return Response(c.preview(e.frame, e.block), media_type="image/jpeg")
            except Exception as exc:
                raise PublicHTTP(422, public_error(exc, "preview")) from exc
        if c.status == "Exported":
            raise PublicHTTP(
                409,
                "This copy is already saved. Reopen the original to make more edits.",
            )
        if action == "toggle" and e.track < len(c.tracks):
            c.disabled.symmetric_difference_update({e.track})
        elif action == "add" and e.box:
            x, y, w, h = e.box
            if not (0 <= x < x + w <= 1.000001 and 0 <= y < y + h <= 1.000001):
                raise PublicHTTP(400, "Draw the entire box inside the picture.")
            c.manual.setdefault(e.frame, []).append(e.box)
        elif action == "undoTrack" and c.corrections:
            c.undo_follow()
            recovery.save(c, e.frame, e.block)
            return {}
        elif action == "undo" and c.manual.get(e.frame):
            c.manual[e.frame].pop()
        else:
            raise PublicHTTP(
                400,
                "That edit is unavailable. Check the frame and selected face, then try again.",
            )
        c.changed()
        recovery.save(c, e.frame, e.block)
        return {}


def launch(url):
    if sys.platform == "win32":
        for root in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            for path in (
                "Google/Chrome/Application/chrome.exe",
                "Microsoft/Edge/Application/msedge.exe",
            ):
                exe = Path(os.environ.get(root, "")) / path
                if exe.is_absolute() and exe.is_file():
                    subprocess.Popen([exe, url])
                    return
    for name in ("google-chrome", "microsoft-edge"):
        if shutil.which(name):
            subprocess.Popen([name, url])
            return
    if sys.platform == "darwin":
        for browser in ("Google Chrome", "Microsoft Edge"):
            if Path(f"/Applications/{browser}.app").exists():
                subprocess.Popen(["open", "-a", browser, url])
                return
    raise FileNotFoundError("Chrome or Edge was not found.")


def main(open_browser=launch, file_picker=choose):
    global origin
    app.state.file_picker = file_picker
    for name in ("ffmpeg", "ffprobe", "exiftool"):
        if not shutil.which(name):
            sys.exit(
                "A required video tool is missing. Follow the setup instructions in README.md, then restart Pixelator."
            )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(
            uvicorn.Config(app, access_log=False, log_level="warning")
        )

        def monitor():
            while not server.started:
                time.sleep(0.1)
            url = f"{origin}/{PAGE}{jobfile.launcher_query()}#{token}"
            print("Opening the local editor…", flush=True)
            try:
                open_browser(url)
            except (OSError, subprocess.SubprocessError):
                print(BROWSER, flush=True)
            while job["busy"] or queue_running or time.monotonic() - last < 300:
                time.sleep(1)
            server.should_exit = True

        threading.Thread(target=monitor, daemon=True).start()
        server.run(sockets=[sock])


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 - never print a startup traceback
        sys.exit(STARTUP)
