"""Open the videos of a job, save them in the job and keep the originals."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import jobfile

BOX = (0.1, 0.1, 0.4, 0.4)


class JobTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve() / "Garden & party"
        for name in ("originals", "edited", "covered"):
            (self.folder / name).mkdir(parents=True)
        self.items = []
        for name in ("a.mp4", "b.mov"):
            path = self.folder / "originals" / name
            subprocess.run(
                ["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i"]
                + ["testsrc2=s=160x96:r=10:d=1", "-c:v", "libx264", path],
                check=True,
            )
            os.utime(path, (1_600_000_000, 1_600_000_000))
            self.items.append(jobfile.new_item("video", f"originals/{name}"))
        self.items += [
            jobfile.new_item("video", "originals/gone.mov"),
            jobfile.new_item("photo", "originals/c.jpg"),
        ]
        self.write()
        self.original = (self.folder / "originals/a.mp4").read_bytes()
        for context in (
            patch.dict(os.environ, {"LOCALAPPDATA": temp.name}),
            patch.object(app.app.state, "job", self.folder),
            patch("media.detect", return_value=[]),
        ):
            context.start()
            self.addCleanup(context.stop)
        self.addCleanup(self.close)

    def close(self):
        for clip in app.clips:
            clip.report.db.close()
        app.clips.clear()

    def write(self, state="ready"):
        jobfile.write_json(
            self.folder / "job.json",
            {"format": jobfile.FORMAT, "version": 1, "state": state}
            | {"items": self.items},
        )

    def item(self, index=0):
        return json.loads((self.folder / "job.json").read_text())["items"][index]

    def open(self, index=0):
        app.work("open", 32, item=self.items[index]["id"])
        self.assertRegex(app.job["message"], "Scan complete|Restored local edits")
        return app.clips[0]

    def names(self, folder):
        return sorted(p.name for p in (self.folder / folder).iterdir())

    def test_export_goes_to_covered(self):
        for _ in range(2):  # the second export replaces the first one
            clip = self.open()
            clip.manual = {0: [BOX]}
            app.work("export", 32)
            self.assertIn("covered folder of the job", app.job["message"])
            item = self.item()
            self.assertEqual(
                (item["status"], item["covered"], item["current"]),
                ("covered", "covered/a.mp4", "originals/a.mp4"),
            )
        covered = self.folder / "covered/a.mp4"
        self.assertNotEqual(covered.read_bytes(), self.original)
        self.assertEqual(covered.stat().st_mtime, 1_600_000_000)
        self.assertEqual(self.names("covered"), ["a.mp4"])
        self.assertEqual(self.names("originals"), ["a.mp4", "b.mov"])
        self.assertEqual(
            (self.folder / "originals/a.mp4").read_bytes(), self.original
        )
        self.assertEqual(self.item(1)["status"], "new")

    def test_video_without_faces_is_marked_as_checked(self):
        self.open()
        app.work("export", 32)
        self.assertIn("Marked as checked", app.job["message"])
        self.assertEqual((self.item()["status"], self.item()["covered"]), ("clear", None))
        self.assertEqual(self.names("covered"), [])

    def test_returned_times_require_the_same_source(self):
        clip = self.open()
        stamp = "-".join(map(str, clip.signature()))
        item = self.items[0]
        item["check"] = dict(sent=True, file=item["current"], stamp=stamp,
                             sourceFile=item["current"], sourceStamp=stamp,
                             faces=[{"time": 0.31}, {"time": 0.3}, {"time": 0.5, "covered": True}])
        self.write()
        self.assertEqual(app.returned_frames(clip), [3])
        item["check"]["sourceStamp"] = "changed"
        self.write()
        self.assertEqual(app.returned_frames(clip), [])

    def test_a_replaced_video_is_not_marked_as_checked(self):
        clip = self.open()
        clip.path.write_bytes((self.folder / "originals/b.mov").read_bytes())
        app.work("export", 32)
        self.assertIn("The original video changed", app.job["message"])
        self.assertEqual(self.item()["status"], "new")

    def test_a_video_of_a_job_from_the_file_dialog_belongs_to_the_job(self):
        path = str(self.folder / "originals/b.mov")
        with patch.object(app.app.state, "job", None), patch.object(
            app.app.state, "file_picker", lambda: path, create=True
        ):
            app.work("open", 32)
            app.clips[0].manual = {0: [BOX]}
            app.work("export", 32)
        self.assertEqual(self.item(1)["covered"], "covered/b.mov")
        self.assertEqual(self.names("originals"), ["a.mp4", "b.mov"])

    def test_an_old_file_of_the_job_is_refused(self):
        self.items[0]["current"] = "edited/a_corrected.mp4"
        self.write()
        path = str(self.folder / "originals/a.mp4")
        with patch.object(app.app.state, "file_picker", lambda: path, create=True):
            app.work("open", 32)
        self.assertIn("not the current file", app.job["message"])

    def test_change_by_another_tool_during_the_edit(self):
        clip = self.open()
        clip.manual = {0: [BOX]}
        self.items[0]["current"] = "edited/a_corrected.mp4"
        self.write()
        app.work("export", 32)
        self.assertIn("Another tool changed this file", app.job["message"])
        self.assertEqual((self.item()["status"], self.names("covered")), ("new", []))

    def test_list(self):
        found = app.command("job", app.Edit())
        self.assertEqual(found["name"], "Garden & party")
        self.assertEqual(
            [(i["name"], i["status"], i["missing"]) for i in found["items"]],
            [("a.mp4", "new", False), ("b.mov", "new", False), ("gone.mov", "new", True)],
        )
        self.write("importing")
        with self.assertRaises(app.PublicHTTP) as caught:
            app.command("job", app.Edit())
        self.assertIn("did not finish", caught.exception.detail)
        with patch.object(app.app.state, "job", None):
            self.assertEqual(app.command("job", app.Edit())["items"], [])


if __name__ == "__main__":
    unittest.main()
