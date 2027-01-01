"""Scan several videos in the background, keep each scan and open it without a new scan."""

import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import jobfile
import recovery
import tracking

FACE = (0.3, 0.3, 0.2, 0.2)


class QueueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.folder = self.root / "job"
        for name in ("originals", "edited", "covered"):
            (self.folder / name).mkdir(parents=True)
        self.paths = []
        for n, name in enumerate(("a.mp4", "b.mov", "c.mp4")):
            path = self.folder / "originals" / name
            subprocess.run(
                ["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i"]
                + [f"testsrc2=s=160x96:r=10:d=1.{n}", "-c:v", "libx264", path],
                check=True,
            )
            self.paths.append(path)
        self.items = [
            jobfile.new_item("video", f"originals/{p.name}") for p in self.paths
        ]
        self.write()
        self.detect = self.enterContext(patch("media.detect", return_value=[FACE]))
        for context in (
            patch.dict(os.environ, {"LOCALAPPDATA": temp.name}),
            patch.object(app.app.state, "job", self.folder),
            patch.object(app, "queue", []),
        ):
            self.enterContext(context)
        self.addCleanup(self.close)

    def close(self):
        app.command("stop", app.Edit())
        self.wait()
        for clip in app.clips:
            clip.report.db.close()
        app.clips.clear()
        app.foreground.clear()

    def write(self):
        jobfile.write_json(
            self.folder / "job.json",
            {"format": jobfile.FORMAT, "version": 1, "state": "ready"}
            | {"items": self.items},
        )

    def states(self):
        return [q["state"] for q in app.command("status", app.Edit())["queue"]]

    def wait(self, done=lambda: not app.queue_running, seconds=30):
        end = time.monotonic() + seconds
        while not done():
            self.assertLess(time.monotonic(), end, "The queue did not get there")
            time.sleep(0.01)

    def pick(self, *paths):
        with patch.object(
            app.app.state, "file_picker", lambda: [str(p) for p in paths], create=True
        ):
            app.work("open", 32)

    def open(self, item):
        app.work("open", 32, item=item)
        self.assertRegex(app.job["message"], "Loaded the saved|Scan complete|Restored")
        return app.clips[0]

    def slow(self):
        """Hold every scan until the returned event is set."""
        go = threading.Event()

        def detect(*args):
            go.wait(20)
            return [FACE]

        self.detect.side_effect = detect
        self.addCleanup(go.set)
        return go

    def scans(self):
        return sorted((self.root / "Pixelator/Projects").glob("*.scan"))

    def test_job_videos_scan_one_after_another_and_open_without_a_scan(self):
        self.items[2]["status"] = "clear"  # already checked, so not scanned again
        self.write()
        app.command("scan", app.Edit())
        self.wait()
        self.assertEqual(self.states(), ["ready", "ready"])
        self.assertEqual(app.clips, [])
        calls = self.detect.call_count
        self.assertGreater(calls, 0)
        for item in self.items[:2]:
            clip = self.open(item["id"])
            self.assertIn("Loaded the saved scan", app.job["message"])
            self.assertEqual(len(clip.tracks), 1)
            self.assertEqual(clip.job[1], item["id"])
        self.assertEqual(self.detect.call_count, calls)
        app.work("export", 32)
        self.assertIn("covered folder", app.job["message"])

    def test_a_saved_scan_is_equal_to_a_new_scan(self):
        def view(clip):
            found = clip.tracks, clip.possible, clip.disabled, clip.review()
            return clip.pts, found, clip.timeline, clip.info

        self.detect.return_value = [(*FACE, True), (0.7, 0.7, 0.1, 0.1, False)]
        first = self.open(self.items[0]["id"])
        expected = view(first)
        self.assertEqual((first.possible, first.disabled), ({1}, {1}))
        for issue in first.issues:
            issue.pop("evidence")  # internal note, never shown
        again = self.open(self.items[0]["id"])
        self.assertIsNot(first, again)
        self.assertEqual(view(again), expected)
        self.assertEqual((again.status, again.saved), ("Ready", False))
        self.assertTrue(again.preview(3, 32))

    def test_only_possible_faces_start_visible(self):
        self.detect.return_value = [(*FACE, False)]
        clip = self.open(self.items[0]["id"])
        self.assertIn("No clear faces found", app.job["message"])
        self.assertEqual(clip.boxes(0), [])
        app.command("cover", app.Edit(tracks={0}))
        again = self.open(self.items[0]["id"])  # The choice of the user stays.
        self.assertEqual((again.disabled, len(again.boxes(0))), (set(), 1))

    def test_videos_from_the_file_dialog(self):
        # Two videos of the job and one from another folder.
        other = self.root / "other.mp4"
        other.write_bytes(self.paths[2].read_bytes())
        self.pick(*self.paths[:2], other)
        self.assertIn("3 videos", app.job["message"])
        self.wait()
        listed = app.command("status", app.Edit())["queue"]
        self.assertEqual([q["name"] for q in listed], ["a.mp4", "b.mov", "other.mp4"])
        self.assertEqual(
            [q["id"] for q in listed[:2]], [i["id"] for i in self.items[:2]]
        )
        self.assertNotIn(str(self.root), str(listed))
        calls = self.detect.call_count
        clip = self.open(listed[2]["id"])
        self.assertEqual((clip.path, clip.job), (other, None))
        self.assertEqual(self.detect.call_count, calls)
        app.work("export", 32)
        self.assertEqual(self.states(), ["ready", "ready", "saved"])
        self.pick(other)  # one video opens at once
        self.assertEqual(app.clips[0].path, other)

    def test_a_bad_file_does_not_stop_the_queue(self):
        bad = self.root / "0bad.mp4"
        bad.write_bytes(b"no video")
        note = self.root / "note.txt"
        note.write_bytes(b"text")
        self.pick(bad, note, self.root / "gone.mp4", self.paths[0])
        self.wait()
        self.assertEqual(self.states(), ["failed", "ready", "failed", "failed"])

    def test_stop_keeps_finished_scans_and_a_new_start_continues(self):
        app.command("scan", app.Edit())
        self.wait(lambda: self.states()[0] == "ready")
        app.command("stop", app.Edit())
        self.wait()
        self.assertEqual(self.states()[0], "ready")
        self.assertEqual(self.states()[-1], "stopped")
        app.command("scan", app.Edit())
        self.wait()
        self.assertEqual(self.states(), ["ready"] * 3)

    def test_a_new_start_continues_videos_from_the_file_dialog(self):
        go = self.slow()
        with patch.object(app.app.state, "job", None):
            self.pick(*self.paths)
            self.wait(lambda: self.detect.call_count > 0)
            app.command("stop", app.Edit())
            self.assertEqual(self.states()[1:], ["stopped"] * 2)
            go.set()
            self.wait()
            self.assertEqual(self.states(), ["stopped"] * 3)
            app.command("scan", app.Edit())
            self.wait()
        self.assertEqual(self.states(), ["ready"] * 3)

    def test_a_video_opens_while_others_wait(self):
        go = self.slow()
        app.command("scan", app.Edit())
        self.wait(lambda: self.detect.call_count > 0)
        self.assertEqual(self.states(), ["scanning", "waiting", "waiting"])
        with self.assertRaisesRegex(app.PublicHTTP, "scanning now"):
            app.command("open", app.Edit(item=self.items[0]["id"]))
        opened = threading.Thread(target=self.open, args=(self.items[2]["id"],))
        opened.start()
        self.wait(app.foreground.is_set)
        go.set()
        opened.join(30)
        self.assertEqual(app.clips[0].path, self.paths[2])
        self.wait()
        self.assertEqual(self.states(), ["ready"] * 3)

    def test_the_open_video_has_priority(self):
        app.foreground.set()
        app.command("scan", app.Edit())
        time.sleep(0.4)
        self.assertEqual(self.detect.call_count, 0)
        app.foreground.clear()
        self.wait()
        self.assertEqual(self.states(), ["ready"] * 3)

    def test_changed_videos_and_new_detectors_scan_again(self):
        self.open(self.items[0]["id"])
        calls = self.detect.call_count
        with patch("recovery.fingerprint", return_value="other"):
            self.open(self.items[0]["id"])
        self.assertGreater(self.detect.call_count, calls)
        calls = self.detect.call_count
        self.paths[0].write_bytes(self.paths[2].read_bytes())
        self.assertEqual(len(self.open(self.items[0]["id"]).pts), 12)
        self.assertGreater(self.detect.call_count, calls)

    def test_a_damaged_scan_is_not_used(self):
        for data in (b"", b"{}", b"\x1f\x8b damaged"):
            with self.subTest(data):
                self.open(self.items[0]["id"])
                self.scans()[0].write_bytes(data)
                calls = self.detect.call_count
                clip = self.open(self.items[0]["id"])
                self.assertGreater(self.detect.call_count, calls)
                self.assertEqual(clip.save_error, "")

    def test_a_scan_that_cannot_be_saved(self):
        with patch("recovery.atomic", side_effect=OSError("disk full")):
            clip = self.open(self.items[0]["id"])
            self.assertEqual(len(clip.tracks), 1)
            self.assertIn("Could not keep this scan", clip.save_error)
            app.command("scan", app.Edit())
            self.wait()
        self.assertEqual(self.states(), ["failed"] * 3)

    def test_delete_removes_edits_and_scan(self):
        clip = self.open(self.items[0]["id"])
        recovery.save(clip, 0, 32)
        self.assertTrue(app.command("info", app.Edit())["scanned"])
        app.command("forget", app.Edit())
        self.assertEqual(list((self.root / "Pixelator/Projects").iterdir()), [])
        self.assertFalse(app.command("info", app.Edit())["scanned"])

    def test_saved_scan_holds_no_names_or_tags(self):
        import gzip

        self.open(self.items[0]["id"])
        text = gzip.decompress(self.scans()[0].read_bytes()).decode()
        for private in ("a.mp4", str(self.root), "encoder", "codec"):
            self.assertNotIn(private, text)

    def test_detector_fingerprint(self):
        self.assertRegex(tracking.fingerprint(), "^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
