"""One private, ephemeral editing session on loopback."""

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from media import Clip, export, run, video
from tracking import full_range_detector

PAGE = "local-video-pixelator-index.html"
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
token = secrets.token_urlsafe(32)
origin = ""
clips = []
lock = threading.RLock()
cancel = threading.Event()
job = {"busy": False, "progress": 0, "message": "Choose a video to begin"}
last = time.monotonic()


class Edit(BaseModel):
    index: int = Field(ge=0, default=0)
    frame: int = Field(ge=0, default=0)
    block: int = Field(ge=4, le=128, default=32)
    track: int = Field(ge=0, default=0)
    offset: int = Field(ge=0, le=2**31 - 1, default=0)
    end: int | None = Field(ge=0, default=None)
    revision: str | None = None
    box: tuple[float, float, float, float] | None = None


@app.middleware("http")
async def guard(request: Request, call_next):
    global last
    if request.headers.get("host") != origin.removeprefix("http://"):
        return Response(status_code=403)
    if request.method != "GET":
        if request.headers.get("origin") != origin or not secrets.compare_digest(
            request.headers.get("x-session", "").encode(), token.encode()
        ):
            return Response(status_code=403)
        if request.url.path != "/status":
            last = time.monotonic()
    response = await call_next(request)
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src blob: data:; connect-src 'self'; frame-ancestors 'none'",
        }
    )
    return response


@app.get("/" + PAGE)
def page():
    return FileResponse(Path(__file__).with_name(PAGE))


def check_picker():
    check()
    if time.monotonic() - last >= 300:
        raise InterruptedError("Video selection timed out")


def choose():
    code = """import tkinter as tk, json
from tkinter.filedialog import askopenfilename
root=tk.Tk()
root.withdraw()
root.attributes('-topmost',True)
print(json.dumps(askopenfilename(parent=root,title='Open video', filetypes=[('Videos', '*.mp4 *.mov *.MP4 *.MOV')], multiple=False)))
root.destroy()"""

    return json.loads(run(check_picker, sys.executable, "-c", code))


def check():
    if cancel.is_set():
        raise InterruptedError("Cancelled")


def work(action, block, frame=0, end=None):
    global last
    clip = None

    def progress(fraction):
        job["progress"] = fraction

    progress.stage = lambda label: job.update(message=label)
    try:
        if action == "open":
            selected = app.state.file_picker()
            check()
            if not selected:
                job["message"] = "Selection cancelled"
                return
            path = Path(selected)
            if (
                path.suffix.lower() not in (".mov", ".mp4")
                or path.is_symlink()
                or not path.is_file()
            ):
                raise ValueError("Choose an MP4 or MOV video")
            with full_range_detector() as detector:
                check()
                clip = Clip(path.resolve(strict=True))
                with lock:
                    for old in clips:
                        old.report.db.close()
                    clips[:] = [clip]
                job["message"] = "Scanning " + clip.path.name
                clip.scan(detector, check, progress)
        else:
            if len(clips) != 1 or clips[0].status not in ("Ready", "Export failed"):
                raise ValueError("Open a video before exporting")
            clip = clips[0]
            if action == "follow":
                end = clip.track_forward(frame, check, progress, end)
                job.update(
                    progress=1,
                    message=f"Added Face {len(clip.tracks)} through frame {end + 1}. Review the track before sharing.",
                )
                return
            job["message"] = "Exporting " + clip.path.name
            export(clip, block, check, progress)
        clip.error = ""
        job.update(
            progress=1,
            message="Scan complete" if action == "open" else "Video exported",
        )
    except InterruptedError as exc:
        if clip and action == "open":
            clip.status = "Cancelled"
        job["message"] = str(exc)
    except Exception as exc:  # noqa: BLE001 - report worker failures to the editor
        if clip and action != "follow":
            clip.status = "Scan failed" if action == "open" else "Export failed"
            clip.error = str(exc)
        job["message"] = str(exc)
    finally:
        last = time.monotonic()
        job["busy"] = False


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
                    }
                    for c in clips
                ],
            )
        if action == "cancel":
            cancel.set()
            return {}
        if action == "activity":
            return {}
        if job["busy"]:
            raise HTTPException(409, "Work in progress")
        if e.revision is not None and (not clips or e.revision != clips[0].revision):
            raise HTTPException(409, "The clip changed. Refresh the preview.")
        if action == "follow" and (
            e.index >= len(clips)
            or clips[e.index].status not in ("Ready", "Export failed")
            or e.frame >= len(clips[e.index].pts) - 1
            or not clips[e.index].manual.get(e.frame)
        ):
            raise HTTPException(400, "Draw a box before tracking forward")
        if action in ("open", "export", "follow"):
            cancel.clear()
            job.update(
                busy=True,
                progress=0,
                message={
                    "open": "Choosing video…",
                    "export": "Preparing export…",
                    "follow": "Tracking box…",
                }[action],
            )
            threading.Thread(
                target=work, args=(action, e.block, e.frame, e.end), daemon=True
            ).start()
            return {}
        if e.index >= len(clips):
            raise HTTPException(404, "File unavailable")
        c = clips[e.index]
        if action == "report":
            return c.report.page(e.offset)
        if c.status not in ("Ready", "Export failed", "Exported"):
            raise HTTPException(400, "Frame unavailable")
        if action == "info":
            return {
                "revision": c.revision,
                "issues": c.review(),
                "canUndoTrack": bool(c.corrections),
                "times": c.pts,
                "base": video(c.info)["time_base"],
                "tracks": [(min(t), max(t)) for t in c.tracks],
                "disabled": list(c.disabled),
                "manual": {i: len(b) for i, b in c.manual.items() if b},
                "changes": len(c.report),
            }
        if e.frame >= len(c.pts):
            raise HTTPException(400, "Frame unavailable")
        if action == "preview":
            try:
                return Response(c.preview(e.frame, e.block), media_type="image/jpeg")
            except (ValueError, OSError) as exc:
                raise HTTPException(422, str(exc)) from exc
        if c.status == "Exported":
            raise HTTPException(409, "Already exported")
        if action == "toggle" and e.track < len(c.tracks):
            c.disabled.symmetric_difference_update({e.track})
        elif action == "add" and e.box:
            x, y, w, h = e.box
            if not (0 <= x < x + w <= 1.000001 and 0 <= y < y + h <= 1.000001):
                raise HTTPException(400, "Draw inside the image")
            c.manual.setdefault(e.frame, []).append(e.box)
        elif action == "undoTrack" and c.corrections:
            c.undo_follow()
            return {}
        elif action == "undo" and c.manual.get(e.frame):
            c.manual[e.frame].pop()
        else:
            raise HTTPException(400, "Invalid edit")
        c.changed()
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
            sys.exit(f"Install {name} and add it to PATH. See README.md.")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(
            uvicorn.Config(app, access_log=False, log_level="warning")
        )

        def monitor():
            while not server.started:
                time.sleep(0.1)
            url = f"{origin}/{PAGE}#{token}"
            print("Open in Chrome or Edge:", url, flush=True)
            try:
                open_browser(url)
            except OSError as err:
                print(f"Browser launch failed. Open the URL above manually. {err}")
            while job["busy"] or time.monotonic() - last < 300:
                time.sleep(1)
            server.should_exit = True

        threading.Thread(target=monitor, daemon=True).start()
        server.run(sockets=[sock])


if __name__ == "__main__":
    main()
