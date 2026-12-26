"""Run: python -m unittest discover -s tests -v"""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import final_check_server  # noqa: E402
import finder  # noqa: E402
import make_fixtures  # noqa: E402
import numpy  # noqa: E402
import reader  # noqa: E402
import store  # noqa: E402
from jobfile import JobError  # noqa: E402


def visible(faces):
    return [f for f in faces if not f["covered"]]


class FinderTests(unittest.TestCase):
    def look(self, image):
        return reader.look(numpy.asarray(image))

    def test_faces_of_many_sizes(self):
        for height in (120, 500, 2400):
            faces = self.look(make_fixtures.scene([(300, 200, height)], (4032, 3024)))
            self.assertEqual([f["covered"] for f in faces], [False], height)
            x, y, w, h = faces[0]["box"]
            self.assertTrue(300 < (x + w / 2) * 4032 < 300 + height * 1.23 and 200 < (y + h / 2) * 3024 < 200 + height, faces)

    def test_a_wall_has_no_face(self):
        self.assertEqual(self.look(make_fixtures.scene([])), [])

    def test_a_mosaic_is_covered_and_a_blurred_face_is_not(self):
        box = (0.1, 0.1, 0.5, 0.8)
        face = make_fixtures.portrait(520)
        blurred = face.resize((40, 32)).resize(face.size)
        mosaic = make_fixtures.mosaic(face.copy(), (0, 0, *face.size), 12)
        self.assertEqual([finder.is_covered(numpy.asarray(i), box) for i in (face, blurred, mosaic)], [False, False, True])

    def test_half_a_cover_is_not_a_cover(self):
        face = make_fixtures.portrait(520)
        half = make_fixtures.mosaic(face.copy(), (0, 0, face.width, face.height // 2), 12)
        self.assertFalse(finder.is_covered(numpy.asarray(half), (0.25, 0.1, 0.5, 0.8)))


class GroupTests(unittest.TestCase):
    def test_a_face_that_leaves_and_returns_shows_twice(self):
        face = {"box": [0.1, 0.1, 0.2, 0.2], "covered": False}
        large = {"box": [0.1, 0.1, 0.25, 0.25], "covered": False}
        groups = reader.Groups(0.5)
        for seconds, faces in ((0, [face]), (0.2, []), (0.4, [large]), (1.0, []), (1.2, [face])):
            groups.add(seconds, faces)
        self.assertEqual([(g["from"], g["to"], g["time"]) for g in groups.result()], [(0, 0.4, 0.4), (1.2, 1.2, 1.2)])


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.source.cleanup)
        make_fixtures.make_job(Path(cls.source.name) / "job")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "job"
        shutil.copytree(Path(self.source.name) / "job", self.folder)
        self.serve(self.folder)

    def serve(self, folder):
        self.srv = srv = final_check_server.make_server(lambda: str(self.folder / "covered"), str(folder))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.checker.close)

    def request(self, method, path, body=None, **headers):
        port = self.srv.server_address[1]
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        connection.request(method, path, body, {"Host": f"127.0.0.1:{port}", "X-Final-Check-Token": self.srv.token, **headers})
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response, data

    def call(self, action, status=200, **body):
        response, data = self.request("POST", "/api/" + action, json.dumps(body))
        self.assertEqual(response.status, status, data)
        return json.loads(data)

    def items(self):
        return {i["id"]: i for i in self.call("state")["items"]}

    def saved(self):
        return {i["id"]: i for i in json.loads((self.folder / "job.json").read_text(encoding="utf-8"))["items"]}

    def wait(self, ready=lambda items: not any(i["state"] == "waiting" for i in items.values())):
        end = time.monotonic() + 60
        while not ready(items := self.items()):
            self.assertLess(time.monotonic(), end, items)
            time.sleep(0.1)
        return items

    def wait_for(self, item_id):
        return self.wait(lambda items: items[item_id]["state"] != "waiting")

    def decide(self, action, item_id, status=200, **more):
        return self.call(action, status, id=item_id, stamp=self.items()[item_id]["stamp"], **more)

    def test_every_finished_file_is_checked(self):
        before = {p: p.read_bytes() for p in self.folder.rglob("*") if p.is_file() and p.name not in ("job.json", ".job.guard")}
        items = self.wait()
        self.assertEqual({k: i["state"] for k, i in items.items()},
                         {"one": "checked", "two": "checked", "three": "new", "four": "checked", "five": "failed"})
        self.assertEqual({k: len(visible(items[k]["check"]["faces"])) for k in ("one", "two", "four")}, {"one": 1, "two": 0, "four": 1})
        x, y, _, _ = visible(items["one"]["check"]["faces"])[0]["box"]
        self.assertTrue(x * 1600 > 900 and y * 1200 > 380)
        face = items["four"]["check"]["faces"][0]
        self.assertTrue(0.9 <= face["from"] <= 1.2 and 1.7 <= face["to"] <= 2.0, face)
        self.assertEqual(before, {p: p.read_bytes() for p in self.folder.rglob("*") if p.is_file() and p.name not in ("job.json", ".job.guard")})
        self.assertTrue(all(i["later"] == 7 for i in self.saved().values()))

        # The results stay in the job, so the next start does not examine the files again.
        self.serve(self.folder)
        self.assertEqual({i["state"] for k, i in self.items().items() if k in ("one", "two", "four")}, {"checked"})

    def test_approve_and_undo(self):
        self.call("state")
        self.decide("approve", "four", 409)  # not checked yet
        self.wait_for("one")
        self.call("approve", 409, id="one", stamp="old")
        self.decide("approve", "three", 409)
        self.assertEqual(self.saved()["one"]["status"], "covered")
        self.assertEqual({i["id"]: i for i in self.decide("approve", "one")["items"]}["one"]["state"], "approved")
        self.assertEqual((self.saved()["one"]["status"], self.saved()["one"]["covered"]), ("approved", "covered/IMG_1.jpg"))
        self.call("undo")
        self.assertEqual(self.saved()["one"]["status"], "covered")
        self.call("undo", 409)

    def test_a_photo_goes_back_with_its_boxes_unchanged(self):
        self.wait_for("one")
        before = self.saved()["one"]
        self.decide("send-back", "one")
        item = self.saved()["one"]
        self.assertEqual((item["status"], item["covered"], item["boxes"]), ("new", "covered/IMG_1.jpg", before["boxes"]))
        self.assertTrue(item["check"]["sent"])
        self.assertEqual(self.items()["one"]["state"], "sent")
        self.assertEqual(len(visible(self.items()["one"]["check"]["faces"])), 1)
        self.call("undo")
        self.assertEqual({k: self.saved()["one"][k] for k in store.FIELDS}, {k: before[k] for k in store.FIELDS})

    def test_a_new_picture_after_a_send_back_is_not_sent_back(self):
        self.wait_for("one")
        self.decide("send-back", "one")

        def correct(job):
            job["items"][0].update(current="originals/IMG_3.jpg", covered=None)
        store.jobfile.update_job(self.folder, correct)
        self.assertEqual((self.items()["one"]["state"], self.items()["one"]["check"]), ("new", None))
        self.assertEqual(self.picture(id="one")[0].status, 200)

    def test_a_wrong_find_is_not_sent(self):
        self.wait_for("one")
        faces = self.items()["one"]["check"]["faces"]
        self.decide("send-back", "one", wrong=[n for n, f in enumerate(faces) if not f["covered"]])
        self.assertEqual(visible(self.saved()["one"]["check"]["faces"]), [])

    def test_a_video_goes_back_with_its_times(self):
        self.wait()
        self.decide("send-back", "four")
        item = self.saved()["four"]
        self.assertEqual((item["status"], item["boxes"], len(item["check"]["faces"])), ("new", None, 1))
        # The tool covers it again: the new file is examined, also if the old result had the same stamp.
        def cover(job):
            next(i for i in job["items"] if i["id"] == "four")["status"] = "covered"
        store.jobfile.update_job(self.folder, cover)
        self.assertNotIn("sent", self.wait(lambda items: items["four"]["state"] == "checked")["four"]["check"])

    def test_a_replaced_file_is_checked_again(self):
        self.wait_for("one")
        old, path = self.items()["one"]["stamp"], self.folder / "covered/IMG_1.jpg"
        info = path.stat()
        make_fixtures.scene([]).save(self.folder / "new.jpg", quality=92)
        os.utime(self.folder / "new.jpg", ns=(info.st_atime_ns, info.st_mtime_ns))  # a copy gets the date of the photo
        os.replace(self.folder / "new.jpg", path)
        self.call("approve", 409, id="one", stamp=old)
        items = self.wait(lambda items: items["one"]["state"] == "checked")
        self.assertEqual(items["one"]["check"]["faces"], [])

    def test_undo_keeps_the_work_of_another_tool(self):
        self.wait_for("one")
        self.decide("send-back", "one")

        def cover(job):
            job["items"][0].update(status="covered", boxes=[])
        store.jobfile.update_job(self.folder, cover)
        self.assertIn("Another tool", self.call("undo", 409)["error"])
        self.assertEqual(self.saved()["one"]["boxes"], [])

    def test_undo_does_not_restore_the_state_of_an_old_picture(self):
        self.wait_for("one")
        self.decide("send-back", "one")

        def correct(job):
            job["items"][0].update(current="originals/IMG_3.jpg", covered=None)
        store.jobfile.update_job(self.folder, correct)
        self.call("undo", 409)
        self.assertEqual(self.saved()["one"]["status"], "new")

    def test_an_approval_ends_when_the_file_changes(self):
        self.wait_for("one")
        self.decide("approve", "one")
        path = self.folder / "covered/IMG_1.jpg"
        make_fixtures.scene([]).save(self.folder / "new.jpg", quality=92)
        os.replace(self.folder / "new.jpg", path)
        self.assertNotEqual(self.items()["one"]["state"], "approved")
        self.wait(lambda items: items["one"]["state"] == "checked")
        self.assertEqual(self.saved()["one"]["status"], "covered")

    def test_every_picture_of_an_approved_video(self):
        self.wait_for("four")
        self.decide("approve", "four")
        self.call("every", id="four")
        self.wait(lambda items: items["four"]["check"]["every"])
        self.assertEqual(self.saved()["four"]["status"], "covered")

    def test_failed_rescan_blocks_approval_and_can_retry(self):
        self.wait()
        self.decide("approve", "four")
        with mock.patch.object(reader, "check", side_effect=ValueError("decoder stopped")):
            self.call("every", id="four")
            self.wait(lambda items: items["four"]["state"] == "failed")
            self.decide("approve", "four", 409)
            self.assertEqual(self.saved()["four"]["status"], "covered")
        self.call("every", id="four")
        self.wait(lambda items: items["four"]["check"]["every"])

    def test_failed_legacy_full_scan_can_return_to_sampling(self):
        self.wait()
        self.decide("approve", "four")

        def legacy(job):
            check = next(i["check"] for i in job["items"] if i["id"] == "four")
            check["every"] = True
            check.pop("decoded")

        with mock.patch.object(reader, "check", side_effect=ValueError("decoder stopped")):
            store.jobfile.update_job(self.folder, legacy)
            failed = self.wait(lambda items: items["four"]["state"] == "failed")
            self.assertTrue(failed["four"]["check"]["requested"])
            self.decide("approve", "four", 409)
        self.call("sample", id="four")
        sample = self.wait(lambda items: items["four"]["state"] == "checked")["four"]["check"]
        self.assertFalse(sample["every"])
        self.assertIn("decoded", sample)

    def test_untimed_picture_is_counted(self):
        with mock.patch.object(reader, "open_video") as opened, mock.patch.object(reader, "upright", return_value=1):
            video = opened.return_value.__enter__.return_value
            video.streams.video = [mock.Mock(start_time=0, time_base=1, duration=2)]
            video.decode.return_value = [mock.Mock(time=0), mock.Mock(time=None)]
            counts = {"decoded": 0, "untimed": 0}
            self.assertEqual(len(list(reader.frames("test", True, counts=counts))), 1)
            self.assertEqual(counts, {"decoded": 2, "untimed": 1})

    def test_check_every_picture(self):
        self.wait()
        self.assertEqual(self.items()["four"]["check"]["pictures"], 16)
        self.assertAlmostEqual(self.items()["four"]["check"]["length"], 89 / 30, places=2)  # the last picture
        self.call("every", id="four")
        items = self.wait(lambda items: items["four"]["check"]["every"])
        self.assertEqual((items["four"]["check"]["pictures"], len(items["four"]["check"]["faces"])), (90, 1))

    def test_a_folder_without_a_job(self):
        shutil.copytree(self.folder / "covered", self.folder.parent / "plain")
        self.serve(self.folder.parent / "plain")
        items = self.wait()
        self.assertEqual([(i["name"], i["state"]) for i in items.values()], [("IMG_1.jpg", "checked"), ("IMG_4.mov", "checked")])
        self.decide("approve", "0", 409)
        self.assertEqual(sorted(p.name for p in (self.folder.parent / "plain").iterdir()), ["IMG_1.jpg", "IMG_4.mov"])
        self.assertTrue(self.call("open")["job"])  # the covered folder of a job opens the job

    def test_a_missing_file(self):
        (self.folder / "covered/IMG_1.jpg").unlink()
        self.assertEqual(self.wait_for("one")["one"]["state"], "failed")

    def picture(self, **values):
        query = "&".join(f"{k}={v}" for k, v in {"token": self.srv.token, **values}.items())
        return self.request("GET", "/picture?" + query)

    def test_pictures_and_video(self):
        self.call("state")
        response, data = self.picture(id="one", box="0.6,0.3,0.1,0.2", side=192)
        self.assertEqual((response.status, response.getheader("Content-Type"), data[:2]), (200, "image/jpeg", b"\xff\xd8"))
        for wrong in ({"id": "none"}, {"id": "one", "box": "9,9,9,9"}, {"id": "five"}, {"id": "../job.json"}):
            self.assertEqual(self.picture(**wrong)[0].status, 404, wrong)
        path, movie = f"/video?id=four&token={self.srv.token}", (self.folder / "covered/IMG_4.mov").read_bytes()
        self.assertEqual(self.request("GET", path)[1], movie)
        response, data = self.request("GET", path, Range="bytes=10-19")
        self.assertEqual((response.status, response.getheader("Content-Range"), data), (206, f"bytes 10-19/{len(movie)}", movie[10:20]))
        self.assertEqual(self.request("GET", path, Range=f"bytes={len(movie)}-")[0].status, 416)

    def test_only_this_page_can_use_the_server(self):
        self.assertEqual(self.request("POST", "/api/state", "{}", **{"X-Final-Check-Token": "no"})[0].status, 401)
        self.assertEqual(self.request("GET", "/picture?id=one&token=no")[0].status, 401)
        self.assertEqual(self.request("GET", "/", Host="example.com")[0].status, 403)
        self.assertEqual(self.request("GET", "/job.json")[0].status, 404)
        response, page = self.request("GET", "/")
        self.assertIn("default-src 'none'", response.getheader("Content-Security-Policy"))
        # The link back to the launcher stays on this computer.
        self.assertNotIn(b"http", page.replace(b"http-equiv", b"").replace(b"http://127.0.0.1:${", b""))

    def test_a_job_that_is_not_ready(self):
        text = (self.folder / "job.json").read_text(encoding="utf-8").replace('"ready"', '"importing"')
        (self.folder / "job.json").write_text(text, encoding="utf-8")
        self.assertIn("did not finish", self.call("state", 409)["error"])
        self.assertFalse(self.call("state")["open"])


class ReaderTests(unittest.TestCase):
    def test_a_picture_at_a_time(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a.mp4"
            make_fixtures.video(path, [make_fixtures.Image.new("RGB", (64, 64), (n * 4, 0, 0)) for n in range(60)])
            for n in (0, 31, 59):
                self.assertAlmostEqual(reader.frame_at(path, n / 30)[..., 0].mean(), n * 4, delta=3)

    def test_close_waits_for_the_change_of_the_job(self):
        saved = []

        class Slow(store.Checker):
            def examine(self, *args):
                time.sleep(0.5)
                saved.append(1)

        checker = Slow()
        checker.due = lambda files: ("item", "path", "stamp")
        checker.files = object()
        checker.wake.set()
        time.sleep(0.1)
        checker.close()
        self.assertEqual((saved, checker.worker.is_alive()), ([1], False))

    def test_nothing_to_undo(self):
        checker = store.Checker()
        self.addCleanup(checker.close)
        with self.assertRaises(JobError):
            checker.undo()


if __name__ == "__main__":
    unittest.main()
