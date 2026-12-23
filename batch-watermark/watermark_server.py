"""Batch Watermark local server.

Double-click batch-watermark.pyw to start. The server listens on 127.0.0.1 only, on a random port, and each
request needs the random token of this start. It has no network access.
"""
import argparse
import io
import json
import os
import queue
import secrets
import subprocess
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
    import batch
    import watermark
    IMPORT_ERROR = None
except ImportError as err:  # reported by main()
    IMPORT_ERROR = err

NAME = "Batch Watermark"
HERE = Path(__file__).resolve().parent
PAGE = "batch-watermark.html"
TYPES = {".css": "text/css; charset=utf-8", ".woff2": "font/woff2", ".html": "text/html; charset=utf-8"}
# The page can read these files only. The address never becomes a path.
FILES = {"/": HERE / PAGE, "/" + PAGE: HERE / PAGE,
         **{"/design/" + p.relative_to(HERE / "design").as_posix(): p for p in (HERE / "design").rglob("*") if p.suffix in TYPES}}
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src blob: data:; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
PREVIEW = 1600  # px, longest side
MAX_BODY, MAX_LOGO = 10_000, 100_000_000
UNEXPECTED = "Something went wrong. Try again."


def data_folder():
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else None
    return Path(base or Path.home() / ".local/share") / "PrivateMediaTools" / "watermark"


def open_folder(path):
    if os.name == "nt":
        os.startfile(path)  # noqa: S606 - opens File Explorer
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


