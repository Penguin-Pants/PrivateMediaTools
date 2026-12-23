"""Media Sorter local server.

Double-click media-sorter.pyw to start. The server listens on 127.0.0.1 only, on a random port, and each
request needs the random token of this start. It never changes, moves or deletes a photo or video.
"""
import argparse
import json
import os
import queue
import re
import secrets
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import jobfile
from jobfile import JobError
from sources import CHOICES, choices_dir, open_files

try:
    import analysis
    IMPORT_ERROR = None
except ImportError as err:  # reported by main()
    IMPORT_ERROR = err

PAGE = "media-sorter.html"
MAX_BODY = 1_000_000
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "media-src 'self'; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
DESIGN = Path(__file__).resolve().parent / "design"
DESIGN_TYPES = {".css": "text/css; charset=utf-8", ".woff2": "font/woff2"}
DESIGN_FILES = {"/design/" + p.relative_to(DESIGN).as_posix(): p for p in DESIGN.rglob("*") if p.suffix in DESIGN_TYPES}
# Chrome plays a MOV file from an iPhone only if it is named as MP4.
TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".mp4": "video/mp4", ".mov": "video/mp4"}
UNEXPECTED = "Something went wrong. Try again."
CLOSED = "Other files were opened in a different tab. Reload this tab."


class Open:
    """The files of one opened folder or job, and the groups that are ready."""

    def __init__(self, source):
        self.source = source
        self.id = secrets.token_hex(8)
        self.groups, self.ready, self.stop = [], False, False
        self.problem = None
        self.copy = None
        self.lock = threading.Lock()
        threading.Thread(target=self.analyze, daemon=True).start()

    def analyze(self):
        try:
            analysis.analyze(list(self.source.files.values()), self.groups.append, lambda: self.stop)
        except Exception:  # noqa: BLE001 - the page must show a result
            self.problem = "The files could not be prepared. Close the tool and try again."
        self.ready = True

    def status(self, first):
        ready = self.ready  # read it before the groups, so that no group is missed
        groups = self.groups[first:]
        return {"groups": [[{**{k: f[k] for k in ("id", "name", "kind", "choice", "error", "date", "dated")}, "thumb": "look" in f}
                            for f in g] for g in groups],
                "ready": ready, "problem": self.problem, "copy": self.copy}

    def choose(self, choices):
        files = self.source.files
        if not isinstance(choices, dict) or not choices or not choices.keys() <= files.keys() \
                or any(c not in CHOICES for c in choices.values()):
            raise JobError("This choice is not valid. Reload this tab.")
        with self.lock:
            self.source.choose(choices)
            for key, choice in choices.items():
                files[key]["choice"] = choice

    def copying(self):
        return bool(self.copy and self.copy["state"] == "running")

    def start_copy(self):
        with self.lock:
            if self.source.is_job or self.copying():
                raise JobError("The copy cannot start now.")
            self.copy = {"state": "running", "count": 0, "index": 0, "copied": 0, "failed": []}
        threading.Thread(target=self.run_copy, args=(self.copy,), daemon=True).start()

    def run_copy(self, task):
        try:
            self.source.copy_kept(task)
        except JobError as err:
            task["problem"] = str(err)
        except Exception:  # noqa: BLE001 - the page must show a result
            task["problem"] = "The kept files could not be copied. Your files are unchanged."
        task["state"] = "done"


