import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import copy_media
import dates  # noqa: E402
import jobfile  # noqa: E402
import jobs  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"photo" * 50
PNG = b"\x89PNG\r\n\x1a\n" + b"picture" * 50
HEIC = b"\0\0\0\x18ftypheic" + b"photo" * 50
MOV = b"\0\0\0\x14ftypqt  " + b"video" * 5000


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.source, self.root = self.dir / "source", self.dir / "jobs"
        self.source.mkdir()

    def put(self, name, data=JPEG):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def make(self, name="Party", **options):
        files, problems = jobs.scan([self.source], self.root)
        return jobs.create_job(self.root, name, files, problems, **options)


class ScanTests(Case):
    def test_lists_supported_and_unsupported_files(self):
        for name, data in [("a.JPG", JPEG), ("sub/b.png", PNG), ("c.HEIC", HEIC), ("d.MOV", MOV),
                           ("note.txt", b"x"), ("empty.jpg", b""), ("wrong.heic", JPEG), ("Thumbs.db", b"x")]:
            self.put(name, data)
        files, problems = jobs.scan([self.source], self.root)
        self.assertEqual({(f["path"].name, f["kind"]) for f in files},
                         {("a.JPG", "photo"), ("b.png", "photo"), ("c.HEIC", "photo"), ("d.MOV", "video")})
        self.assertEqual({Path(p["source"]).name: p["reason"] for p in problems}, {
            "note.txt": "This file type is not supported.", "empty.jpg": "The file is empty.",
            "wrong.heic": "The content does not match the file type .heic."})

    def test_overlapping_sources_count_once_and_jobs_are_never_a_source(self):
        photo = self.put("a.jpg")
        self.root = self.source / "jobs"
        self.make("Old")
        files, _ = jobs.scan([self.source, photo], self.root)
        self.assertEqual([f["path"] for f in files], [photo])
        files, problems = jobs.scan([self.root], self.root)
        self.assertEqual((files, problems[0]["reason"]), ([], "This is the jobs folder. Choose a different folder."))

    def test_missing_source_is_reported(self):
        files, problems = jobs.scan([self.source / "gone.jpg"], self.root)
        self.assertEqual((files, problems[0]["kind"]), ([], "failed"))


