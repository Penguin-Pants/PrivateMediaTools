import http.client
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jobs  # noqa: E402
import launcher_server  # noqa: E402
import tools  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"photo" * 50


class ServerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.source = self.dir / "source"
        self.source.mkdir()
        (self.source / "a.jpg").write_bytes(JPEG)
        (self.source / "note.txt").write_bytes(b"x")
        self.settings = self.dir / "settings" / "settings.json"
        self.picks = {"folder": [str(self.source)], "files": [], "jobs": [str(self.dir / "jobs")], "program": ["app.exe"]}
        self.opened, self.started = [], []
        self.srv = launcher_server.make_server(
            self.settings, lambda kind: self.picks[kind], open_folder=self.opened.append,
            start=lambda *args: self.started.append(args))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def request(self, method, path, body=None, **headers):
        port = self.srv.server_address[1]
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        headers = {"Host": f"127.0.0.1:{port}", "X-Launcher-Token": self.srv.token, **headers}
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response, data

    def call(self, action, status=200, **body):
        response, data = self.request("POST", "/api/" + action, json.dumps(body))
        self.assertEqual(response.status, status, data)
        return json.loads(data)

    def finish(self):
        deadline = time.monotonic() + 10
        while self.srv.launcher.busy() and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.call("state")

    def test_only_this_computer_and_this_page_get_access(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")
        for headers, status in [({"X-Launcher-Token": "wrong"}, 401), ({"X-Launcher-Token": ""}, 401),
                                ({"Host": "example.com"}, 403)]:
            with self.subTest(headers):
                response, data = self.request("POST", "/api/state", "{}", **headers)
                self.assertEqual(response.status, status)
                self.assertNotIn(str(self.dir).encode(), data)
        self.assertEqual(self.request("GET", "/", Host="example.com")[0].status, 403)
        response, page = self.request("GET", "/")
        self.assertIn(b"<title>Private Media Tools", page)
        self.assertNotIn(self.srv.token.encode(), page)
        self.assertIn("connect-src 'self'", response.getheader("Content-Security-Policy"))
        for path in ("/jobs.py", "/design/README.md", "/design/../launcher/jobs.py", "/design/fonts/", "/design/%2e%2e/README.md"):
            self.assertEqual(self.request("GET", path)[0].status, 404, path)
        self.assertEqual(self.request("POST", "/api/state", "[]")[0].status, 400)
        self.assertEqual(self.request("POST", "/api/state", "x" * 20_000)[0].status, 400)
        self.assertEqual(self.request("POST", "/api/none", "{}")[0].status, 404)

    def test_a_refused_request_is_read_before_the_answer(self):
        # An unread body resets the connection. Windows can then drop the answer.
        port = self.srv.server_address[1]
        for host, token, size, status in [("example.com", self.srv.token, 2, b"403"), (f"127.0.0.1:{port}", "wrong", 2, b"401"),
                                          (f"127.0.0.1:{port}", self.srv.token, 20_000, b"400")]:
            with self.subTest(status), socket.create_connection(("127.0.0.1", port), timeout=10) as connection:
                connection.sendall(f"POST /api/state HTTP/1.1\r\nHost: {host}\r\nX-Launcher-Token: {token}\r\n"
                                   f"Content-Length: {size}\r\n\r\n".encode())
                connection.settimeout(0.2)
                with self.assertRaises(TimeoutError, msg="the answer must wait for the body"):
                    connection.recv(1)
                connection.settimeout(10)
                connection.sendall(b"x" * size)
                answer = b""
                while part := connection.recv(65536):
                    answer += part
                self.assertEqual(answer.split()[1], status)

    def test_page_files_are_served(self):
        _, page = self.request("GET", "/")
        response, css = self.request("GET", "/design/theme.css")
        self.assertEqual((response.status, response.getheader("Content-Type")), (200, "text/css; charset=utf-8"))
        self.assertIn(b'href="design/theme.css"', page)
        fonts = re.findall(rb'url\("(.+?)"\)', css)
        self.assertEqual(len(fonts), 4)
        for font in fonts:
            response, data = self.request("GET", "/design/" + font.decode())
            self.assertEqual((response.status, data[:4]), (200, b"wOF2"))

    def test_text_colors_have_enough_contrast(self):
        css = (tools.REPO / "design/theme.css").read_text(encoding="utf-8")
        tokens = dict(re.findall(r"--([\w-]+): (#\w{6}|var\(--[\w-]+\));", css))

        def light(name):
            value = tokens[name]
            if value.startswith("var"):
                return light(value[6:-1])
            parts = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            parts = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
            return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

        def check(front, back, least):
            high, low = sorted((light("ui-" + front), light("ui-" + back)), reverse=True)
            self.assertGreaterEqual((high + 0.05) / (low + 0.05), least, f"{front} on {back}")

        for back in ("bg", "surface", "surface-raised", "surface-inset"):
            for front in ("text", "text-muted", "link", "danger"):
                check(front, back, 4.5)
            check("focus", back, 3)
            check("control-border", back, 3)
        for back in ("primary", "primary-hover", "primary-active"):
            check("on-primary", back, 4.5)
        for state in ("success", "warning", "danger", "info"):
            check(state, state + "-bg", 4.5)
            check("text", state + "-bg", 4.5)

    def test_new_job_from_pick_to_folder(self):
        self.call("choose-root")
        draft = self.call("add-folder")["draft"]
        self.assertEqual((draft["photos"], draft["videos"], len(draft["problems"])), (1, 0, 1))
        self.call("create", name="Party")
        state = self.finish()
        task = state["task"]
        self.assertEqual((task["state"], task["copied"], task["unsupported"], task["failed"]), ("done", 1, 1, 0))
        self.assertEqual(state["draft"]["sources"], [])
        self.assertEqual([j["folder"] for j in state["jobs"]], ["Party"])
        self.assertEqual((self.dir / "jobs/Party/originals/a.jpg").read_bytes(), JPEG)
        self.call("open", folder="Party")
        self.assertEqual(self.opened, [self.dir / "jobs/Party"])

    def test_bad_requests_change_nothing(self):
        self.call("choose-root")
        self.assertIn("at least one", self.call("create", 409, name="Party")["error"])
        self.call("add-folder")
        self.assertIn("name", self.call("create", 409, name="../out")["error"])
        self.assertIn("not found", self.call("open", 409, folder="..")["error"])
        self.assertEqual(self.opened, [])
        self.assertFalse((self.dir / "jobs").exists())

    def test_cancel_and_second_job_during_an_import(self):
        self.call("choose-root")
        self.call("add-folder")
        started, go = threading.Event(), threading.Event()
        real = jobs.copy_verified

        def slow(*args):
            started.set()
            go.wait(10)
            return real(*args)

        with mock.patch.object(jobs, "copy_verified", slow):
            self.call("create", name="Party")
            self.assertTrue(started.wait(10))
            for action in ("create", "clear", "add-folder", "choose-root"):
                self.assertIn("Wait", self.call(action, 409, name="Other")["error"])
            self.call("cancel")
            go.set()
            state = self.finish()
        self.assertEqual(state["task"]["state"], "cancelled")
        self.assertEqual(list((self.dir / "jobs").iterdir()), [])
        self.assertEqual(state["draft"]["photos"], 1)  # the list stays for another try

    def test_settings_stay_after_a_restart(self):
        self.call("choose-root")
        self.call("choose-program")
        again = launcher_server.Launcher(self.settings, None)
        self.assertEqual((again.root, again.settings["program"]), (self.dir / "jobs", "app.exe"))
        self.settings.write_text("[1")
        self.assertEqual(launcher_server.Launcher(self.settings, None).root.name, "Private Media Jobs")

    def test_start_passes_the_tool_and_the_program(self):
        self.call("choose-program")
        self.call("start", tool="video")
        self.assertEqual(self.started, [("video", "app.exe")])

    def test_internal_errors_have_no_details(self):
        with mock.patch.object(self.srv.launcher, "act", side_effect=RuntimeError("secret path")):
            self.assertEqual(self.call("state", 500)["error"], launcher_server.UNEXPECTED)

    def test_cloud_folders(self):
        for path, synced in [("/home/me/OneDrive - Home/Jobs", True), ("/x/Dropbox/a", True), ("/x/Private Media Jobs", False)]:
            self.assertEqual(launcher_server.is_synced(path), synced)


class StartTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" or (os.environ.get("DISPLAY") and importlib.util.find_spec("tkinter")),
                         "needs a desktop and tkinter")
    def test_start_file_runs_and_stops_without_a_page(self):
        start = Path(__file__).resolve().parents[1] / "Private Media Tools.pyw"
        done = subprocess.run([sys.executable, str(start), "--no-browser", "--idle-exit", "1"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stdout, r"http://127\.0\.0\.1:\d+/#\S{40,}")


class ToolTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)

    def test_every_listed_tool_starts_a_file_that_exists(self):
        self.assertEqual({t["id"] for t in tools.TOOLS}, set(tools.STARTERS))
        for path in ("local-video-pixelator/app.py", "bulk-speed-pixelator/bulk-speed-pixelator.pyw",
                     "frame-extractor/index.html", "bgremover/Start BGremover.cmd", "bgremover/scripts/serve.mjs",
                     "red-light-corrector/launch.mjs", "red-light-corrector/packaging/build.mjs"):
            self.assertTrue((tools.REPO / path).is_file(), path)

    def test_page_markers_match_the_tools(self):
        self.assertIn("<title>BGremover", (tools.REPO / "bgremover/web/index.html").read_text(encoding="utf-8"))
        self.assertIn("Red Light Corrector", (tools.REPO / "red-light-corrector/video.html").read_text(encoding="utf-8"))

    def test_problems_have_clear_messages(self):
        with self.assertRaisesRegex(jobs.JobError, "Choose the program"):
            tools.start("video", None, self.repo)
        with self.assertRaisesRegex(jobs.JobError, "saved location"):
            tools.start("video", str(self.repo / "gone.exe"), self.repo)
        with self.assertRaisesRegex(jobs.JobError, "unknown"):
            tools.start("other", None, self.repo)
        (self.repo / "red-light-corrector").mkdir()
        with mock.patch.object(tools.shutil, "which", return_value=None):
            with self.assertRaisesRegex(jobs.JobError, "Node.js"):
                tools.start("red-video", None, self.repo)

    @unittest.skipIf(os.name == "nt", "the Windows start file does the setup")
    def test_background_tool_asks_for_its_setup(self):
        with mock.patch.object(tools, "serves", return_value=False), mock.patch.object(tools, "spawn") as spawn, \
                mock.patch.object(tools.shutil, "which", return_value="node"):
            with self.assertRaisesRegex(jobs.JobError, "npm run setup"):
                tools.start("background", None, self.repo)
            spawn.assert_not_called()
            for path in ("node_modules", tools.BG_MODEL):
                (self.repo / "bgremover" / path).mkdir(parents=True)
            tools.start("background", None, self.repo)
            spawn.assert_called_once()

    def red_light(self):
        folder = self.repo / "red-light-corrector"
        dist = folder / "dist/red-light-corrector"
        for part in ("src", "video", "packaging", "design/fonts"):
            (folder / part).mkdir(parents=True)
        (folder / "src/app.js").write_text("")
        dist.mkdir(parents=True)
        for name in ("SHA256SUMS.txt", "index.html"):
            (dist / name).write_text("")
        return folder, dist

    def test_old_red_light_build_is_found(self):
        folder, dist = self.red_light()
        os.utime(folder / "src/app.js", (1000, 1000))
        self.assertTrue(tools.red_light_is_current(folder))
        theme = folder / "design/theme.css"
        theme.write_text("")
        os.utime(theme, (4000000000, 4000000000))
        self.assertFalse(tools.red_light_is_current(folder))
        theme.unlink()
        os.utime(dist / "SHA256SUMS.txt", (500, 500))
        self.assertFalse(tools.red_light_is_current(folder))

    def test_red_light_photos_build_then_open(self):
        folder, dist = self.red_light()
        os.utime(dist / "SHA256SUMS.txt", (500, 500))
        opened = threading.Event()
        with mock.patch.object(tools.shutil, "which", return_value="node"), \
                mock.patch.object(tools, "console") as console, \
                mock.patch.object(tools, "open_page", side_effect=lambda url: opened.set()) as page:
            tools.start("red-photo", None, self.repo)
            self.assertTrue(opened.wait(5))
        console.assert_called_once_with(["node", "packaging/build.mjs"], folder)
        page.assert_called_once_with((dist / "index.html").as_uri())

    def test_console_runs_a_program_from_a_folder_with_spaces(self):
        folder = self.repo / "a folder & more"
        folder.mkdir()
        script = folder / "my script.py"
        script.write_text("open('ran.txt', 'w').close()")
        self.assertEqual(tools.console([sys.executable, str(script)], folder).wait(20), 0)
        self.assertTrue((folder / "ran.txt").exists())


if __name__ == "__main__":
    unittest.main()
