"""Private Media Tools local server.

Double-click "Private Media Tools.pyw" to start. The server listens on 127.0.0.1 only, on a random
port, and each request needs the random token of this start. Python standard library only.
"""
import argparse
import contextlib
import json
import os
import queue
import re
import secrets
import hmac
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import dates
import jobfile
import jobs
import tools
from jobfile import JobError

PAGE = "private-media-tools.html"
MAX_BODY = 10_000
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# The page can read these files only. The address never becomes a path.
DESIGN = Path(__file__).resolve().parents[1] / "design"
DESIGN_TYPES = {".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".woff2": "font/woff2"}
DESIGN_FILES = {"/design/" + p.relative_to(DESIGN).as_posix(): p for p in DESIGN.rglob("*") if p.suffix in DESIGN_TYPES}
# Frame Extractor has no local program. This server shows its page, and reads and saves the files of a job.
FRAMES = Path(__file__).resolve().parents[1] / "frame-extractor"
FRAME_FILES = {"/" + tools.FRAMES: "text/html; charset=utf-8",
               "/frame-extractor/decoder/ffmpeg-core.pack.js": "text/javascript; charset=utf-8"}
FRAME_CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' blob:; style-src 'unsafe-inline'; "
             "img-src blob: data:; media-src 'self' blob:; font-src data:; worker-src blob:; connect-src 'self' blob:; "
             "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
FRAME_NAME = re.compile(r'[^<>:"/\\|?*\x00-\x1f.][^<>:"/\\|?*\x00-\x1f]{0,220}\.(png|jpg)')
MAX_FRAME = 512 * 1024 * 1024
KEEP = 24 * 3600  # seconds that the launcher stays after it opened a tool, because the tool has a link back to it
UNEXPECTED = "The launcher could not finish this action. Try again."


def settings_path():
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else None
    return Path(base or Path.home() / ".local/share") / "PrivateMediaTools" / "settings.json"


def drive_type(path):
    if os.name != "nt":
        return 3
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor))


def local_folder(path):
    """Reject network and unknown drives before and after junction resolution."""
    path = Path(path).absolute()
    if path.anchor.startswith(chr(92) * 2) or drive_type(path) not in (2, 3, 6):
        raise JobError("Choose a local drive for private jobs.")
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError) as err:
        raise JobError("The jobs folder cannot be checked. Choose another local folder.") from err
    if resolved.anchor.startswith(chr(92) * 2) or drive_type(resolved) not in (2, 3, 6):
        raise JobError("The jobs folder leads to another drive. Choose a local folder.")
    return path


def is_synced(path):
    """Cloud names and Windows offline, recall and pin attributes are warning signs."""
    if any(re.match(r"(onedrive|dropbox|google ?drive|my drive|icloud)", part, re.IGNORECASE)
           for part in Path(path).parts):
        return True
    if os.name == "nt":
        try:
            resolved = local_folder(path).resolve()
            for parent in (resolved, *resolved.parents):
                try:
                    attrs = parent.stat().st_file_attributes
                except FileNotFoundError:
                    continue
                if attrs & (0x1000 | 0x40000 | 0x80000 | 0x100000 | 0x400000):
                    return True
        except (JobError, OSError):
            return True
    return False


def open_folder(path):
    if os.name == "nt":
        os.startfile(path)  # noqa: S606 - opens File Explorer
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


