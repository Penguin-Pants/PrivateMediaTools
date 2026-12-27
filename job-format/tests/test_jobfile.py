import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jobfile  # noqa: E402


def link(path, target):
    """Make a folder link. Windows permits a junction without administrator rights."""
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(path), str(target)], check=True, capture_output=True)
    else:
        path.symlink_to(target)


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "Party"
        for name in ("originals", "edited", "covered"):
            (self.folder / name).mkdir(parents=True)
        self.a, self.b = (jobfile.new_item("photo", f"originals/{n}.jpg", {"file": f"originals/{n}.jpg"}) for n in "ab")
        for item in (self.a, self.b):
            (self.folder / item["current"]).write_bytes(b"original")
        self.write([self.a, self.b])

    def write(self, items, **extra):
        job = {"format": jobfile.FORMAT, "version": 1, "name": "Party", "state": "ready", "items": items, "later": {"x": 1}, **extra}
        (self.folder / "job.json").write_text(json.dumps(job))

    def output(self, area="covered", data=b"output"):
        path = jobfile.temporary(self.folder, area, ".jpg")
        path.write_bytes(data)
        return path

    def item(self, item):
        return next(i for i in jobfile.read_job(self.folder)["items"] if i["id"] == item["id"])

    def names(self, area):
        return sorted(p.name for p in (self.folder / area).iterdir())


