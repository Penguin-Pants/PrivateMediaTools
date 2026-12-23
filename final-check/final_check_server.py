"""Final Check local server.

Double-click final-check.pyw to start. The server listens on 127.0.0.1 only, on a random port, and each
request needs the random token of this start. It never changes a photo or a video.
"""
import argparse
import functools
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

try:
    import reader
    import store
    IMPORT_ERROR = None
except ImportError as err:  # reported by main()
    IMPORT_ERROR = err

HERE = Path(__file__).resolve().parent
PAGE = "final-check.html"
MAX_BODY = 20_000
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "media-src 'self'; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
TYPES = {".css": "text/css; charset=utf-8", ".woff2": "font/woff2", ".html": "text/html; charset=utf-8"}
# The page can read these files only. The address never becomes a path.
FILES = {"/design/" + p.relative_to(HERE / "design").as_posix(): p for p in (HERE / "design").rglob("*") if p.suffix in TYPES}
FILES["/"] = FILES["/" + PAGE] = HERE / PAGE
UNEXPECTED = "This action did not finish. Try again."


class Pictures:
    """Make the pictures for the page, one at a time. Small ones stay in memory."""

    def __init__(self):
        self.lock = threading.Lock()
        self.small = functools.lru_cache(maxsize=300)(self.make)

    def make(self, path, stamp, seconds, box, side):
        return reader.jpeg(Path(path), seconds, box, side)

    def get(self, path, seconds, box, side):
        with self.lock:
            return (self.small if box else self.make)(str(path), store.stamp(path), seconds, box, side)


class Handler(BaseHTTPRequestHandler):
    server_version = "FinalCheck"
    sys_version = ""

    def log_message(self, *args):
        pass

    def head(self, status, kind, length, **more):
        self.send_response(status)
        for name, value in {"Content-Type": kind, "Content-Length": str(length), "Cache-Control": "no-store",
                            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                            "Content-Security-Policy": CSP, **more}.items():
            self.send_header(name, value)
        self.end_headers()

    def reply(self, status, body, kind):
        self.head(status, kind, len(body))
        self.wfile.write(body)

    def send_json(self, status, value):
        self.reply(status, json.dumps(value).encode(), "application/json")

    def right_host(self):
        # Another website must not reach this server through its own host name.
        if self.headers.get("Host") == f"127.0.0.1:{self.server.server_address[1]}":
            return True
        self.send_json(403, {"error": "forbidden"})
        return False

    def right_token(self, given):
        if secrets.compare_digest((given or "").encode("utf-8", "replace"), self.server.token.encode()):
            self.server.last_ping = time.monotonic()
            return True
        self.send_json(401, {"error": "This page is from an earlier start. Close it and open Final Check again."})
        return False

    def do_GET(self):
        if not self.right_host():
            return
        url = urlsplit(self.path)
        if url.path in FILES:
            file = FILES[url.path]
            self.reply(200, file.read_bytes(), TYPES[file.suffix])
            return
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        # The page shows these two in <img> and <video>, which cannot send a header.
        if url.path not in ("/picture", "/video"):
            self.send_json(404, {"error": "not found"})
            return
        if not self.right_token(query.get("token")):
            return
        try:
            path = self.server.checker.shown_path(query.get("id"))
            if url.path == "/video":
                self.send_video(path)
                return
            box = tuple(float(v) for v in query["box"].split(",")) if query.get("box") else None
            if box and (len(box) != 4 or not all(0 <= v <= 1 for v in box)):
                raise ValueError
            body = self.server.pictures.get(path, max(0.0, float(query.get("time", 0))), box, int(query.get("side", 1920)))
        except (ConnectionError, TimeoutError):
            return
        except Exception:  # noqa: BLE001 - the page shows that the picture is missing
            self.send_json(404, {"error": "The picture could not be made."})
            return
        self.reply(200, body, "image/jpeg")

    def send_video(self, path):
        """Send the part of the video that the player asks for."""
        with open(path, "rb") as file:
            size = os.fstat(file.fileno()).st_size
            wanted = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
            first, last = (int(wanted[1]), int(wanted[2] or size - 1)) if wanted else (0, size - 1)
            last = min(last, size - 1)
            if first > last:
                self.head(416, "video/mp4", 0, **{"Content-Range": f"bytes */{size}"})
                return
            more = {"Content-Range": f"bytes {first}-{last}/{size}"} if wanted else {}
            self.head(206 if wanted else 200, "video/mp4", last - first + 1, **{"Accept-Ranges": "bytes", **more})
            file.seek(first)
            left = last - first + 1
            while left and (part := file.read(min(left, 1024 * 1024))):
                try:
                    self.wfile.write(part)
                except OSError:  # the player closed the connection, as it does after each jump
                    self.close_connection = True
                    return
                left -= len(part)

    def do_POST(self):
        # Read the body before any answer: an unread body resets the connection, and Windows can then drop the answer.
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        data = self.rfile.read(max(0, min(length, 10 * MAX_BODY)))
        if not self.right_host() or not self.right_token(self.headers.get("X-Final-Check-Token")):
            return
        try:
            body = json.loads(data or b"{}")
            if not 0 <= length <= MAX_BODY or not isinstance(body, dict):
                raise ValueError
        except ValueError:
            self.send_json(400, {"error": UNEXPECTED})
            return
        try:
            known = self.act(self.path.removeprefix("/api/"), body)
            self.send_json(200 if known else 404, self.server.checker.state() if known else {"error": "not found"})
        except JobError as err:
            self.send_json(409, {"error": str(err)})
        except Exception:  # noqa: BLE001 - do not show internal details
            self.send_json(500, {"error": UNEXPECTED})

    def act(self, action, body):
        srv, checker = self.server, self.server.checker
        if action == "state":
            if srv.start:
                folder, srv.start = srv.start, None
                checker.open(folder)
        elif action == "open":
            if folder := srv.pick():
                checker.open(folder)
        elif action == "approve":
            checker.approve(body.get("id"), body.get("stamp"))
        elif action == "send-back":
            checker.send_back(body.get("id"), body.get("stamp"), body.get("wrong") or [])
        elif action == "every":
            checker.examine_all(body.get("id"))
        elif action == "undo":
            checker.undo()
        else:
            return False
        return True