class App:
    """State and actions. Paths come from dialogs on this computer or from the launcher, never from the page."""

    def __init__(self, data, pick, job=None, open_folder=open_folder):
        self.data, self.pick, self.job, self.open_folder = Path(data), pick, job, open_folder
        self.lock = threading.Lock()
        self.current = None, None  # (session, photos), replaced as one value
        self.run = None
        self.logo_id = secrets.token_hex(8)  # new for each logo, so that a run uses the logo that its tab shows
        self.logo, self.logo_name, self.settings = None, "", dict(watermark.DEFAULTS)
        self.load()

    def busy(self):
        return bool(self.run and self.run.state == "running")

    def not_busy(self):
        if self.busy():
            raise JobError("Wait until the copies are ready, or stop the run.")

    # The last logo and settings are ready at the next start.
    def load(self):
        try:
            saved = json.loads((self.data / "settings.json").read_text(encoding="utf-8"))
            self.settings = watermark.check_settings(saved["settings"])
            self.logo = watermark.read_logo((self.data / "logo.png").read_bytes())
            self.logo_name = str(saved["logo"])
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def store(self, logo=False):
        """Return a warning if the choices cannot be saved for the next start. The tool still works."""
        try:
            self.data.mkdir(parents=True, exist_ok=True)
            if logo:
                temp = self.data / f".logo-{secrets.token_hex(6)}"
                self.logo.save(temp, "PNG")
                jobfile.replace(temp, self.data / "logo.png")
            jobfile.write_json(self.data / "settings.json", {"logo": self.logo_name, "settings": self.settings})
        except OSError:
            return "The logo and settings could not be saved for the next start. You can still use them now."
        return None

    def set_logo(self, name, data):
        self.not_busy()
        logo = watermark.read_logo(data)
        with self.lock:
            self.not_busy()
            self.logo, self.logo_name, self.logo_id = logo, name[:200], secrets.token_hex(8)
            return {"warning": self.store(logo=True)}

    def logo_png(self):
        with self.lock:
            logo, logo_id = self.logo, self.logo_id
        if not logo:
            return None
        buf = io.BytesIO()
        logo.save(buf, "PNG", compress_level=1)
        return "image/png", buf.getvalue(), {"X-Logo-Id": logo_id}

    def open(self, path):
        with self.lock:
            self.not_busy()
            photos = batch.open_photos(path)
            self.current, self.run = (secrets.token_hex(8), photos), None
            return self.describe()

    def describe(self):
        session, photos = self.current
        return {"session": session, "job": photos.job, "title": photos.title, "note": photos.note, "existing": photos.existing(),
                "photos": [{"id": key, "name": path.name} for key, path in photos.paths.items()], "skipped": photos.skipped}

    def photos(self, session):
        # A tab that opened an earlier folder must not read or write the current one.
        found, photos = self.current
        if not found or found != session:
            raise JobError("A different folder was opened in another tab. Reload this tab.")
        return photos

    def act(self, action, body):
        if action == "start":
            result = {"settings": self.settings, "logo": self.logo_name if self.logo else None}
            if self.job:
                try:
                    result["opened"] = self.open(self.job)
                except (OSError, JobError) as err:
                    result["error"] = f"The job could not be opened. {batch.reason(err)}"
            return result
        if action == "pick":
            self.not_busy()
            path = self.pick()
            return self.open(path) if path else {}
        if action == "run":
            try:
                settings = watermark.check_settings(body["settings"])
            except (KeyError, TypeError, ValueError) as err:
                raise JobError(UNEXPECTED) from err
            with self.lock:  # another tab can open a folder at this moment
                photos = self.photos(body.get("session"))
                self.not_busy()
                if not self.logo:
                    raise JobError("Choose a logo first.")
                if body.get("logo") != self.logo_id:
                    raise JobError("A different logo was chosen in another tab. Choose the logo again in this tab.")
                self.settings = settings
                warning = self.store()
                self.run = batch.Run(photos, watermark.Stamp(self.logo, settings)).start()
            return {**self.run.status(), "warning": warning}
        if action == "progress":
            self.photos(body.get("session"))
            return self.run.status() if self.run else {}
        if action == "stop":
            self.photos(body.get("session"))
            if self.run:
                self.run.stop.set()
            return {}
        if action == "open-output":
            photos = self.photos(body.get("session"))
            try:
                self.open_folder(photos.out)
            except OSError as err:
                raise JobError("The folder could not be opened.") from err
            return {}
        return {} if action == "ping" else None


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "BatchWatermark", ""

    def log_message(self, *args):
        pass

    def reply(self, status, body, kind="application/json", **headers):
        self.send_response(status)
        for name, value in {"Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store",
                            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                            "Content-Security-Policy": CSP, **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, value):
        self.reply(status, json.dumps(value).encode())

    def allowed(self, token=True):
        # Another website must not reach this server through its own host name.
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_address[1]}":
            self.send_json(403, {"error": "forbidden"})
            return False
        if token:
            if not secrets.compare_digest(self.headers.get("X-Watermark-Token", "").encode("utf-8", "replace"), self.server.token.encode()):
                self.send_json(401, {"error": "This page is from an earlier start. Close it and start the tool again."})
                return False
            self.server.last_ping = time.monotonic()
        return True

    def answer(self, make):
        """Send the result of make(). Problems get a message for the user."""
        try:
            result = make()
        except (JobError, ValueError) as err:
            self.send_json(409, {"error": str(err)})
        except OSError as err:
            self.send_json(409, {"error": batch.reason(err)})
        except Exception:  # noqa: BLE001 - do not show internal details
            self.send_json(500, {"error": UNEXPECTED})
        else:
            if isinstance(result, tuple):
                self.reply(200, result[1], result[0], **result[2])
            else:
                self.send_json(404 if result is None else 200, {"error": "not found"} if result is None else result)

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path in FILES:
            if self.allowed(token=False):
                self.reply(200, FILES[url.path].read_bytes(), TYPES[FILES[url.path].suffix])
        elif self.allowed():
            query = {k: v[-1] for k, v in parse_qs(url.query).items()}
            if url.path == "/api/logo":
                self.answer(self.server.app.logo_png)
            elif url.path == "/api/photo":
                self.answer(lambda: self.preview(query))
            else:
                self.send_json(404, {"error": "not found"})

    def preview(self, query):
        path = self.server.app.photos(query.get("session")).paths.get(query.get("id"))
        if path is None:
            return None
        try:
            with self.server.preview_lock:
                kind, data, width, height = watermark.preview(path, PREVIEW)
            return kind, data, {"X-Photo-Size": f"{width}x{height}"}
        except FileNotFoundError:
            raise
        except Exception as err:  # noqa: BLE001 - damaged photo
            raise JobError("This photo cannot be shown.") from err

    def do_POST(self):
        # Read the body before any answer: an unread body resets the connection, and Windows can then drop the answer.
        url = urlsplit(self.path)
        logo = url.path == "/api/logo"
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        good = 0 <= length <= (MAX_LOGO if logo else MAX_BODY)
        body = self.rfile.read(length) if good else b""
        if not good:
            self.close_connection = True
        if not self.allowed():
            return
        if not good:
            self.send_json(413, {"error": "This file is too large. Use a logo below 100 MB."})
        elif logo:
            name = parse_qs(url.query).get("name", ["Logo"])[-1]
            self.answer(lambda: self.server.app.set_logo(name, body))
        else:
            try:
                value = json.loads(body or b"{}")
                if not isinstance(value, dict):
                    raise ValueError
            except ValueError:
                self.send_json(400, {"error": UNEXPECTED})
                return
            self.answer(lambda: self.server.app.act(url.path.removeprefix("/api/"), value))


