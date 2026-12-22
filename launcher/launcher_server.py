"""Private Media Tools local server.

Double-click "Private Media Tools.pyw" to start. The server listens on 127.0.0.1 only, on a random
port, and each request needs the random token of this start. Python standard library only.
"""
import argparse
import json
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import jobs
import tools
from jobs import JobError

PAGE = "private-media-tools.html"
MAX_BODY = 10_000
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# The page can read these files only. The address never becomes a path.
DESIGN = Path(__file__).resolve().parents[1] / "design"
DESIGN_TYPES = {".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".woff2": "font/woff2"}
DESIGN_FILES = {"/design/" + p.relative_to(DESIGN).as_posix(): p for p in DESIGN.rglob("*") if p.suffix in DESIGN_TYPES}
UNEXPECTED = "The launcher could not finish this action. Try again."


def settings_path():
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else None
    return Path(base or Path.home() / ".local/share") / "PrivateMediaTools" / "settings.json"


def is_synced(path):
    """Return True if the path looks like a cloud folder. Jobs must stay on this computer."""
    return any(re.match(r"(onedrive|dropbox|google ?drive|my drive|icloud)", part, re.IGNORECASE)
               for part in Path(path).parts)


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
        self.cancel = threading.Event()
        self.sources, self.files, self.problems = [], [], []
        self.task = None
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
        return {
            "root": str(self.root), "synced": is_synced(self.root), "jobs": jobs.list_jobs(self.root),
            "tools": tools.TOOLS, "program": self.settings.get("program"), "task": self.task,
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
                self.files, self.problems = jobs.scan(sources, self.root)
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
                self.save("jobs", found[0])
                # The jobs folder is never a source, so the list can change.
                self.files, self.problems = jobs.scan(self.sources, self.root)

    def choose_program(self):
        found = self.pick("program")
        if found:
            self.save("program", found[0])

    def create(self, name):
        with self.lock:
            self.not_busy()
            name = jobs.job_name(name)
            if not self.files:
                raise JobError("Add at least one supported photo or video.")
            self.cancel.clear()
            self.task = {"state": "running", "name": name, "message": "", "progress": {}}
        threading.Thread(target=self.run, args=(self.task, name), daemon=True).start()

    def run(self, task, name):
        try:
            folder, job = jobs.create_job(self.root, name, self.files, self.problems,
                                          task["progress"], self.cancel.is_set)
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

    def open_job(self, name):
        """Open a job folder. An empty name opens the jobs folder."""
        folder = self.root
        if name:
            if name not in {j["folder"] for j in jobs.list_jobs(self.root)}:
                raise JobError("This job was not found. It can be moved or deleted.")
            folder = self.root / name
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
            self.cancel.set()
        elif action == "choose-root":
            self.choose_root()
        elif action == "choose-program":
            self.choose_program()
        elif action == "open":
            self.open_job(str(body.get("folder") or ""))
        elif action == "start":
            self.start_tool(body.get("tool"), self.settings.get("program"))
        elif action != "state":
            return None
        return self.state()


class Handler(BaseHTTPRequestHandler):
    server_version = "PrivateMediaTools"
    sys_version = ""

    def log_message(self, *args):
        pass

    def reply(self, status, body, kind="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, value):
        self.reply(status, json.dumps(value).encode())

    def right_host(self):
        # Another website must not reach this server through its own host name.
        if self.headers.get("Host") == f"127.0.0.1:{self.server.server_address[1]}":
            return True
        self.send_json(403, {"error": "forbidden"})
        return False

    def do_GET(self):
        if not self.right_host():
            return
        if self.path in ("/", "/" + PAGE):
            self.reply(200, Path(__file__).with_name(PAGE).read_bytes(), "text/html; charset=utf-8")
        elif self.path in DESIGN_FILES:
            file = DESIGN_FILES[self.path]
            self.reply(200, file.read_bytes(), DESIGN_TYPES[file.suffix])
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        # Read the body before any answer: an unread body resets the connection, and Windows can then drop the answer.
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        data = self.rfile.read(max(0, min(length, 10 * MAX_BODY)))
        if not self.right_host():
            return
        srv = self.server
        token = self.headers.get("X-Launcher-Token", "").encode("utf-8", "replace")
        if not secrets.compare_digest(token, srv.token.encode()):
            self.send_json(401, {"error": "This page is from an earlier start. Close it and open the launcher again."})
            return
        srv.last_ping = time.monotonic()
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
                result = {"task": srv.launcher.task}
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
    srv.last_ping = time.monotonic()
    return srv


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
    url = f"http://127.0.0.1:{srv.server_address[1]}/#{srv.token}"
    if sys.stdout:  # pythonw has no console
        print(f"Private Media Tools: {url}", flush=True)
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
        if time.monotonic() - srv.last_ping > args.idle_exit and not srv.launcher.busy():
            root.destroy()
            return
        root.after(100, poll)

    root.after(100, poll)
    root.mainloop()
    srv.shutdown()
    srv.server_close()


if __name__ == "__main__":
    main()
