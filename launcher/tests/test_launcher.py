import http.client
import http.server
import importlib.util
import json
import os
import re
import select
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
import jobfile  # noqa: E402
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
            start=lambda *args, **more: self.started.append((*args, more["job"])))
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
        self.assertEqual(self.started, [("video", "app.exe", None)])

    def make_job(self):
        self.call("choose-root")
        (self.source / "b.mov").write_bytes(b"\0\0\0\x14ftypqt  " + b"video" * 5000)
        os.utime(self.source / "b.mov", (1_600_000_000, 1_600_000_000))
        self.call("add-folder")
        self.call("create", name="Party")
        self.finish()
        folder = self.dir / "jobs/Party"
        return folder, next(i for i in jobfile.read_job(folder)["items"] if i["kind"] == "video")

    def test_start_passes_the_job(self):
        folder, _ = self.make_job()
        self.call("start", tool="video", job="Party")
        self.assertEqual(self.started, [("video", None, folder)])
        for name in ("..", "Other", "Party/originals"):
            self.assertIn("not found", self.call("start", 409, tool="video", job=name)["error"])
        self.assertEqual(len(self.started), 1)

    def test_the_page_gets_the_result_of_a_start(self):
        report = {"state": "stopped", "message": "Gone.", "details": ""}
        self.srv.launcher.start_tool = lambda *args, **more: report
        self.assertEqual(self.call("start", tool="photo")["starts"], {"photo": report})
        self.assertEqual(self.call("ping")["starts"], {"photo": report})

        def fail(*args, **more):
            raise jobs.JobError("Choose the program.")
        self.srv.launcher.start_tool = fail
        self.call("start", 409, tool="photo")
        self.assertEqual(self.call("ping")["starts"], {}, "the old result is gone")

    def test_a_refusal_waits_for_the_whole_request(self):
        # An early answer with an unread body resets the connection. Windows can then drop the answer.
        port = self.srv.server_address[1]
        wrong, other = (f"127.0.0.1:{port}", "wrong"), ("example.com", self.srv.token)
        for method, path, (host, token), status in (
                ("POST", "/api/frame?job=Party", wrong, b"401"), ("POST", "/api/frame?job=Party", other, b"403"),
                ("GET", "/api/movie?job=Party", wrong, b"401"), ("GET", "/api/movie?job=Party", other, b"403"),
                ("POST", "/api/ping", wrong, b"401"), ("POST", "/api/ping", other, b"403")):
            with self.subTest(method=method, path=path, status=status), \
                    socket.create_connection(("127.0.0.1", port), timeout=10) as client:
                client.sendall(f"{method} {path} HTTP/1.1\r\nHost: {host}\r\nX-Launcher-Token: {token}\r\n"
                               "Content-Length: 20\r\n\r\nfirst half".encode())
                self.assertEqual(select.select([client], [], [], 0.2)[0], [], "answered too early")
                client.sendall(b"other half")
                self.assertEqual(client.recv(100).split()[1], status)

    def test_frame_extractor_reads_a_movie_and_saves_frames(self):
        folder, item = self.make_job()
        response, page = self.request("GET", "/frame-extractor/index.html?job=Party")
        self.assertEqual(response.status, 200)
        self.assertIn(b"<title>Frame Extractor", page)
        self.assertNotIn(self.srv.token.encode(), page)
        found = self.call("movies", job="Party")
        self.assertEqual([(m["id"], m["name"], m["modified"]) for m in found["items"]], [(item["id"], "b.mov", 1_600_000_000_000)])
        address = f"job=Party&item={item['id']}"
        response, data = self.request("GET", "/api/movie?" + address)
        self.assertEqual(data, (self.source / "b.mov").read_bytes())
        clip = "/api/movie?" + address + "&clip=" + found["items"][0]["clip"]
        response, part = self.request("GET", clip, Range="bytes=2-6", **{"X-Launcher-Token": ""})
        self.assertEqual((response.status, part), (206, data[2:7]))
        self.assertEqual(response.getheader("Content-Range"), f"bytes 2-6/{len(data)}")
        self.assertEqual(self.request("GET", clip, Range="bytes=-4")[1], data[-4:])
        self.assertEqual(self.request("GET", clip, Range="bytes=7-2")[0].status, 416)
        self.assertEqual(self.request("GET", clip + "x", **{"X-Launcher-Token": ""})[0].status, 401)
        save = f"/api/frame?{address}&date=1600000001500&name="
        for name in ("b_frame.jpg", "b_frame%20(2).jpg"):
            response, data = self.request("POST", save + "b_frame.jpg", b"\xff\xd8\xffpicture")
            self.assertEqual((response.status, json.loads(data)["file"]), (200, "edited/" + name.replace("%20", " ")))
        self.assertEqual((folder / "edited/b_frame.jpg").stat().st_mtime, 1_600_000_001.5)
        frame = jobfile.read_job(folder)["items"][-1]
        self.assertEqual((frame["made_from"], frame["kind"], frame["status"]), (item["id"], "photo", "new"))
        for method, path in (("GET", "/api/movie?" + address), ("POST", save + "x.jpg")):
            self.assertEqual(self.request(method, path, b"x", **{"X-Launcher-Token": "wrong"})[0].status, 401)
            self.assertEqual(self.request(method, path, b"x", Host="example.com")[0].status, 403)
        for name in ("..%2Fx.jpg", "x.exe", "x.webp", "x.png", ".jpg", "a%3Ab.jpg", ""):
            self.assertEqual(self.request("POST", save + name, b"x" * 100_000)[0].status, 409, name)
        self.assertEqual(self.request("POST", save.replace(item["id"], "other") + "x.jpg", b"x")[0].status, 409)
        self.assertEqual(sorted(p.name for p in (folder / "edited").iterdir()), ["b_frame (2).jpg", "b_frame.jpg"])

    def test_the_launcher_stays_after_it_opened_a_tool(self):
        self.srv.last_ping = time.monotonic() - 1000
        self.assertTrue(launcher_server.idle(self.srv, 300))
        self.call("start", tool="photo", job="")
        self.srv.last_ping = time.monotonic() - 1000
        self.assertFalse(launcher_server.idle(self.srv, 300))
        self.srv.last_ping = time.monotonic() - launcher_server.KEEP - 1
        self.assertTrue(launcher_server.idle(self.srv, 300))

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
        for path in ("local-video-pixelator/app.py", "bulk-speed-pixelator/bulk-speed-pixelator.pyw", "batch-watermark/batch-watermark.pyw",
                     "sorter/media-sorter.pyw", "frame-extractor/index.html", "bgremover/Start BGremover.cmd", "bgremover/scripts/serve.mjs",
                     "red-light-corrector/launch.mjs", "red-light-corrector/packaging/build.mjs",
                     "final-check/final-check.pyw"):
            self.assertTrue((tools.REPO / path).is_file(), path)

    def test_page_markers_match_the_tools(self):
        self.assertIn("<title>BGremover", (tools.REPO / "bgremover/web/index.html").read_text(encoding="utf-8"))
        self.assertIn("Red Light Corrector", (tools.REPO / "red-light-corrector/video.html").read_text(encoding="utf-8"))

    def test_sorter_opens_a_job_with_rejected_files_only(self):
        source = self.repo / "a.jpg"
        source.write_bytes(b"\xff\xd8\xff")
        folder, _ = jobs.create_job(self.repo / "Jobs", "Party", *jobs.scan([source], self.repo / "Jobs"))
        jobfile.update_job(folder, lambda job: job["items"][0].update(selected=False))
        with mock.patch.object(tools, "spawn") as spawn:
            tools.start("sort", None, self.repo, folder)
            with self.assertRaisesRegex(jobs.JobError, "no photos"):
                tools.start("photo", None, self.repo, folder)
        spawn.assert_called_once_with([sys.executable, "media-sorter.pyw"], self.repo / "sorter", folder, mock.ANY)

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

    @unittest.skipIf(os.name == "nt", "Windows checks setup in the start script")
    def test_background_tool_asks_for_its_setup(self):
        with mock.patch.object(tools, "serves", return_value=False), mock.patch.object(tools, "spawn") as spawn, \
                mock.patch.object(tools.shutil, "which", return_value="node"), mock.patch.object(tools.subprocess, "run") as check:
            check.return_value.returncode = 1
            with self.assertRaisesRegex(jobs.JobError, "npm run setup"):
                tools.start("background", None, self.repo)
            spawn.assert_not_called()
            check.return_value.returncode = 0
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

    def start_red_light(self, running, **options):
        opened, calls = threading.Event(), []
        console = mock.Mock(side_effect=lambda args, cwd: calls.append((args[1], cwd)) or mock.Mock(
            poll=lambda: 0 if "build" in args[1] else None))
        with mock.patch.object(tools.shutil, "which", return_value="node"), mock.patch.object(tools, "console", console), \
                mock.patch.object(tools, "serves", side_effect=lambda url, title: running or any(c[0] == "launch.mjs" for c in calls)), \
                mock.patch.object(tools, "open_running", side_effect=lambda *args: opened.set()) as page:
            tools.start("red-photo", None, self.repo, **options)
            self.assertTrue(opened.wait(5))
        return calls, page

    def test_red_light_requires_explicit_setup(self):
        folder, dist = self.red_light()
        os.utime(dist / "SHA256SUMS.txt", (500, 500))
        with self.assertRaisesRegex(jobs.JobError, "packaging/build.mjs"):
            self.start_red_light(False)
        (dist / "SHA256SUMS.txt").touch()
        calls, page = self.start_red_light(False)
        self.assertEqual(calls, [("launch.mjs", dist)])
        page.assert_called_once_with("http://127.0.0.1:18749/index.html", None)
        calls, page = self.start_red_light(True)
        self.assertEqual(calls, [])

    def make_job(self, kind="photo"):
        folder = self.repo / "a job & more"
        folder.mkdir()
        jobfile.write_json(folder / "job.json", {"format": jobfile.FORMAT, "version": 1, "state": "ready",
                                                 "items": [jobfile.new_item(kind, "originals/a")]})
        return folder

    def test_a_tool_gets_the_job_in_its_environment(self):
        job = self.make_job()
        with mock.patch.dict(os.environ, {jobfile.VARIABLE: "old"}), mock.patch.object(tools.subprocess, "Popen") as run:
            for tool in ("watermark", "photo"):
                tools.start(tool, None, self.repo, job=job)
                self.assertEqual(run.call_args.kwargs["env"][jobfile.VARIABLE], str(job))
            tools.start("photo", None, self.repo)
            self.assertNotIn(jobfile.VARIABLE, run.call_args.kwargs["env"])
            with self.assertRaisesRegex(jobs.JobError, "no videos for Local Video Pixelator"):
                tools.start("video", "app.exe", self.repo, job=job)

    def test_a_tool_does_not_inherit_the_output_handles_of_the_launcher(self):
        # pythonw has no console. A tool with inherited, invalid handles crashed at its first print and never opened a page.
        job = self.make_job()
        with mock.patch.object(tools.subprocess, "Popen") as run:
            tools.start("watermark", None, self.repo, job=job)
            self.assertIsNotNone(run.call_args.kwargs["stdout"])
            self.assertEqual(run.call_args.kwargs["stderr"], tools.subprocess.STDOUT)

    def start_script(self, code, tool="watermark", **options):
        """Start a tool that is only this Python code."""
        folder = self.repo / "batch-watermark"
        folder.mkdir(exist_ok=True)
        (folder / "batch-watermark.pyw").write_text(code, encoding="utf-8")
        return tools.start(tool, None, self.repo, **options)

    def wait_for(self, report, state):
        deadline = time.monotonic() + 20
        while report["state"] != state and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(report["state"], state, report)

    def test_a_crash_at_the_start_shows_the_error(self):
        report = self.start_script("def main():\n    raise ValueError('no logo é')\nmain()\n", job=self.make_job())
        self.assertIn("Batch Watermark is starting with the job a job & more.", report["message"])
        self.wait_for(report, "stopped")
        self.assertEqual(report["message"], "Batch Watermark stopped before its page opened. ValueError: no logo é")
        self.assertTrue(report["details"].startswith("Traceback"), report)
        self.assertIn("line 2, in main", report["details"])

    def test_a_stop_without_an_error_text_shows_the_exit_code(self):
        report = self.start_script("raise SystemExit(7)")
        self.wait_for(report, "stopped")
        self.assertIn("It gave no error text (exit code 7).", report["message"])
        self.assertEqual(report["details"], "")

    def test_a_crash_just_after_the_page_address(self):
        report = self.start_script("print('http://127.0.0.1:1/', flush=True)\nraise ValueError('late')")
        self.wait_for(report, "stopped")
        self.assertEqual(report["message"], "Batch Watermark stopped with an error. ValueError: late")

    def test_a_long_output_is_cut_at_the_start(self):
        report = self.start_script("print('x' * 100_000)\nraise SystemExit('the end')")
        self.wait_for(report, "stopped")
        self.assertTrue(report["message"].endswith(" the end"), report["message"][-80:])
        self.assertLess(len(report["details"]), 10_000)

    def test_an_open_tool_shows_only_a_later_crash(self):
        (self.repo / "batch-watermark").mkdir()
        stop = self.repo / "batch-watermark/stop"
        code = ("import pathlib, time\nprint('Tool: http://127.0.0.1:1234/#token', flush=True)\n"
                "while not pathlib.Path('stop').exists(): time.sleep(0.02)\n")
        report = self.start_script(code)
        self.wait_for(report, "open")
        self.assertEqual(report["message"], "")
        stop.touch()
        self.wait_for(report, "closed")
        self.assertEqual(report["message"], "")
        stop.unlink()
        report = self.start_script(code + "raise RuntimeError('disk')")
        self.wait_for(report, "open")
        stop.touch()
        self.wait_for(report, "stopped")
        self.assertEqual(report["message"], "Batch Watermark stopped with an error. RuntimeError: disk")
        self.assertNotIn("#token", report["details"])

    def test_a_tool_that_does_not_open_its_page_is_shown(self):
        (self.repo / "batch-watermark").mkdir()
        stop = self.repo / "batch-watermark/stop"
        self.addCleanup(stop.touch)
        with mock.patch.object(tools, "SLOW", 0.1):
            report = self.start_script("import pathlib, time\nwhile not pathlib.Path('stop').exists(): time.sleep(0.02)\n"
                                       "print('http://127.0.0.1:1/', flush=True)\ntime.sleep(0.8)")
            self.wait_for(report, "slow")
            self.assertIn("Batch Watermark has not opened its page yet.", report["message"])
            stop.touch()
            self.wait_for(report, "open")
        self.wait_for(report, "closed")  # Windows cannot delete the folder of a program that still runs

    def test_a_program_with_its_own_window_points_to_that_window(self):
        for code, state in ((0, "stopped"), (None, "open")):
            with mock.patch.object(tools, "WINDOWS", True), mock.patch.object(tools, "serves", side_effect=[False, code is None, True]), \
                    mock.patch.object(tools, "console", return_value=mock.Mock(poll=lambda: code)):  # noqa: B023
                report = tools.start("background", None, self.repo)
                self.wait_for(report, state)
        with mock.patch.object(tools, "console", return_value=mock.Mock(poll=lambda: 0)), \
                mock.patch.object(tools, "serves", return_value=False), mock.patch.object(tools.shutil, "which", return_value="node"):
            _, dist = self.red_light()
            (dist / "video.html").touch()
            report = tools.start("red-video", None, self.repo)
            self.wait_for(report, "stopped")
        self.assertIn("Red Light Corrector: videos stopped before its page opened. Its window showed the error.", report["message"])

    def test_the_video_program_does_not_report_its_page(self):
        code = []
        with mock.patch.object(tools, "spawn", return_value=mock.Mock(poll=lambda: code[0] if code else None)):
            report = tools.start("video", sys.executable, self.repo)
            self.wait_for(report, "open")
            self.assertEqual(report["message"], "Local Video Pixelator was started. It opens its page itself.")
            code.append(0)
            self.wait_for(report, "closed")
            self.assertEqual(report["message"], "")
        with mock.patch.object(tools, "spawn", return_value=mock.Mock(poll=lambda: 0)):
            self.wait_for(tools.start("video", sys.executable, self.repo), "closed")
        with mock.patch.object(tools, "spawn", return_value=mock.Mock(poll=lambda: 1)):
            self.wait_for(tools.start("video", sys.executable, self.repo), "stopped")

    def test_the_final_check_opens_photos_and_videos(self):
        job = self.make_job("video")
        with mock.patch.object(tools.subprocess, "Popen") as run:
            tools.start("check", None, self.repo, job=job)
            self.assertEqual(run.call_args.kwargs["env"][jobfile.VARIABLE], str(job))
            jobfile.write_json(job / "job.json", {"format": jobfile.FORMAT, "version": 1, "state": "ready", "items": []})
            with self.assertRaisesRegex(jobs.JobError, "no files for Final Check"):
                tools.start("check", None, self.repo, job=job)

    def test_frames_of_a_job_open_in_the_launcher(self):
        with mock.patch.object(tools, "open_page") as page:
            tools.start("frames", None, self.repo, job=self.make_job("video"), page="http://127.0.0.1:1/#token")
        page.assert_called_once_with("http://127.0.0.1:1/frame-extractor/index.html?job=a%20job%20%26%20more&launcher=1.token#token")

    def test_frames_without_a_job_open_in_the_launcher_too(self):
        with mock.patch.object(tools, "open_page") as page:
            tools.start("frames", None, self.repo, page="http://127.0.0.1:1/#token")
        page.assert_called_once_with("http://127.0.0.1:1/frame-extractor/index.html?launcher=1.token#token")

    def test_each_tool_gets_the_way_back_to_the_launcher(self):
        with mock.patch.object(tools.subprocess, "Popen") as run:
            for tool in ("sort", "photo", "check", "watermark", "video"):
                tools.start(tool, sys.executable, self.repo, page="http://127.0.0.1:1234/#to-k_en")
                self.assertEqual(run.call_args.kwargs["env"][jobfile.LAUNCHER], "1234.to-k_en", tool)
        self.assertEqual(jobfile.launcher_query(), "?launcher=1234.to-k_en")
        with mock.patch.object(tools, "serves", return_value=True), mock.patch.object(tools, "open_page") as page:
            for tool, address in (("background", "http://localhost:3000/"), ("red-video", "http://127.0.0.1:18749/video.html")):
                tools.start(tool, None, self.repo, page="http://127.0.0.1:1234/#to-k_en")
                page.assert_called_with(address + "?launcher=1234.to-k_en")

    def test_a_running_tool_gets_the_job_first(self):
        got = []

        class Tool(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((self.path, self.headers["Origin"], json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(status)
                self.end_headers()
                self.wfile.write(b'{"job": "abc"}')

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Tool)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        origin, job, status = f"http://127.0.0.1:{server.server_address[1]}", self.make_job(), 200
        with mock.patch.object(tools, "open_page") as page:
            tools.open_running(origin + "/index.html", job)
            page.assert_called_once_with(origin + "/index.html?job=abc")
            self.assertEqual(got, [("/api/job", origin, {"folder": str(job)})])
            status = 404
            with self.assertRaisesRegex(jobs.JobError, "Close its window"):
                tools.open_running(origin + "/", job)

    def test_console_runs_a_program_from_a_folder_with_spaces(self):
        folder = self.repo / "a folder & more"
        folder.mkdir()
        script = folder / "my script.py"
        script.write_text("open('ran.txt', 'w').close()")
        self.assertEqual(tools.console([sys.executable, str(script)], folder).wait(20), 0)
        self.assertTrue((folder / "ran.txt").exists())


if __name__ == "__main__":
    unittest.main()


class StorageTests(unittest.TestCase):
    def test_refuse_network_before_resolving(self):
        with mock.patch.object(launcher_server, "drive_type", return_value=4), \
                mock.patch.object(Path, "resolve") as resolve:
            with self.assertRaises(jobs.JobError):
                launcher_server.local_folder(Path.cwd())
            resolve.assert_not_called()

    def test_check_resolved_drive(self):
        with mock.patch.object(launcher_server, "drive_type", side_effect=[3, 4]):
            with self.assertRaises(jobs.JobError):
                launcher_server.local_folder(Path.cwd())
