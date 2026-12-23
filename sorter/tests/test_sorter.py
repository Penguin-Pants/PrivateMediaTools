"""python -m unittest discover -s tests -v"""
import hashlib
import http.client
import json
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

import analysis  # noqa: E402
import jobfile  # noqa: E402
import sorter_server  # noqa: E402
from fixtures import make_job, save, scene  # noqa: E402
from sources import FolderFiles, JobFiles, open_files  # noqa: E402

DAY = "2026:06:01 12:00:"


def tree(folder):
    return {p.relative_to(folder).as_posix(): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in sorted(folder.rglob("*")) if p.is_file()}


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.photos = self.root / "photos"
        self.photos.mkdir()
        self.store = self.root / "store"

    def groups(self, source=None):
        found = []
        analysis.analyze(list((source or FolderFiles(self.photos, self.store)).files.values()), found.append)
        return [[f["name"] for f in g] for g in found]


class Groups(Case):
    def test_burst_is_one_group_with_the_sharpest_first(self):
        for name, blur, subsec in (("a.jpg", 3, "1"), ("b.jpg", 0, "4"), ("c.jpg", 1, "7")):
            save(self.photos / name, scene(1, blur), DAY + "00", subsec)
        save(self.photos / "d.jpg", scene(2), DAY + "59")
        self.assertEqual(self.groups(), [["b.jpg", "c.jpg", "a.jpg"], ["d.jpg"]])

    def test_same_scene_some_seconds_later_is_one_group(self):
        save(self.photos / "a.jpg", scene(1, 2), DAY + "00")
        save(self.photos / "b.jpg", scene(1, shift=12), DAY + "06")
        self.assertEqual(self.groups(), [["b.jpg", "a.jpg"]])

    def test_different_scene_some_seconds_later_is_a_new_group(self):
        save(self.photos / "a.jpg", scene(1), DAY + "00")
        save(self.photos / "b.jpg", scene(2), DAY + "03")
        self.assertEqual(self.groups(), [["a.jpg"], ["b.jpg"]])

    def test_a_long_session_of_one_scene_gets_more_groups(self):
        for n in range(10):
            save(self.photos / f"{n}.jpg", scene(1), f"{DAY}{n * 5:02}")
        self.assertEqual([len(g) for g in self.groups()], [7, 3])

    def test_equal_file_dates_do_not_make_a_burst(self):
        for name, seed in (("a.jpg", 1), ("b.jpg", 2), ("c.jpg", 2)):
            save(self.photos / name, scene(seed))
            os.utime(self.photos / name, (1.7e9, 1.7e9))
        self.assertEqual(self.groups(), [["a.jpg"], ["b.jpg", "c.jpg"]])

    def test_soft_background_does_not_count_against_a_photo(self):
        focus = scene(1, 6)
        focus.paste(scene(1).crop((500, 300, 1100, 900)), (500, 300))
        save(self.photos / "focus.jpg", focus, DAY + "00", "1")
        save(self.photos / "soft.jpg", scene(1, 2), DAY + "00", "2")
        self.assertEqual(self.groups(), [["focus.jpg", "soft.jpg"]])

    def test_frames_and_photos_are_not_in_one_group(self):
        save(self.photos / "a.jpg", scene(1), DAY + "00")
        save(self.photos / "b.jpg", scene(1), DAY + "00")
        source = FolderFiles(self.photos, self.store)
        source.files["b.jpg"]["made_from"] = "video"
        self.assertEqual(self.groups(source), [["a.jpg"], ["b.jpg"]])

    def test_damaged_photo_is_alone_and_has_an_error(self):
        save(self.photos / "a.jpg", scene(1), DAY + "00")
        (self.photos / "b.jpg").write_bytes(b"\xff\xd8 damaged")
        source = FolderFiles(self.photos, self.store)
        self.assertEqual(len(self.groups(source)), 2)
        self.assertTrue(source.files["b.jpg"]["error"])
        self.assertIsNone(source.files["a.jpg"]["error"])

    def test_groups_arrive_before_a_long_session_is_ready(self):
        for n in range(20):
            save(self.photos / f"{n:02}.jpg", scene(n, size=(200, 150)), f"{DAY}{n * 2:02}")
        first, look, late = threading.Event(), analysis.look, []

        def slow(path):
            if path.name == "19.jpg" and not first.wait(5):
                late.append(path)
            return look(path)
        with mock.patch.object(analysis, "look", slow):
            analysis.analyze(list(FolderFiles(self.photos, self.store).files.values()), lambda group: first.set())
        self.assertEqual(late, [], "the first group waited for the last photo")

    def test_formats_and_rotation(self):
        save(self.photos / "a.heic", scene(1), DAY + "00", format="HEIF")
        scene(1).convert("RGBA").save(self.photos / "b.png")
        exif = analysis.Image.Exif()
        exif[0x0112] = 6
        scene(1).save(self.photos / "c.jpg", exif=exif)
        source = FolderFiles(self.photos, self.store)
        self.groups(source)
        for name, wide in (("a.heic", True), ("b.png", True), ("c.jpg", False)):
            with analysis.Image.open(analysis.io.BytesIO(source.files[name]["look"]["thumb"])) as im:
                self.assertEqual(im.width > im.height, wide, name)