def make_server(pick, start=None, port=0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    srv.token = secrets.token_urlsafe(32)
    srv.checker, srv.pictures = store.Checker(), Pictures()
    srv.pick, srv.start = pick, start
    srv.last_ping = time.monotonic()
    srv.address = f"http://127.0.0.1:{srv.server_address[1]}/{jobfile.launcher_query()}#{srv.token}"
    return srv


def missing_packages():
    text = "Missing packages. Open a terminal in the final-check folder and run: python -m pip install -r requirements.txt"
    try:
        import tkinter
        from tkinter import messagebox

        root = tkinter.Tk()
        root.withdraw()
        messagebox.showerror("Final Check", text)
    except Exception:  # noqa: BLE001 - no screen available
        pass
    sys.exit(f"{IMPORT_ERROR}\n{text}")  # the launcher shows the last line


def main(argv=None):
    parser = argparse.ArgumentParser(description="Final Check local server.")
    parser.add_argument("--no-browser", action="store_true", help="print the address only")
    parser.add_argument("--folder", metavar="PATH", help="open this folder and show no dialogs")
    parser.add_argument("--idle-exit", metavar="SECONDS", type=int, default=300)
    args = parser.parse_args(argv)
    if IMPORT_ERROR is not None:
        missing_packages()

    requests = queue.Queue()

    def pick():
        answer = queue.Queue()
        requests.put(answer)
        return answer.get()

    srv = make_server((lambda: args.folder) if args.folder else pick, args.folder or jobfile.from_environment())
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        if sys.stdout:  # pythonw has no console
            print(f"Final Check: {srv.address}", flush=True)
    except OSError:  # a console-less parent can give a closed output handle
        pass
    if not args.no_browser:
        webbrowser.open(srv.address)

    def idle():
        # The results are saved after each file, so an open check can stop.
        return time.monotonic() - srv.last_ping > args.idle_exit

    if args.folder:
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
                found = ""
                try:
                    root.attributes("-topmost", True)
                    found = filedialog.askdirectory(title="Choose a folder with finished files", mustexist=True, parent=root)
                finally:
                    srv.last_ping = time.monotonic()  # the page waits while the dialog is open
                    answer.put(found)
            if idle():
                root.destroy()
                return
            root.after(100, poll)

        root.after(100, poll)
        root.mainloop()
    srv.checker.close()
    srv.shutdown()
    srv.server_close()


if __name__ == "__main__":
    main()