class Launcher:
    """State and actions. Paths come from dialogs on this computer, never from the page."""

    def __init__(self, settings, pick, open_folder=open_folder, start=tools.start):
        self.settings_file = Path(settings)
        self.pick, self.open_folder, self.start_tool = pick, open_folder, start
        self.lock = threading.Lock()
        self.clip_key = secrets.token_bytes(32)
        self.cancel = threading.Event()
        self.sources, self.files, self.problems = [], [], []
        self.task = None
        self.starts = {}  # the report of the last start of each tool. Threads in tools.py change it.
        self.opened_tool = False
        self.address = ""  # of the page, with the token
        try:
            self.settings = dict(json.loads(self.settings_file.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            self.settings = {}

    @property
    def root(self):
        return Path(self.settings.get("jobs") or Path.home() / "Private Media Jobs")

    def busy(self):
        return bool(self.task and self.task["state"] == "running")

    def save(self, key, value):
        self.settings[key] = value
        try:
            self.settings_file.parent.mkdir(parents=True, exist_ok=True)
            jobs.write_json(self.settings_file, self.settings)
        except OSError as err:
            raise JobError("The setting could not be saved. It applies until you close the launcher.") from err

    def state(self):
        try:
            listing = jobs.list_jobs(local_folder(self.root))
        except JobError:
            listing = []
        return {
            "root": str(self.root), "synced": is_synced(self.root), "jobs": listing,
            "tools": tools.TOOLS, "program": self.settings.get("program"), "task": self.task, "starts": self.starts,
            "draft": {
                "sources": [str(s) for s in self.sources],
                "photos": sum(f["kind"] == "photo" for f in self.files),
                "videos": sum(f["kind"] == "video" for f in self.files),
                "size": sum(f["size"] for f in self.files), "problems": self.problems}}

    def add(self, kind):
        self.not_busy()
        found = self.pick(kind)
        with self.lock:
            self.not_busy()
            added = [Path(p) for p in found if Path(p) not in self.sources]
            if added:
                sources = self.sources + added
                self.files, self.problems = jobs.scan(sources, local_folder(self.root))
                self.sources = sources

    def clear(self):
        with self.lock:
            self.not_busy()
            self.sources, self.files, self.problems = [], [], []

    def not_busy(self):
        if self.busy():
            raise JobError("Wait until the current job is ready, or cancel it.")

    def choose_root(self):
        self.not_busy()
        found = self.pick("jobs")
        if found:
            with self.lock:
                self.not_busy()
                self.save("jobs", str(local_folder(found[0])))
                # The jobs folder is never a source, so the list can change.
                self.files, self.problems = jobs.scan(self.sources, self.root)

    def choose_program(self):
        found = self.pick("program")
        if found:
            self.save("program", found[0])

    def create(self, name):
        with self.lock:
            self.not_busy()
            local_folder(self.root)
            name = jobs.job_name(name)
            if not self.files:
                raise JobError("Add at least one supported photo or video.")
            self.cancel.clear()
            self.task = {"state": "running", "name": name, "message": "", "progress": {}}
        threading.Thread(target=self.run, args=(self.task, name), daemon=True).start()

    def run(self, task, name):
        def begin_commit():
            with self.lock:
                task["committing"] = True

        try:
            folder, job = jobs.create_job(local_folder(self.root), name, self.files, self.problems,
                                          task["progress"], self.cancel.is_set, begin_commit)
            self.sources, self.files, self.problems = [], [], []
            result = {"state": "done", "folder": folder.name, "copied": len(job["items"]),
                      "failed": sum(p["kind"] == "failed" for p in job["problems"]),
                      "unsupported": sum(p["kind"] == "unsupported" for p in job["problems"])}
        except jobs.Cancelled:
            result = {"state": "cancelled", "message": "Cancelled. The copies were deleted. Your files are unchanged."}
        except JobError as err:
            result = {"state": "failed", "message": str(err)}
        except Exception as err:  # noqa: BLE001 - the page must show a result
            full = jobs.is_full(err)
            result = {"state": "failed", "message": "The drive is full. The job is not complete." if full
                      else "The job is not complete. Your files are unchanged. Try again with a new name."}
        # "state" last: the page reads the task from another thread.
        state = result.pop("state")
        task.update(result)
        task["state"] = state

    def job(self, name):
        if name not in {j["folder"] for j in jobs.list_jobs(local_folder(self.root))}:
            raise JobError("This job was not found. It can be moved or deleted.")
        return local_folder(self.root / name)

    def clip_token(self, name, item_id, info):
        # The video element cannot send the launcher header. Grant read access to one revision only.
        data = json.dumps([name, item_id, info.st_ino, info.st_size, info.st_mtime_ns]).encode()
        return hmac.digest(self.clip_key, data, "sha256").hex()

    def movies(self, name):
        """List the videos of a job for the Frame Extractor page."""
        folder, found = self.job(name), []
        for item in jobfile.items(jobfile.open_ready(folder), "video"):
            entry = {"id": item["id"], "name": str(item.get("current")).rsplit("/", 1)[-1], "missing": True}
            with contextlib.suppress(OSError, JobError):
                stat = jobfile.resolve(folder, item.get("current")).stat()
                entry.update(missing=False, clip=self.clip_token(name, item["id"], stat), size=stat.st_size, modified=stat.st_mtime_ns / 1e6)
            found.append(entry)
        return {"name": folder.name, "items": found}

    def movie(self, name, item_id):
        folder = self.job(name)
        item = next((i for i in jobfile.items(jobfile.open_ready(folder), "video") if i["id"] == item_id), None)
        if not item:
            raise JobError("This video is not in the job.")
        return folder, jobfile.resolve(folder, item.get("current"))

    def save_frame(self, name, item_id, file, date, write):
        """Save one frame in edited/ with its own date (ms) and add it to the job. write(file) writes the bytes."""
        folder, _ = self.movie(name, item_id)
        if not FRAME_NAME.fullmatch(file) or not 0 < date < 8e15:
            raise JobError("The name or the date of the frame is not valid.")
        temp = jobfile.temporary(folder, "edited", os.path.splitext(file)[1])
        try:
            with open(temp, "xb") as output:
                write(output)
            with temp.open("rb") as frame:
                signature = b"\x89PNG\r\n\x1a\n" if file.endswith(".png") else b"\xff\xd8\xff"
                if not frame.read(8).startswith(signature):
                    raise JobError("The frame must match its JPEG or PNG extension.")
            dates.set_dates(temp, *[int(date * 1e6)] * 3)
            return {"file": jobfile.save_new(folder, item_id, temp, file)["current"]}
        except OSError as err:
            raise JobError(jobs.reason_for(err) if jobs.is_full(err) else "The frame could not be saved.") from err
        finally:
            temp.unlink(missing_ok=True)

    def open_job(self, name):
        """Open a job folder. An empty name opens the jobs folder."""
        folder = self.job(name) if name else local_folder(self.root)
        try:
            if not name:
                folder.mkdir(parents=True, exist_ok=True)
            self.open_folder(folder)
        except OSError as err:
            raise JobError("The folder could not be opened.") from err

    def act(self, action, body):
        if action == "add-folder":
            self.add("folder")
        elif action == "add-files":
            self.add("files")
        elif action == "clear":
            self.clear()
        elif action == "create":
            self.create(body.get("name", ""))
        elif action == "cancel":
            with self.lock:
                if self.busy() and not self.task.get("committing"):
                    self.cancel.set()
                else:
                    raise JobError("The import has finished copying. Check the job result.")
        elif action == "choose-root":
            self.choose_root()
        elif action == "choose-program":
            self.choose_program()
        elif action == "open":
            self.open_job(str(body.get("folder") or ""))
        elif action == "start":
            job = body.get("job")
            tool = body.get("tool")
            self.starts = {k: v for k, v in self.starts.items() if k != tool}
            report = self.start_tool(tool, self.settings.get("program"), job=self.job(job) if job else None, page=self.address)
            self.starts = {**self.starts, tool: report}
            self.opened_tool = True
        elif action == "movies":
            return self.movies(body.get("job"))
        elif action != "state":
            return None
        return self.state()


class Handler(BaseHTTPRequestHandler):
    server_version = "PrivateMediaTools"
    sys_version = ""

    def log_message(self, *args):
        pass

    def reply(self, status, body, kind="application/json", csp=CSP):
        self.head(status, kind, len(body), csp)
        self.wfile.write(body)

    def head(self, status, kind, length, csp=CSP, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", csp)
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def send_json(self, status, value):
        self.reply(status, json.dumps(value).encode())

    def skip_body(self):
        """Read the body of a refused request. An unread body resets the connection, and Windows can then drop the answer."""
        try:
            left = min(int(self.headers.get("Content-Length") or 0), MAX_FRAME)
        except ValueError:
            return
        while left > 0 and (part := self.rfile.read(min(left, 1024 * 1024))):
            left -= len(part)

    def right_host(self):
        # Another website must not reach this server through its own host name.
        if self.headers.get("Host") == f"127.0.0.1:{self.server.server_address[1]}":
            return True
        self.skip_body()
        self.send_json(403, {"error": "forbidden"})
        return False

    def right_token(self):
        token = self.headers.get("X-Launcher-Token", "").encode("utf-8", "replace")
        if secrets.compare_digest(token, self.server.token.encode()):
            self.server.last_ping = time.monotonic()
            return True
        self.skip_body()
        self.send_json(401, {"error": "This page is from an earlier start. Close it and open the launcher again."})
        return False

    def query(self):
        values = {k: v[-1] for k, v in parse_qs(urlsplit(self.path).query).items()}
        return values.get("job", ""), values.get("item", ""), values

    def send_movie(self):
        job, item, values = self.query()
        try:
            _, path = self.server.launcher.movie(job, item)
            file = open(path, "rb")
        except (JobError, OSError) as err:
            self.send_json(409, {"error": str(err) if isinstance(err, JobError) else "The video could not be read."})
            return
        with file:
            info = os.fstat(file.fileno())
            if "clip" in values and not secrets.compare_digest(
                    values["clip"].encode(), self.server.launcher.clip_token(job, item, info).encode()):
                self.send_json(401, {"error": "The video changed. Open the job again."})
                return
            size = info.st_size
            first, last = 0, size - 1
            headers = {"Accept-Ranges": "bytes"}
            requested = self.headers.get("Range")
            if requested is not None:
                match = re.fullmatch(r"bytes=([0-9]{0,20})-([0-9]{0,20})", requested)
                if match and match[1]:
                    first = int(match[1])
                    if match[2]:
                        last = min(last, int(match[2]))
                elif match and match[2]:
                    first = max(0, size - int(match[2]))
                else:
                    first = size
                if first > last:
                    self.head(416, "text/plain", 0, extra={"Content-Range": f"bytes */{size}"})
                    return
                headers["Content-Range"] = f"bytes {first}-{last}/{size}"
            left = last - first + 1
            self.head(206 if requested else 200, "video/mp4", left, extra=headers)
            file.seek(first)
            with contextlib.suppress(ConnectionError):
                while left and (part := file.read(min(left, 1024 * 1024))):
                    self.wfile.write(part)
                    left -= len(part)
        self.server.last_ping = time.monotonic()

    def receive_frame(self, length):
        """Read the frame from the request, then answer."""
        left = length

        def write(output):
            nonlocal left
            while left:
                part = self.rfile.read(min(left, 1024 * 1024))
                if not part:
                    raise OSError("the page closed the connection")
                left -= len(part)
                output.write(part)

        job, item, values = self.query()
        try:
            try:
                date = float(values.get("date", ""))
            except ValueError:
                date = 0
            result = 200, self.server.launcher.save_frame(job, item, values.get("name", ""), date, write)
        except JobError as err:
            result = 409, {"error": str(err)}
        except Exception:  # noqa: BLE001 - do not show internal details
            result = 500, {"error": UNEXPECTED}
        while left and (part := self.rfile.read(min(left, 1024 * 1024))):
            left -= len(part)
        self.send_json(*result)

    def do_GET(self):
        if not self.right_host():
            return
        if urlsplit(self.path).path in FRAME_FILES:
            path = urlsplit(self.path).path
            self.reply(200, (FRAMES.parent / path[1:]).read_bytes(), FRAME_FILES[path], FRAME_CSP)
            return
        if self.path.startswith("/api/movie?"):
            clip = self.query()[2].get("clip", "")
            if re.fullmatch("[0-9a-f]{64}", clip) or self.right_token():
                self.send_movie()
            return
        if self.path in ("/", "/" + PAGE):
            self.reply(200, Path(__file__).with_name(PAGE).read_bytes(), "text/html; charset=utf-8")
        elif self.path in DESIGN_FILES:
            file = DESIGN_FILES[self.path]
            self.reply(200, file.read_bytes(), DESIGN_TYPES[file.suffix])
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        # Each path reads the body before any answer, see skip_body.
        if not self.right_host() or not self.right_token():
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if self.path.startswith("/api/frame?") and 0 < length <= MAX_FRAME:
            self.receive_frame(length)
            return
        data = self.rfile.read(max(0, min(length, 10 * MAX_BODY)))
        srv = self.server
        try:
            if not 0 <= length <= MAX_BODY:
                raise ValueError
            body = json.loads(data or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            self.send_json(400, {"error": UNEXPECTED})
            return
        action = self.path.removeprefix("/api/")
        try:
            if action == "ping":  # small and frequent: it does not read the jobs
                result = {"task": srv.launcher.task, "starts": srv.launcher.starts}
            else:
                result = srv.launcher.act(action, body)
        except JobError as err:
            self.send_json(409, {"error": str(err)})
        except Exception:  # noqa: BLE001 - do not show internal details
            self.send_json(500, {"error": UNEXPECTED})
        else:
            self.send_json(404 if result is None else 200, result or {"error": "not found"})


def make_server(settings, pick, port=0, **actions):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    srv.token = secrets.token_urlsafe(32)
    srv.launcher = Launcher(settings, pick, **actions)
    srv.launcher.address = f"http://127.0.0.1:{srv.server_address[1]}/#{srv.token}"
    srv.last_ping = time.monotonic()
    return srv


def idle(srv, seconds):
    """Return True if no page used the launcher for this time."""
    limit = max(seconds, KEEP) if srv.launcher.opened_tool else seconds
    return time.monotonic() - srv.last_ping > limit and not srv.launcher.busy()


def ask(root, kind):
    """Show a dialog. Runs on the main thread, because tkinter needs that."""
    from tkinter import filedialog

    root.attributes("-topmost", True)
    if kind == "files":
        types = " ".join("*" + ext for ext in jobs.KINDS)
        return list(filedialog.askopenfilenames(
            parent=root, title="Choose photos and videos",
            filetypes=[("Photos and videos", types), ("All files", "*.*")]))
    if kind == "program":
        found = filedialog.askopenfilename(parent=root, title="Choose Local Video Pixelator.exe",
                                           filetypes=[("Program", "*.exe")])
    else:
        title = "Choose where to keep jobs" if kind == "jobs" else "Choose a folder with photos and videos"
        found = filedialog.askdirectory(parent=root, title=title, mustexist=True)
    return [os.path.normpath(found)] if found else []


def main(argv=None):
    parser = argparse.ArgumentParser(description="Private Media Tools launcher.")
    parser.add_argument("--no-browser", action="store_true", help="print the address only")
    parser.add_argument("--idle-exit", metavar="SECONDS", type=int, default=300)
    args = parser.parse_args(argv)

    import tkinter

    requests = queue.Queue()

    def pick(kind):
        answer = queue.Queue()
        requests.put((kind, answer))
        return answer.get()

    srv = make_server(settings_path(), pick)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = srv.launcher.address
    try:
        if sys.stdout:  # pythonw has no console
            print(f"Private Media Tools: {url}", flush=True)
    except OSError:  # a console-less parent can give a closed output handle
        pass
    if not args.no_browser:
        tools.open_page(url)

    root = tkinter.Tk()
    root.withdraw()

    def poll():
        try:
            kind, answer = requests.get_nowait()
        except queue.Empty:
            pass
        else:
            found = []
            try:
                found = ask(root, kind)
            finally:
                answer.put(found)
        if idle(srv, args.idle_exit):
            root.destroy()
            return
        root.after(100, poll)

    root.after(100, poll)
    root.mainloop()
    srv.shutdown()
    srv.server_close()


if __name__ == "__main__":
    main()