class CreateTests(Case):
    def test_copies_are_verified_and_described(self):
        photo, video = self.put("a.jpg"), self.put("b.mov", MOV)
        note = self.put("note.txt", b"x")
        os.utime(photo, ns=(1_600_000_000_000_000_000, 1_500_000_000_000_000_000))
        folder, made = self.make()
        job = jobs.read_job(folder)
        self.assertEqual(job, made)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["covered", "edited", "job.json", "originals", "share"])
        self.assertEqual((job["format"], job["version"], job["state"]), ("private-media-tools-job", 1, "ready"))
        for item, source, kind in zip(job["items"], (photo, video), ("photo", "video")):
            copy = folder / item["original"]["file"]
            self.assertEqual(copy.read_bytes(), source.read_bytes())
            self.assertEqual(copy.stat().st_mtime_ns, source.stat().st_mtime_ns)
            self.assertEqual(item["original"]["sha256"], hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertEqual((item["current"], item["kind"], item["status"], item["selected"], item["covered"]),
                             (item["original"]["file"], kind, "new", True, None))
        self.assertEqual([p["source"] for p in job["problems"]], [str(note)])

    @unittest.skipUnless(os.name == "nt", "Windows keeps a creation date")
    def test_windows_creation_date_is_kept(self):
        photo = self.put("a.jpg")
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        handle = wintypes.HANDLE(kernel32.CreateFileW(str(photo), 0x100, 7, None, 3, 0, None))
        stamp = 1_500_000_000 * 10_000_000 + dates.EPOCH_AS_FILETIME
        value = wintypes.FILETIME(stamp & 0xFFFFFFFF, stamp >> 32)
        self.assertTrue(kernel32.SetFileTime(handle, ctypes.byref(value), None, None))
        kernel32.CloseHandle(handle)
        folder, _ = self.make()
        self.assertEqual(os.path.getctime(folder / "originals/a.jpg"), 1_500_000_000)

    def test_equal_names_get_a_number_without_case(self):
        self.put("one/IMG_1.jpg", JPEG)
        self.put("two/img_1.JPG", JPEG + b"other")
        folder, job = self.make()
        names = [i["current"] for i in job["items"]]
        self.assertEqual(names, ["originals/IMG_1.jpg", "originals/img_1 (2).JPG"])
        self.assertNotEqual(*[(folder / n).read_bytes() for n in names])

    def test_damaged_copy_is_removed_and_reported(self):
        self.put("a.jpg")
        self.put("b.jpg", JPEG + b"b")
        real_open, broken = open, []

        def damage(path, mode="r", *args, **options):
            # Change the first copy after it is written and before it is read again.
            if mode == "rb" and ".partial-" in str(path) and not broken:
                broken.append(path)
                with real_open(path, "r+b") as file:
                    file.write(b"\0")
            return real_open(path, mode, *args, **options)

        with mock.patch.object(copy_media, "open", damage, create=True):
            folder, job = self.make()
        self.assertEqual([i["current"] for i in job["items"]], ["originals/b.jpg"])
        self.assertEqual([(p["kind"], p["reason"]) for p in job["problems"]],
                         [("failed", "The copy is not equal to the source. Check the drive.")])
        self.assertEqual([p.name for p in (folder / "originals").iterdir()], ["b.jpg"])

    def test_missing_file_does_not_stop_the_others(self):
        gone = self.put("a.jpg")
        self.put("b.jpg")
        files, problems = jobs.scan([self.source], self.root)
        gone.unlink()
        progress = {}
        _, job = jobs.create_job(self.root, "Party", files, problems, progress)
        self.assertEqual((len(job["items"]), job["problems"][0]["kind"]), (1, "failed"))
        self.assertEqual(progress["done"], progress["total"])

    def test_full_drive_reports_all_other_files(self):
        self.put("a.jpg")
        self.put("b.jpg")
        with mock.patch.object(jobs, "copy_verified", side_effect=OSError(28, "full")) as copy:
            _, job = self.make()
        self.assertEqual(copy.call_count, 1)
        self.assertEqual([p["reason"] for p in job["problems"]], ["The drive is full."] * 2)

    def test_no_space_makes_no_folder(self):
        self.put("a.jpg")
        with mock.patch.object(jobs.shutil, "disk_usage", return_value=mock.Mock(free=1000)):
            with self.assertRaisesRegex(jobs.JobError, "free space"):
                self.make()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_cancel_after_final_verified_copy(self):
        source = self.put("a.jpg")
        event = threading.Event()
        copy = jobs.copy_verified

        def late_cancel(*args):
            result = copy(*args)
            event.set()
            return result

        with mock.patch.object(jobs, "copy_verified", late_cancel), self.assertRaises(jobs.Cancelled):
            self.make(cancelled=event.is_set)
        self.assertFalse((self.root / "Party").exists())
        self.assertEqual(source.read_bytes(), JPEG)

    def test_cancel_removes_only_the_new_job(self):
        self.put("a.jpg")
        self.make("First")
        with self.assertRaises(jobs.Cancelled):
            self.make("Second", cancelled=lambda: True)
        self.assertEqual([p.name for p in self.root.iterdir()], ["First"])
        self.assertTrue((self.source / "a.jpg").exists())

    def test_cancel_reports_copies_that_stay(self):
        self.put("a.jpg")
        with mock.patch.object(jobs.shutil, "rmtree"):  # a program holds a copy open
            with self.assertRaisesRegex(jobs.JobError, "not deleted.*Second"):
                self.make("Second", cancelled=lambda: True)

    def test_existing_job_is_never_replaced(self):
        self.put("a.jpg")
        folder, _ = self.make()
        before = (folder / "job.json").read_bytes()
        with self.assertRaisesRegex(jobs.JobError, "in use"):
            self.make()
        self.assertEqual((folder / "job.json").read_bytes(), before)

    def test_names(self):
        self.assertEqual(jobs.job_name("  Été 2026 "), "Été 2026")
        for bad in ("", " ", "a/b", "a\\b", "..", ".hidden", "end.", "con", "LPT1.txt", "x" * 81, "a:b", "a\nb"):
            with self.subTest(bad), self.assertRaises(jobs.JobError):
                jobs.job_name(bad)


class JobFileTests(Case):
    def setUp(self):
        super().setUp()
        self.put("a.jpg")
        self.folder, _ = self.make()

    def test_parallel_changes_are_all_kept(self):
        def work(number):
            for step in range(5):
                jobs.update_job(self.folder, lambda job: job.update({f"tool_{number}_{step}": 1}))

        threads = [threading.Thread(target=work, args=(n,)) for n in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        job = jobs.read_job(self.folder)  # also proves that unknown fields stay
        self.assertEqual(sum(key.startswith("tool_") for key in job), 30)
        self.assertEqual({p.name for p in self.folder.iterdir() if p.name != ".job.guard"}, {"covered", "edited", "job.json", "originals", "share"})

    def test_old_lock_is_removed_and_new_lock_is_respected(self):
        lock = self.folder / "job.lock"
        lock.write_text("stopped tool")
        os.utime(lock, (time.time() - 60,) * 2)
        jobs.update_job(self.folder, lambda job: job.update(name="Changed"))
        self.assertEqual(jobs.read_job(self.folder)["name"], "Changed")
        lock.write_text("active tool")
        with mock.patch.object(jobfile, "LOCK_WAIT", 0.2), self.assertRaisesRegex(jobs.JobError, "Another tool"):
            jobs.update_job(self.folder, lambda job: None)
        self.assertEqual(lock.read_text(), "active tool")

    def test_lost_lock_stops_the_write(self):
        lock = self.folder / "job.lock"

        def change(job):
            job["name"] = "Late"
            lock.write_text("other tool")

        with self.assertRaises(jobs.JobError):
            jobs.update_job(self.folder, change)
        self.assertEqual(jobs.read_job(self.folder)["name"], "Party")
        self.assertEqual(lock.read_text(), "other tool")

    def test_list_shows_damaged_and_newer_jobs(self):
        for name, text in [("Damaged", "{"), ("List", "[]"), ("Newer", json.dumps({"format": jobs.FORMAT, "version": 2, "items": []}))]:
            (self.root / name).mkdir()
            (self.root / name / "job.json").write_text(text)
        (self.root / "Not a job").mkdir()
        found = {j["folder"]: j for j in jobs.list_jobs(self.root)}
        self.assertEqual(set(found), {"Party", "Damaged", "List", "Newer"})
        self.assertEqual([found["Party"][k] for k in ("photos", "checked", "approved")], [1, 0, 0])
        self.assertEqual(found["Party"]["rejected"], 0)
        jobs.update_job(self.folder, lambda job: job["items"][0].update(selected=False))
        party = next(j for j in jobs.list_jobs(self.root) if j["folder"] == "Party")
        self.assertEqual((party["photos"], party["rejected"]), (0, 1))
        self.assertIn("damaged", found["Damaged"]["error"])
        self.assertIn("damaged", found["List"]["error"])
        self.assertIn("newer", found["Newer"]["error"])
        self.assertEqual(jobs.list_jobs(self.root / "none"), [])


if __name__ == "__main__":
    unittest.main()