class Handler(BaseHTTPRequestHandler):
    server_version = "MediaSorter"
    sys_version = ""

    def log_message(self, *args):
        pass

    def head(self, status, kind, length, **headers):
        self.send_response(status)
        for name, value in {"Content-Type": kind, "Content-Length": str(length), "Cache-Control": "no-store",
                            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                            "Content-Security-Policy": CSP, **headers}.items():
            self.send_header(name, value)
        self.end_headers()

    def reply(self, status, body, kind):
        self.head(status, kind, len(body))
        self.wfile.write(body)

    def send_json(self, status, value):
        self.reply(status, json.dumps(value).encode(), "application/json")

    def allowed(self, query):
        """Check the host and the token. An <img> cannot send a header, so its address has the token."""
        # Another website must not reach this server through its own host name.
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_address[1]}":
            self.send_json(403, {"error": "forbidden"})
            return False
        if not urlsplit(self.path).path.startswith("/api/"):
            return True
        token = self.headers.get("X-Sorter-Token") or query.get("t", "")
        if not secrets.compare_digest(token.encode("utf-8", "replace"), self.server.token.encode()):
            self.send_json(401, {"error": "This page is from an earlier start. Close it and open the tool again."})
            return False
        self.server.last_ping = time.monotonic()
        return True

    def opened(self, query):
        opened = self.server.opened
        if not opened or query.get("session") != opened.id:
            raise JobError(CLOSED)
        return opened

    def do_GET(self):
        url = urlsplit(self.path)
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        if not self.allowed(query):
            return
        if url.path in ("/", "/" + PAGE):
            self.reply(200, Path(__file__).with_name(PAGE).read_bytes(), "text/html; charset=utf-8")
        elif url.path in DESIGN_FILES:
            file = DESIGN_FILES[url.path]
            self.reply(200, file.read_bytes(), DESIGN_TYPES[file.suffix])
        elif url.path in ("/api/thumb", "/api/file"):
            try:
                file = self.opened(query).source.files.get(query.get("id"))
            except JobError as err:
                self.send_json(409, {"error": str(err)})
                return
            if not file or not file["path"] or (url.path == "/api/thumb" and "look" not in file):
                self.send_json(404, {"error": "not found"})
            elif url.path == "/api/thumb":
                self.reply(200, file["look"]["thumb"], "image/jpeg")
            else:
                self.send_file(file["path"])
        else:
            self.send_json(404, {"error": "not found"})

    def send_file(self, path):
        kind = TYPES.get(path.suffix.lower())
        try:
            if not kind:  # a browser cannot show HEIC
                self.reply(200, analysis.jpeg(*analysis.upright(path), 92), "image/jpeg")
                return
            file = open(path, "rb")
        except ConnectionError:
            return
        except Exception:  # noqa: BLE001 - the page shows that the file is not readable
            self.send_json(500, {"error": "The file could not be read."})
            return
        with file:
            size = os.fstat(file.fileno()).st_size
            first, last, headers = 0, size - 1, {"Accept-Ranges": "bytes"}
            wanted = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            if wanted and any(wanted.groups()):
                if wanted[1]:
                    first, last = int(wanted[1]), min(int(wanted[2] or last), last)
                else:
                    first = max(0, size - int(wanted[2]))
                if first > last:
                    self.head(416, kind, 0, **{"Content-Range": f"bytes */{size}"})
                    return
                headers["Content-Range"] = f"bytes {first}-{last}/{size}"
            try:
                self.head(206 if "Content-Range" in headers else 200, kind, last - first + 1, **headers)
                file.seek(first)
                left = last - first + 1
                while left > 0 and (part := file.read(min(left, 256 * 1024))):
                    self.wfile.write(part)
                    left -= len(part)
                    self.server.last_ping = time.monotonic()
            except ConnectionError:  # the browser stops the request when the user goes to the next file
                self.close_connection = True

    def do_POST(self):
        # Read the body before any answer: an unread body resets the connection, and Windows can then drop the answer.
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        data = self.rfile.read(max(0, min(length, MAX_BODY)))
        url = urlsplit(self.path)
        if not self.allowed({}):
            return
        try:
            if not 0 <= length <= MAX_BODY:
                raise ValueError
            body = json.loads(data or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            self.send_json(400, {"error": UNEXPECTED})
            return
        try:
            result = self.act(url.path.removeprefix("/api/"), body)
        except JobError as err:
            self.send_json(409, {"error": str(err)})
        except PermissionError:
            self.send_json(409, {"error": "Access was denied. Another program can have the file open."})
        except Exception:  # noqa: BLE001 - do not show internal details
            self.send_json(500, {"error": UNEXPECTED})
        else:
            self.send_json(404 if result is None else 200, {"error": "not found"} if result is None else result)

    def act(self, action, body):
        srv = self.server
        if action == "start":
            return self.open(srv.job) if srv.job else {}
        if action == "pick":
            path = srv.pick()
            return self.open(path) if path else {}
        if action == "status":
            first = body.get("first")
            return self.opened(body).status(first if isinstance(first, int) and first >= 0 else 0)
        if action == "choose":
            self.opened(body).choose(body.get("choices"))
            return {}
        if action == "copy":
            self.opened(body).start_copy()
            return {}
        return None

    def open(self, path):
        srv = self.server
        with srv.open_lock:
            if srv.opened and srv.opened.copying():
                raise JobError("Wait until the kept files are copied.")
            source = open_files(path, srv.store)
            if srv.opened:
                srv.opened.stop = True
            srv.opened = Open(source)
            return {"session": srv.opened.id, "job": source.is_job, "title": source.title, "count": len(source.files)}


def make_server(pick, job=None, store=None, port=0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    srv.token = secrets.token_urlsafe(32)
    srv.pick, srv.job, srv.store = pick, job, Path(store) if store else choices_dir()
    srv.opened, srv.open_lock = None, threading.Lock()
    srv.last_ping = time.monotonic()
    return srv


def say(text):
    try:
        if sys.stdout:  # pythonw has no console
            print(text, flush=True)
    except OSError:  # a console-less parent can give a closed output handle
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="Media Sorter local server.")
    parser.add_argument("--no-browser", action="store_true", help="print the address only")
    parser.add_argument("--idle-exit", metavar="SECONDS", type=int, default=300)
    parser.add_argument("--pick", metavar="PATH", help="testing only: the answer of the folder dialog")
    parser.add_argument("--choices-dir", metavar="PATH", help="testing only")
    args = parser.parse_args(argv)
    if sys.version_info < (3, 10):
        sys.exit("Media Sorter needs Python 3.10 or newer.")
    if IMPORT_ERROR is not None:
        text = "Missing packages. Open a terminal in the sorter folder and run: python -m pip install -r requirements.txt"
        try:
            import tkinter
            from tkinter import messagebox
            root = tkinter.Tk()
            root.withdraw()
            messagebox.showerror("Media Sorter", text)
        except Exception:  # noqa: BLE001 - no screen available
            pass
        sys.exit(f"{IMPORT_ERROR}\n{text}")  # the launcher shows the last line

    requests = queue.Queue()

    def pick():
        answer = queue.Queue()
        requests.put(answer)
        return answer.get()

    srv = make_server((lambda: args.pick) if args.pick else pick, jobfile.from_environment(), args.choices_dir)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/{jobfile.launcher_query()}#{srv.token}"
    say(f"Media Sorter: {url}")
    if not args.no_browser:
        webbrowser.open(url)

    def idle():
        return time.monotonic() - srv.last_ping > args.idle_exit and not (srv.opened and srv.opened.copying())

    if args.pick:
        while not idle():
            time.sleep(0.1)
    else:
        import tkinter
        from tkinter import filedialog

        root = tkinter.Tk()
        root.withdraw()

        def poll():
            try:
                answer = requests.get_nowait()
            except queue.Empty:
                pass
            else:
                found = None
                try:
                    root.attributes("-topmost", True)
                    found = filedialog.askdirectory(title="Choose a folder with photos and videos", mustexist=True, parent=root)
                finally:
                    answer.put(found)
            if idle():
                root.destroy()
                return
            root.after(100, poll)

        root.after(100, poll)
        root.mainloop()
    srv.shutdown()
    srv.server_close()


if __name__ == "__main__":
    main()