class Dates(Case):
    def test_photo_date_from_exif_and_from_xmp(self):
        photo = self.photos / "date.jpg"
        exif = analysis.Image.Exif()
        exif.get_ifd(0x8769).update({0x9003: "2026:06:01 12:00:00", 0x9011: "+02:00", 0x9291: "25"})
        xmp = b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><a exif:DateTimeOriginal="2026-06-02T12:00:00+02:00"/></x:xmpmeta>'
        picture = analysis.Image.new("RGB", (20, 20))
        picture.save(photo, exif=exif, xmp=xmp)
        self.assertEqual(analysis.photo_date(photo), 1780308000.25)
        picture.save(photo, xmp=xmp)
        self.assertEqual(analysis.photo_date(photo), 1780308000 + 86400)
        picture.save(photo)
        self.assertIsNone(analysis.photo_date(photo))

    def test_video_dates(self):
        def box(kind, data):
            return struct.pack(">I4s", 8 + len(data), kind) + data
        seconds = 1_780_000_000
        mvhd = box(b"mvhd", struct.pack(">III", 0, seconds + analysis.MP4_EPOCH, 0))
        phone = box(b"meta", b"com.apple.quicktime.creationdate....2026-06-01T12:00:00+0200")
        large = struct.pack(">I4sQ", 1, b"mdat", 16 + 50) + bytes(50)
        path = self.photos / "a.mov"
        for data, wanted in ((box(b"ftyp", b"qt  ") + large + box(b"moov", mvhd), seconds),
                             (box(b"moov", mvhd + phone), 1780308000),
                             (box(b"moov", b""), None), (b"", None), (b"\0\0\0\1", None), (b"\0\0\0\1mdat", None)):
            path.write_bytes(data)
            self.assertEqual(analysis.video_date(path), wanted)