class SaveTests(Case):
    def test_covered_copy(self):
        made = jobfile.save_covered(self.folder, self.a["id"], self.a["current"], self.output(), "a.jpg")
        self.assertEqual((made["covered"], made["status"]), ("covered/a.jpg", "covered"))
        self.assertEqual(self.item(self.a), made)
        self.assertEqual(jobfile.read_job(self.folder)["later"], {"x": 1})
        self.assertEqual(self.names("originals"), ["a.jpg", "b.jpg"])

    def test_second_save_replaces_only_the_file_of_the_same_item(self):
        save = lambda item, data: jobfile.save_covered(self.folder, item["id"], item["current"], self.output(data=data), "A.jpg")  # noqa: E731
        save(self.a, b"1")
        self.assertEqual(save(self.b, b"2")["covered"], "covered/A (2).jpg")
        self.assertEqual(save(self.a, b"3")["covered"], "covered/A (3).jpg")
        self.assertEqual(save(self.b, b"4")["covered"], "covered/A.jpg")
        self.assertEqual([(self.folder / "covered" / n).read_bytes() for n in self.names("covered")], [b"3", b"4"])

    def test_a_file_of_the_user_is_not_replaced(self):
        (self.folder / "covered/a.jpg").write_bytes(b"mine")
        made = jobfile.save_covered(self.folder, self.a["id"], self.a["current"], self.output(), "a.jpg")
        self.assertEqual(made["covered"], "covered/a (2).jpg")
        self.assertEqual((self.folder / "covered/a.jpg").read_bytes(), b"mine")

    def test_clear_deletes_the_old_covered_copy(self):
        jobfile.save_covered(self.folder, self.a["id"], self.a["current"], self.output(), "a.jpg")
        made = jobfile.set_clear(self.folder, self.a["id"], self.a["current"])
        self.assertEqual((made["covered"], made["status"], self.names("covered")), (None, "clear", []))

    def test_cleanup_never_leaves_the_work_folders(self):
        for path in ("originals/b.jpg", "covered/../originals/b.jpg", "../out.jpg"):
            self.write([{**self.a, "covered": path}])
            jobfile.set_clear(self.folder, self.a["id"], self.a["current"])
        self.assertTrue((self.folder / "originals/b.jpg").exists())

    def test_frame_becomes_an_item(self):
        for expected in ("edited/f.jpg", "edited/f (2).jpg"):
            made = jobfile.save_new(self.folder, self.a["id"], self.output("edited"), "f.jpg")
            self.assertEqual((made["made_from"], made["original"], made["current"]), (self.a["id"], None, expected))
            self.assertEqual(self.item(made), made)

    def test_another_tool_changed_the_file(self):
        temp = self.output()
        with self.assertRaisesRegex(jobfile.JobError, "Another tool"):
            jobfile.save_covered(self.folder, self.a["id"], "edited/old.jpg", temp, "a.jpg")
        self.assertTrue(temp.exists())
        self.assertEqual(self.item(self.a)["status"], "new")

    def test_failed_write_leaves_no_output(self):
        temp = self.output()
        with mock.patch.object(jobfile, "write_json", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            jobfile.save_covered(self.folder, self.a["id"], self.a["current"], temp, "a.jpg")
        self.assertEqual((self.names("covered"), self.item(self.a)["covered"]), ([], None))

    def test_failed_write_keeps_the_earlier_output(self):
        save = lambda data: jobfile.save_covered(self.folder, self.a["id"], self.a["current"], self.output(data=data), "a.jpg")  # noqa: E731
        made = save(b"1")
        with mock.patch.object(jobfile, "write_json", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            save(b"2")
        self.assertEqual((self.names("covered"), self.item(self.a)), (["a.jpg"], made))
        self.assertEqual((self.folder / "covered/a.jpg").read_bytes(), b"1")
        (self.folder / "covered/a.jpg").unlink()  # the user deleted it
        self.assertEqual((save(b"3")["covered"], self.names("covered")), ("covered/a (2).jpg", ["a (2).jpg"]))

    def test_files_change_only_under_the_lock(self):
        save = lambda data, name="a.jpg": jobfile.save_covered(self.folder, self.a["id"], self.a["current"], self.output(data=data), name)  # noqa: E731
        save(b"1")
        real, seen = Path.unlink, []

        def unlink(path, *args, **more):
            if path.parent.name == "covered" and path.exists():
                seen.append((self.folder / "job.lock").exists())
            real(path, *args, **more)

        with mock.patch.object(Path, "unlink", unlink):
            save(b"2")
            save(b"3", "b.jpg")
            with mock.patch.object(jobfile, "write_json", side_effect=OSError(28, "full")), self.assertRaises(OSError):
                save(b"4", "c.jpg")
        self.assertEqual((seen, self.names("covered")), ([True, True, True], ["b.jpg"]))
        with mock.patch.object(jobfile, "replace", side_effect=lambda source, target, run=jobfile.replace: (
                seen.append((self.folder / "job.lock").exists()), run(source, target))), \
                mock.patch.object(jobfile, "write_json", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            save(b"5", "b.jpg")
        self.assertEqual(seen, [True] * 3)
        self.assertEqual(self.names("covered"), ["b.jpg"])

    def test_interrupted_publication_keeps_last_committed_revision(self):
        save = lambda data: jobfile.save_covered(self.folder, self.a["id"], self.a["current"], self.output(data=data), "a.jpg")
        first = save(b"first")

        def interrupt(*args):
            self.assertEqual((self.folder / first["covered"]).read_bytes(), b"first")
            self.assertEqual(self.names("covered"), ["a (2).jpg", "a.jpg"])
            raise OSError("interrupted")

        with mock.patch.object(jobfile, "write_json", interrupt), self.assertRaises(OSError):
            save(b"next")
        self.assertEqual(jobfile.open_ready(self.folder)["items"][0], first)

    def test_a_linked_work_folder_is_refused(self):
        temp = self.output("edited")
        (self.folder / "covered").rmdir()
        link(self.folder / "covered", self.folder / "originals")
        self.a["covered"] = "covered/b.jpg"
        self.write([self.a, self.b])
        for run in (lambda: jobfile.temporary(self.folder, "covered", ".jpg"),
                    lambda: jobfile.set_clear(self.folder, self.a["id"], self.a["current"]),
                    lambda: jobfile.save_covered(self.folder, self.a["id"], self.a["current"], temp, "b.jpg"),
                    lambda: jobfile.save_new(self.folder, self.a["id"], temp, "f.jpg")):
            with self.assertRaisesRegex(jobfile.JobError, "link"):
                run()
        self.assertEqual((self.names("originals"), self.item(self.a)["covered"]), (["a.jpg", "b.jpg"], "covered/b.jpg"))
        self.assertEqual((self.folder / "originals/b.jpg").read_bytes(), b"original")

    def test_a_job_behind_a_link_works(self):
        link(self.folder.parent / "Link", self.folder)
        made = jobfile.save_covered(self.folder.parent / "Link", self.a["id"], self.a["current"], self.output(), "a.jpg")
        self.assertEqual((made["covered"], self.names("covered")), ("covered/a.jpg", ["a.jpg"]))

    def test_many_tools_at_the_same_time(self):
        run = [threading.Thread(target=jobfile.save_new, args=(self.folder, self.a["id"], self.output("edited"), "f.jpg")) for _ in range(12)]
        for thread in run:
            thread.start()
        for thread in run:
            thread.join()
        self.assertEqual(len({i["current"] for i in jobfile.read_job(self.folder)["items"]}), 14)
        self.assertEqual(len(self.names("edited")), 12)


class ReadTests(Case):
    def test_paths_stay_in_the_job(self):
        self.assertEqual(jobfile.resolve(self.folder, "originals/a.jpg"), Path(os.path.realpath(self.folder / "originals/a.jpg")))
        for bad in ("../x", "/etc/passwd", "C:/x", "originals\\a.jpg", "", None, ".", "a/../../x"):
            with self.subTest(bad), self.assertRaises(jobfile.JobError):
                jobfile.resolve(self.folder, bad)

    def test_only_ready_jobs_and_selected_items(self):
        self.a["selected"] = False
        self.write([self.a, self.b, "broken"])
        self.assertEqual([i["id"] for i in jobfile.items(jobfile.open_ready(self.folder), "photo")], [self.b["id"]])
        self.write([], state="importing")
        with self.assertRaisesRegex(jobfile.JobError, "did not finish"):
            jobfile.open_ready(self.folder)

    def test_environment(self):
        with mock.patch.dict(os.environ, {jobfile.VARIABLE: ""}):
            self.assertIsNone(jobfile.from_environment())
        with mock.patch.dict(os.environ, {jobfile.VARIABLE: str(self.folder)}):
            self.assertEqual(jobfile.from_environment(), self.folder)


if __name__ == "__main__":
    unittest.main()