def make_server(data, pick, port=0, job=None, **actions):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    srv.token = secrets.token_urlsafe(32)
    srv.app = App(data, pick, job, **actions)
    srv.preview_lock = threading.Lock()
    srv.last_ping = time.monotonic()
    return srv


def say(text):
    try:
        if sys.stdout:  # pythonw has no console
            print(text, flush=True)
    except OSError:  # a console-less parent can give a closed output handle
        pass


def missing_packages():
    text = "Missing packages. Open a terminal in the batch-watermark folder and run: python -m pip install -r requirements.txt"
    try:
        import tkinter
        from tkinter import messagebox
        tkinter.Tk().withdraw()
        messagebox.showerror(NAME, text)
    except Exception:  # noqa: BLE001 - no screen
        pass
    sys.exit(f"{IMPORT_ERROR}\n{text}")  # the launcher shows the last line


def main(argv=None):
    parser = argparse.ArgumentParser(description=f"{NAME} local server.")
    parser.add_argument("--no-browser", action="store_true", help="print the address only")
    parser.add_argument("--idle-exit", metavar="SECONDS", type=int, default=300)
    parser.add_argument("--pick", metavar="PATH", help="testing only: use this folder, without a dialog")
    parser.add_argument("--data", metavar="PATH", help="testing only: folder for the last logo and settings")
    args = parser.parse_args(argv)
    if IMPORT_ERROR is not None:
        missing_packages()

    requests = queue.Queue()

    def pick():
        if args.pick:
            return args.pick
        answer = queue.Queue()
        requests.put(answer)
        return answer.get()

    srv = make_server(args.data or data_folder(), pick, job=jobfile.from_environment())
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/{jobfile.launcher_query()}#{srv.token}"
    say(f"{NAME}: {url}")
    if not args.no_browser:
        webbrowser.open(url)

    def idle():
        return time.monotonic() - srv.last_ping > args.idle_exit and not srv.app.busy()

    if args.pick:
        while not idle():
            time.sleep(0.1)
    else:
        serve_dialogs(requests, idle)
    srv.shutdown()
    srv.server_close()


def serve_dialogs(requests, idle):
    """Show folder dialogs until the tool is idle. Runs on the main thread, because tkinter needs that."""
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
                found = filedialog.askdirectory(parent=root, title="Choose a folder with photos", mustexist=True)
            finally:
                answer.put(os.path.normpath(found) if found else "")
        if idle():
            root.destroy()
            return
        root.after(100, poll)

    root.after(100, poll)
    root.mainloop()


if __name__ == "__main__":
    main()