class Choices(Case):
    def job(self):
        for n in range(3):
            save(self.photos / f"{n}.jpg", scene(n, size=(80, 60)))
        folder = make_job(self.root / "Jobs", "Party", [self.photos])
        return folder, [i["id"] for i in jobfile.read_job(folder)["items"]]

    def test_choices_in_a_job(self):
        folder, (a, b, c) = self.job()
        originals = tree(folder / "originals")
        jobfile.update_job(folder, lambda job: job["items"][1].update(later="field", status="clear"))
        JobFiles(folder).choose({a: "keep", b: "reject"})
        job = jobfile.read_job(folder)
        self.assertEqual([i["id"] for i in jobfile.items(job)], [a, c], "the other tools skip a rejected file only")
        self.assertEqual((job["items"][1]["later"], job["items"][1]["status"]), ("field", "clear"))
        self.assertEqual([f["choice"] for f in JobFiles(folder).files.values()], ["keep", "reject", None])
        JobFiles(folder).choose({b: None})
        self.assertEqual([f["choice"] for f in open_files(folder / "originals", self.store).files.values()], ["keep", None, None])
        self.assertEqual(tree(folder / "originals"), originals)

    def test_a_file_that_left_the_job_saves_nothing(self):
        folder, (a, b, c) = self.job()
        source = JobFiles(folder)
        jobfile.update_job(folder, lambda job: job["items"].pop())
        with self.assertRaises(jobfile.JobError):
            source.choose({a: "reject", c: "reject"})
        self.assertEqual(len(jobfile.items(jobfile.read_job(folder))), 2)

    def test_a_path_outside_the_job_is_an_error(self):
        folder, (a, b, c) = self.job()
        jobfile.update_job(folder, lambda job: job["items"][0].update(current="../../secret.jpg"))
        file = JobFiles(folder).files[a]
        self.assertIsNone(file["path"])
        self.assertTrue(file["error"])
        self.assertEqual(len(self.groups(JobFiles(folder))), 3)

    def test_choices_in_a_folder(self):
        for n in range(3):
            save(self.photos / f"{n}.jpg", scene(n, size=(80, 60)))
        before = tree(self.photos)
        FolderFiles(self.photos, self.store).choose({"0.jpg": "keep", "1.jpg": "reject"})
        FolderFiles(self.photos, self.store).choose({"2.jpg": "keep"})
        self.assertEqual(tree(self.photos), before, "nothing is written next to the photos")
        save(self.photos / "2.jpg", scene(9, size=(90, 60)))
        self.assertEqual([f["choice"] for f in FolderFiles(self.photos, self.store).files.values()], ["keep", "reject", None])

    def test_two_open_tools_keep_all_choices_of_a_folder(self):
        names = [f"{n}.jpg" for n in range(12)]
        for name in names:
            save(self.photos / name, scene(1, size=(80, 60)))
        tools = [FolderFiles(self.photos, self.store) for _ in names]
        threads = [threading.Thread(target=tool.choose, args=({name: "keep"},)) for tool, name in zip(tools, names)]
        for step in ("start", "join"):
            for thread in threads:
                getattr(thread, step)()
        self.assertEqual([f["choice"] for f in FolderFiles(self.photos, self.store).files.values()], ["keep"] * 12)

    def test_a_different_file_with_the_same_size_and_date_is_not_a_copy(self):
        source, other = self.photos / "a.jpg", self.photos / "kept" / "a.jpg"
        other.parent.mkdir()
        for path, data in ((source, b"\xff\xd8 one"), (other, b"\xff\xd8 two")):
            path.write_bytes(data)
            os.utime(path, (1.6e9, 1.6e9))
        files, task = FolderFiles(self.photos, self.store), {}
        files.files["a.jpg"]["choice"] = "keep"
        files.copy_kept(task)
        self.assertEqual((task["copied"], (self.photos / "kept/a (2).jpg").read_bytes()), (1, source.read_bytes()))
        self.assertEqual(other.read_bytes(), b"\xff\xd8 two")

    def test_copy_of_the_kept_files(self):
        for n in range(3):
            save(self.photos / f"{n}.jpg", scene(n, size=(80, 60)))
            os.utime(self.photos / f"{n}.jpg", (1.6e9 + n, 1.6e9 + n))
        before = tree(self.photos)
        source = FolderFiles(self.photos, self.store)
        for name, choice in (("0.jpg", "keep"), ("1.jpg", "reject")):
            source.files[name]["choice"] = choice
        kept = self.photos / "kept"
        kept.mkdir()
        (kept / "0.jpg").write_bytes(b"a file of the user")
        for copied in (1, 0):  # the second time the copy is there
            task = {}
            source.copy_kept(task)
            self.assertEqual((task["count"], task["copied"], task["failed"]), (1, copied, []))
        self.assertEqual(sorted(tree(kept)), ["0 (2).jpg", "0.jpg"])
        self.assertEqual((kept / "0.jpg").read_bytes(), b"a file of the user")
        self.assertEqual(tree(kept)["0 (2).jpg"], before["0.jpg"])
        self.assertEqual({k: v for k, v in tree(self.photos).items() if "/" not in k}, before)

    @unittest.skipIf(os.name == "nt", "a link needs special rights on Windows")
    def test_kept_folder_that_is_a_link(self):
        (self.root / "other").mkdir()
        (self.photos / "kept").symlink_to(self.root / "other")
        with self.assertRaises(jobfile.JobError):
            FolderFiles(self.photos, self.store).copy_kept({})


