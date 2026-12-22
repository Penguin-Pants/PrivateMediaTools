"""Public copy at the actual worker and HTTP boundaries."""

import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app
import media

RAW = "Traceback private-provider /private/123"


class Messages(unittest.TestCase):
    def setUp(self):
        self.clip = media.Clip(Path("test.mov"), status="Ready", pts=[0])
        for name, value in (("job", {"busy": False}), ("clips", [self.clip])):
            self.enterContext(patch.object(app, name, value))

    def test_worker_redaction(self):
        with patch.object(app, "export", side_effect=RuntimeError(RAW)):
            app.work("export", 32)
        status = app.command("status", app.Edit())
        self.assertNotIn(RAW, str(status))
        self.assertIn("export", status["message"].lower())

    def test_preview_redaction(self):
        with (
            patch.object(self.clip, "preview", side_effect=ValueError(RAW)),
            self.assertRaises(app.HTTPException) as exc,
        ):
            app.command("preview", app.Edit())
        self.assertNotIn(RAW, str(exc.exception.detail))

    def test_theme_files(self):
        page = Path(app.__file__).with_name(app.PAGE).read_text(encoding="utf-8")
        self.assertIn('href="design/theme.css"', page)
        css = app.design("theme.css")
        self.assertEqual(css.media_type, "text/css")
        fonts = re.findall(r'url\("([^"]+)"\)', Path(css.path).read_text("utf-8"))
        self.assertTrue(fonts)
        for font in fonts:
            self.assertEqual(app.design(font).media_type, "font/woff2")
        for name in ("", "fonts", "../app.py", "fonts/Inter-LICENSE.txt"):
            with self.subTest(name), self.assertRaises(app.HTTPException):
                app.design(name)

    def test_storage(self):
        with patch(
            "media.shutil.disk_usage",
            return_value=SimpleNamespace(free=286565 * 1024**2),
        ):
            stage = media.free_space(Path("."), 996 * 1024**2, "Encoding")
        self.assertNotIn("needed", stage)

    def test_worker_failures(self):
        import errno

        import quicktime

        for exc, part in (
            (PermissionError(RAW), "Access"),
            (FileExistsError(RAW), "rename"),
            (FileNotFoundError(RAW), "missing"),
            (OSError(errno.ENOSPC, RAW), "space"),
            (quicktime.MovieError(RAW), "details"),
            (media.SpaceNeeded(1012 * 2**20, 100 * 2**20), "1,012 MiB"),
            (InterruptedError(RAW), "Export cancelled"),
        ):
            with self.subTest(part=part), patch.object(app, "export", side_effect=exc):
                app.work("export", 32)
                status = app.command("status", app.Edit())
                self.assertIn(part, status["message"])
                self.assertNotIn(RAW, str(status))
        for exc, part in [
            (RuntimeError(RAW), "Tracking stopped"),
            (InterruptedError(RAW), "Tracking cancelled"),
        ]:
            with patch.object(self.clip, "track_forward", side_effect=exc):
                app.work("follow", 32)
                self.assertIn(part, app.job["message"])
        with patch.object(app, "clips", []):
            app.work("export", 32)
            self.assertIn("Open a video", app.job["message"])

    def test_picker(self):
        for exc, part in [
            (app.PickerTimeout(), "timed out"),
            (RuntimeError(RAW), "file picker"),
            (InterruptedError(RAW), "No video"),
        ]:
            with patch.object(
                app.app.state, "file_picker", create=True, side_effect=exc
            ):
                app.work("open", 32)
                self.assertIn(part, app.job["message"])

    def test_stage_labels(self):
        def simulate(clip, block, check, progress):
            for stage, expected in app.STAGES.items():
                media.stage(progress, check, stage)
                self.assertEqual(app.command("status", app.Edit())["message"], expected)
                self.assertNotIn("MiB", expected)

        with patch.object(app, "export", side_effect=simulate):
            app.work("export", 32)
            self.assertIn("unchanged", app.job["message"])

    def test_command_errors(self):
        for action, args, part in [
            ("add", {"box": (0.7, 0.5, 0.5, 0.1)}, "inside"),
            ("undo", {}, "edit"),
            ("preview", {"frame": 8}, "timeline"),
            ("toggle", {"track": 23}, "edit"),
            ("follow", {}, "Draw a box"),
            ("report", {"index": 3}, "no longer open"),
            ("info", {"revision": "stale"}, "changed"),
        ]:
            with self.assertRaises(app.PublicHTTP) as error:
                app.command(action, app.Edit(**args))
            self.assertIn(part, error.exception.detail)
        self.clip.status = "Scan failed"
        with self.assertRaisesRegex(app.PublicHTTP, "preview is unavailable"):
            app.command("info", app.Edit())
        app.job["busy"] = True
        with self.assertRaisesRegex(app.PublicHTTP, "Wait"):
            app.command("info", app.Edit())

    def test_scan_and_corrections(self):
        from unittest.mock import MagicMock

        def noop(*args):
            pass

        self.clip.path = Path(__file__)
        video = {"codec_type": "video", "disposition": {"attached_pic": False}}
        with (
            patch("media.probe", return_value={"streams": [video, video]}),
            self.assertRaises(media.Notice) as caught,
        ):
            self.clip.scan(None, noop, noop)
        self.assertIn("one main picture", caught.exception.message)
        for frames, part in [
            ([], "No frames"),
            ([SimpleNamespace(pts=None)], "out of order"),
        ]:
            with (
                patch("media.probe", return_value={"streams": [video]}),
                patch("media.open_video") as mock,
                self.assertRaises(media.Notice) as caught,
            ):
                mock.return_value.__enter__.return_value.decode.return_value = frames
                self.clip.scan(None, noop, noop)
            self.assertIn(part, caught.exception.message)
        self.clip.pts = [0, 1]
        self.clip.manual = {0: [(0.1, 0.2, 0.3, 0.4)]}
        for frames, part in [([], "tracked"), ([SimpleNamespace(pts=1)], "read")]:
            with (
                patch("media.open_video") as mock,
                self.assertRaises(media.Notice) as caught,
            ):
                mock.return_value.__enter__.return_value.decode.return_value = frames
                self.clip.track_forward(0, noop, noop)
            self.assertIn(part, caught.exception.message)
        with self.assertRaisesRegex(media.Notice, "later end"):
            self.clip.track_forward(0, noop, noop, 0)
        with (
            patch("media.open_video", MagicMock()),
            self.assertRaisesRegex(media.Notice, "Frame unavailable"),
        ):
            self.clip.preview(0, 32)
        self.clip.stamp = ()
        for call in (
            lambda: self.clip.track_forward(0, noop, noop),
            lambda: self.clip.preview(0, 32),
        ):
            with self.assertRaises(media.Notice) as caught:
                call()
            self.assertIn("changed", caught.exception.message)

    def test_format_failures(self):
        for extra, part in [
            ({"field_order": "tt"}, "interlaced"),
            ({"codec_name": RAW, "pix_fmt": RAW}, "format"),
        ]:
            self.clip.info = {"streams": [{"codec_type": "video", **extra}]}
            with self.assertRaises(media.Notice) as caught:
                media.encode(self.clip, None, 32, None, None)
            self.assertIn(part, caught.exception.message)
            self.assertNotIn(RAW, caught.exception.message)
        with self.assertRaises(media.Notice) as caught:
            media.rotation({"side_data_list": [{"rotation": 45}]})
        self.assertIn("orientation", caught.exception.message)

    def test_video_checks(self):
        def verify(part):
            with self.assertRaises(media.Notice) as caught:
                media.verify(self.clip, None, lambda: None, True)
            self.assertIn(part, app.public_error(caught.exception, "export"))
            self.assertNotIn(RAW, caught.exception.message)

        v = {"codec_type": "video", "codec_name": "hevc"}
        info = {"streams": [v], "chapters": []}
        self.clip.info = info
        for key in [
            "codec_name",
            "width",
            "height",
            "pix_fmt",
            "time_base",
            "avg_frame_rate",
            "sample_aspect_ratio",
            "color_range",
            "color_space",
            "color_transfer",
            "color_primaries",
        ]:
            with (
                self.subTest(key=key),
                patch(
                    "media.probe", return_value={**info, "streams": [{**v, key: RAW}]}
                ),
            ):
                verify("picture settings")
        for changed, part in [
            ({"chapters": [RAW]}, "chapters"),
            ({"streams": [v, {"codec_type": "audio"}]}, "tracks"),
            ({"streams": [{**v, "side_data_list": [{"rotation": 90}]}]}, "rotated"),
        ]:
            with patch("media.probe", return_value={**info, **changed}):
                verify(part)
        with (
            patch("media.probe", return_value=info),
            patch("media.hdr", side_effect=[1, 2]),
        ):
            verify("brightness")
        v["codec_name"] = "h264"
        with patch("media.probe", return_value=info):
            with patch("media.payloads", side_effect=[{1: (1, RAW, 0)}, {}]):
                verify("other data")
            with patch("media.payloads", return_value={}):
                info["streams"].append({"codec_type": "audio"})
                with patch("media.priming", side_effect=[1, 2]):
                    verify("sound")
                info["streams"][-1] = {"codec_type": "data", "codec_tag_string": "mebx"}
                with patch("media.quicktime.descriptions", side_effect=[1, 2]):
                    verify("timed information")
                info["streams"].pop()
                for source, target, part in [
                    ([], [], "lost frames"),
                    ([], [1], "timing"),
                    ([], [0], "could not be read"),
                    ([0], [0, 1], "added a frame"),
                ]:
                    with patch("media.open_video") as mock:
                        mock.return_value.__enter__.return_value.decode.side_effect = [
                            iter(SimpleNamespace(pts=p) for p in times)
                            for times in (source, target)
                        ]
                        verify(part)
                for spans, part in [
                    ([1, None], "length could not"),
                    ([1, 2], "last frame"),
                ]:
                    with (
                        patch("media.open_video") as mock,
                        patch("media.video_duration", side_effect=spans),
                    ):
                        mock.return_value.__enter__.return_value.decode.side_effect = (
                            lambda **kw: iter([SimpleNamespace(pts=0)])
                        )
                        verify(part)

    def test_bad_metadata(self):
        for bad, part in [(b"?", "could not be read"), (b"[{", "could not be checked")]:

            def write(*args, output, bad=bad):
                output.write(bad)

            with (
                patch("media.exiftool", side_effect=write),
                self.assertRaises(media.Notice) as caught,
            ):
                media.metadata(None, lambda: None)
            self.assertIn(part, caught.exception.message)

    def test_setup_errors(self):
        with (
            patch("app.shutil.which", return_value=None),
            self.assertRaises(SystemExit) as caught,
        ):
            app.main()
        self.assertIn("setup instructions", str(caught.exception))
        self.assertNotIn("ffmpeg", str(caught.exception))

    def test_launch_failure(self):
        from unittest.mock import MagicMock

        server = MagicMock(started=True)

        def run(**kwargs):
            self.assertTrue(server.should_exit)

        server.run.side_effect = run
        with (
            patch.object(app, "last", 0),
            patch("app.time.monotonic", return_value=600),
            patch("app.shutil.which", return_value=True),
            patch("app.uvicorn.Server", return_value=server),
            patch("app.threading.Thread") as thread,
            patch("builtins.print") as output,
            patch.object(app, "origin", app.origin),
        ):
            thread.side_effect = lambda **kw: SimpleNamespace(start=kw["target"])

            def fail(url):
                raise OSError(RAW)

            app.main(fail)
            self.assertIn(app.BROWSER, str(output.call_args_list))
            self.assertNotIn(RAW, str(output.call_args_list))
            self.assertNotIn(app.token, str(output.call_args_list))

    def test_publication_checks(self):
        import tempfile
        from contextlib import ExitStack

        def noop(*args):
            pass

        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            p = Path(tmp) / "source.mov"
            p.write_bytes(b"example")
            clip = media.Clip(p, info={"streams": [], "format": {}})
            clip.stamp = clip.signature()
            with (
                patch.object(Path, "is_symlink", return_value=True),
                self.assertRaisesRegex(media.Notice, "Unsafe"),
            ):
                media.export(clip, 24, noop, noop)
            stack.enter_context(patch("media.verify", return_value=0))
            stack.enter_context(patch("media.probe", return_value=clip.info))
            stack.enter_context(patch("media.Report.compare"))

            def change(target, stat):
                media.os.utime(target, (1_600_000_000, 1_600_000_000))

            with (
                patch("media.dates", side_effect=change),
                self.assertRaisesRegex(media.Notice, "dates"),
            ):
                media.export(clip, 24, noop, noop)

            def progress(_):
                clip.changed()

            with self.assertRaisesRegex(media.Notice, "during export"):
                media.export(clip, 24, noop, progress)

    def test_startup_error(self):
        import runpy

        with (
            patch("socket.socket", side_effect=OSError(RAW)),
            patch("shutil.which", return_value=True),
            self.assertRaises(SystemExit) as caught,
        ):
            runpy.run_module("app", run_name="__main__")
        self.assertEqual(str(caught.exception), app.STARTUP)

    def test_encoding_change(self):
        import tempfile

        from test_pixelator import ffmpeg, noop

        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "test.mov"
            ffmpeg(
                "-f",
                "lavfi",
                "-i",
                "testsrc2=s=64x64:d=0.25",
                "-c:v",
                "libx264",
                source,
            )
            clip = media.Clip(source)
            with patch("media.detect", return_value=[]):
                clip.scan(None, noop, noop)
            clip.pts[0] += 1
            with self.assertRaises(media.Notice) as caught:
                media.encode(clip, source.with_name("test.mp4"), 24, noop, noop)
            self.assertIn("picture format or timing", caught.exception.message)

    def test_movie_headers(self):
        import struct
        import tempfile

        import quicktime

        def box(kind, data):
            return struct.pack(">I4s", 8 + len(data), kind) + data

        nested = b""
        for _ in range(10):
            nested = box(b"trak", nested)
        for data, detail in [
            (b"\0\0\0\1moov", "Truncated"),
            (nested, "nesting"),
            (b"bad", "table"),
            (b"\xff\xff\xff\xffmdat", "Damaged"),
            (box(b"stsd", b""), "Short"),
            (box(b"mdat", b""), "Expected"),
        ]:
            with (
                self.subTest(detail=detail),
                self.assertRaisesRegex(quicktime.MovieError, detail) as caught,
            ):
                quicktime.tracks(data)
            self.assertIn("video details", app.public_error(caught.exception, "export"))

        def movie(entry, count=1):
            desc = box(b"stsd", struct.pack(">II", 0, count) + entry)
            info = box(b"minf", box(b"stbl", desc))
            return box(
                b"moov", box(b"trak", box(b"mdia", box(b"hdlr", b"meta") + info))
            )

        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "src.mov"
            dst = Path(folder) / "dst.mov"
            src.write_bytes(movie(box(b"mebx", b"\0" * 8)))
            for data, detail in [
                (box(b"moov", b""), "Ambiguous"),
                (movie(box(b"abcd", b"")), "Unexpected metadata"),
                (movie(b"", 0), "empty sample"),
            ]:
                dst.write_bytes(data)
                with self.assertRaisesRegex(quicktime.MovieError, detail) as caught:
                    quicktime.repair(src, dst)
                self.assertIn(
                    "video details", app.public_error(caught.exception, "export")
                )