class Server(Case):
    def setUp(self):
        super().setUp()
        save(self.photos / "a.jpg", scene(1, size=(400, 300)), DAY + "00")
        save(self.photos / "b.heic", scene(2, size=(400, 300)), DAY + "30", format="HEIF")
        (self.photos / "c.mp4").write_bytes(b"\0\0\0\x08ftyp" + bytes(range(100)))
        self.srv = sorter_server.make_server(lambda: str(self.photos), store=self.store)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def ask(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=20)
        self.addCleanup(connection.close)
        connection.request(method, path, None if body is None else json.dumps(body), headers)
        res = connection.getresponse()
        return res, res.read()

    def post(self, action, body=None):
        res, data = self.ask("POST", "/api/" + action, body or {}, **{"X-Sorter-Token": self.srv.token})
        return res.status, json.loads(data)

    def test_whole_flow(self):
        self.assertEqual(self.post("start"), (200, {}))
        _, opened = self.post("pick")
        session = opened["session"]
        self.assertEqual((opened["job"], opened["count"]), (False, 3))
        deadline = time.monotonic() + 20
        while not (status := self.post("status", {"session": session, "first": 0})[1])["ready"]:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        self.assertEqual([[f["name"] for f in g] for g in status["groups"]][:2], [["a.jpg"], ["b.heic"]])
        self.assertEqual(self.post("choose", {"session": session, "choices": {"a.jpg": "keep"}}), (200, {}))
        for bad in ({"../a.jpg": "keep"}, {"a.jpg": "delete"}, {}, ["a.jpg"], {"a.jpg": ["keep"]}):
            self.assertEqual(self.post("choose", {"session": session, "choices": bad})[0], 409, bad)
        self.assertEqual(self.post("status", {"session": session, "first": 0})[1]["groups"][0][0]["choice"], "keep")

        def get(path, name, **headers):
            return self.ask("GET", f"/api/{path}?t={self.srv.token}&session={session}&id={name}", **headers)
        self.assertEqual(get("file", "a.jpg")[1], (self.photos / "a.jpg").read_bytes())
        self.assertTrue(get("file", "b.heic")[1].startswith(b"\xff\xd8"))
        self.assertTrue(get("thumb", "a.jpg")[1].startswith(b"\xff\xd8"))
        self.assertEqual(get("thumb", "c.mp4")[0].status, 404)
        video = (self.photos / "c.mp4").read_bytes()
        for value, part in (("bytes=10-19", video[10:20]), ("bytes=100-", video[100:]), ("bytes=-5", video[-5:])):
            res, data = get("file", "c.mp4", Range=value)
            self.assertEqual((res.status, data), (206, part))
        self.assertEqual(get("file", "c.mp4", Range="bytes=999-")[0].status, 416)
        self.post("pick")
        self.assertEqual(get("file", "a.jpg")[0].status, 409, "an old tab gets no file")
        self.assertEqual(self.post("choose", {"session": session, "choices": {"a.jpg": "reject"}})[0], 409)

    def test_requests_from_another_page_are_refused(self):
        self.assertEqual(self.ask("POST", "/api/pick", {})[0].status, 401)
        self.assertEqual(self.ask("GET", "/api/file?id=a.jpg&t=wrong")[0].status, 401)
        self.assertEqual(self.ask("GET", "/", Host="evil.example")[0].status, 403)
        self.assertEqual(self.ask("GET", "/design/../jobs.py")[0].status, 404)


if __name__ == "__main__":
    unittest.main()
