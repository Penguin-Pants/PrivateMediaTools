import http.client
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import fixtures as fx
from PIL import Image

import batch
import jobfile
import watermark
import watermark_server

TAKEN = 1714972089 * 10 ** 9  # 2024-05-06 07:08:09 +02:00, as in the fixtures


def stamp():
    return watermark.Stamp(watermark.read_logo(fx.logo_png()), watermark.DEFAULTS)


def finish(run):
    run.start().thread.join(60)
    return run.status()


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def folder(self, *names):
        folder = self.root / "photos"
        folder.mkdir()
        for name in names or ("b2.jpg", "b10.jpg", "a.png"):
            (folder / name).write_bytes(fx.png((90, 60)) if name.endswith("png") else fx.jpeg(fx.scene(90, 60), exif=fx.exif()))
        return folder


class FolderTests(Case):
    def test_all_types_keep_name_format_and_date(self):
        folder = self.root / "photos"
        fx.make_folder(folder)
        (folder / "sub").mkdir()
        (folder / "sub" / "inner.jpg").write_bytes(b"x")
        (folder / "wrong.jpg").write_bytes(fx.png((90, 60)))  # the content is a PNG
        os.utime(folder / "screenshot.png", ns=(10 ** 18, 10 ** 18))
        before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir() if p.is_file()}
        photos = batch.open_photos(folder)
        self.assertEqual(list(photos.paths), ["IMG_2.jpg", "IMG_10.JPG", "phone.HEIC", "screenshot.png", "wrong.jpg"])
        self.assertEqual((photos.skipped, photos.existing()), (["notes.txt"], 0))
        result = finish(batch.Run(photos, stamp()))
        self.assertEqual((result["state"], result["saved"], result["failed"]), ("done", 5, []))
        self.assertEqual({p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.iterdir() if p.is_file()}, before)
        out = folder / "watermarked"
        self.assertEqual({p.name for p in out.iterdir()}, set(photos.paths))
        for name in photos.paths:
            with Image.open(folder / name) as old, Image.open(out / name) as new:
                self.assertEqual((old.format, old.size), (new.format, new.size))
            self.assertNotEqual((out / name).read_bytes(), before[name][0])
        for name in ("IMG_2.jpg", "IMG_10.JPG", "phone.HEIC"):
            self.assertEqual((out / name).stat().st_mtime_ns, TAKEN)
        self.assertEqual((out / "screenshot.png").stat().st_mtime_ns, 10 ** 18)
        self.assertEqual(photos.existing(), 5)

    def test_a_second_run_starts_from_the_photo(self):
        folder = self.folder("a.jpg")
        copies = []
        for _ in range(2):
            finish(batch.Run(batch.open_photos(folder), stamp()))
            copies.append((folder / "watermarked" / "a.jpg").read_bytes())
        self.assertEqual(*copies)

    def test_one_bad_photo_does_not_stop_the_others(self):
        folder = self.folder()
        (folder / "bad.jpg").write_bytes(b"\xff\xd8broken")
        (folder / "gone.jpg").write_bytes(b"")
        photos = batch.open_photos(folder)
        (folder / "gone.jpg").unlink()
        result = finish(batch.Run(photos, stamp()))
        self.assertEqual((result["state"], result["saved"]), ("done", 3))
        self.assertEqual({f["name"] for f in result["failed"]}, {"bad.jpg", "gone.jpg"})
        self.assertIn("No copy was written", next(f["reason"] for f in result["failed"] if f["name"] == "bad.jpg"))
        self.assertEqual(len(list((folder / "watermarked").iterdir())), 3)

    def test_the_folder_with_copies_is_refused(self):
        folder = self.root / "Watermarked"
        folder.mkdir()
        with self.assertRaisesRegex(jobfile.JobError, "before the watermark"):
            batch.open_photos(folder)

    @unittest.skipIf(os.name == "nt", "links need more rights on Windows")
    def test_a_linked_output_folder_is_refused(self):
        folder = self.folder("a.jpg")
        before = (folder / "a.jpg").read_bytes()
        (folder / "watermarked").symlink_to(folder, target_is_directory=True)
        result = finish(batch.Run(batch.open_photos(folder), stamp()))
        self.assertEqual((result["state"], result["saved"]), ("failed", 0))
        self.assertIn("link", result["error"])
        self.assertEqual((folder / "a.jpg").read_bytes(), before)

    def test_stop_and_full_drive_end_the_run(self):
        folder = self.folder(*(f"{n}.jpg" for n in range(12)))
        run = batch.Run(batch.open_photos(folder), stamp())
        with mock.patch.object(watermark, "mark", side_effect=lambda *a: run.stop.set() or b"data"):
            result = finish(run)
        self.assertEqual(result["state"], "stopped")
        self.assertLessEqual(result["saved"], batch.WORKERS)
        with mock.patch.object(watermark, "mark", side_effect=OSError(28, "full")):
            result = finish(batch.Run(batch.open_photos(folder), stamp()))
        self.assertTrue(result["full"])
        self.assertLessEqual(len(result["failed"]), batch.WORKERS)
        self.assertFalse([p for p in (folder / "watermarked").iterdir() if p.name.startswith(".")])


class JobTests(Case):
    def make(self):
        job = self.root / "Garden party"
        for sub in ("originals", "edited", "covered", "share"):
            (job / sub).mkdir(parents=True)
        items = []
        for name, color in (("a.jpg", "blue"), ("b.jpg", "green"), ("no.jpg", "gray")):
            (job / "originals" / name).write_bytes(fx.jpeg(Image.new("RGB", (200, 100), color), exif=fx.exif()))
            items.append({**jobfile.new_item("photo", f"originals/{name}"), "id": name[0], "own field": 1})
        (job / "covered" / "a.jpg").write_bytes(fx.jpeg(Image.new("RGB", (200, 100), "black"), exif=fx.exif()))
        items[0].update(covered="covered/a.jpg", status="covered", boxes=[])
        for item in items[:2]:
            source = item["covered"] or item["current"]
            st = (job / source).stat()
            item.update(status="approved", check={"file": source, "faces": [],
                        "stamp": f"{st.st_size}-{st.st_mtime_ns}-{st.st_ino}"})
        items[2]["selected"] = False
        items.append(jobfile.new_item("video", "originals/v.mp4"))
        jobfile.write_json(job / "job.json", {"format": jobfile.FORMAT, "version": 1, "state": "ready", "name": "Garden party", "items": items})
        return job

    def test_the_copy_is_made_from_the_covered_picture(self):
        job = self.make()
        before = jobfile.read_job(job)["items"]
        originals = {p.name: p.read_bytes() for p in (job / "originals").iterdir()}
        photos = batch.open_photos(job / "originals")  # a subfolder opens the job too
        self.assertTrue(photos.job)
        self.assertIsNone(photos.note)
        self.assertEqual(finish(batch.Run(photos, stamp()))["saved"], 2)
        after = jobfile.read_job(job)["items"]
        self.assertEqual([i.pop("watermarked", None) for i in after], ["watermarked/a.jpg", "watermarked/b.jpg", None, None])
        self.assertEqual(before, after)
        with Image.open(job / "watermarked/a.jpg") as im:
            self.assertLess(max(im.getpixel((5, 5))), 5)  # black, so from covered/
        self.assertEqual({p.name: p.read_bytes() for p in (job / "originals").iterdir()}, originals)
        self.assertEqual((job / "watermarked/a.jpg").stat().st_mtime_ns, TAKEN)
        # A second run replaces the same files.
        photos = batch.open_photos(job)
        self.assertEqual(photos.existing(), 2)
        finish(batch.Run(photos, stamp()))
        self.assertEqual(sorted(p.name for p in (job / "watermarked").iterdir()), ["a (2).jpg", "b (2).jpg"])
        self.assertFalse((job / "job.lock").exists())

    def test_never_publish_stale_or_sent_back_approvals(self):
        job = self.make()
        opened = batch.open_photos(job)
        jobfile.update_job(job, lambda data: data["items"][0].update(status="new"))
        with open(job / "originals/b.jpg", "ab") as file:
            file.write(b"changed")
        self.assertEqual(finish(batch.Run(opened, stamp()))["saved"], 0)
        self.assertEqual(len(batch.open_photos(job).skipped), 2)

    def test_other_files_and_changed_items_are_safe(self):
        job = self.make()
        (job / "watermarked").mkdir()
        (job / "watermarked/a.jpg").write_bytes(b"of the user")
        photos = batch.open_photos(job)

        def change(data):
            data["items"][1]["current"] = "edited/b.jpg"
        jobfile.update_job(job, change)
        result = finish(batch.Run(photos, stamp()))
        self.assertEqual(result["failed"], [{"name": "b.jpg", "reason": jobfile.CHANGED}])
        self.assertEqual((job / "watermarked/a.jpg").read_bytes(), b"of the user")
        self.assertEqual(jobfile.read_job(job)["items"][0]["watermarked"], "watermarked/a (2).jpg")
        self.assertEqual(len(list((job / "watermarked").iterdir())), 2)

    def test_a_failed_job_change_keeps_the_earlier_copy(self):
        job = self.make()
        finish(batch.Run(batch.open_photos(job), stamp()))
        before = {p.name: p.read_bytes() for p in (job / "watermarked").iterdir()}
        other = watermark.Stamp(watermark.read_logo(fx.logo_png()), {**watermark.DEFAULTS, "size": 90})
        with mock.patch.object(jobfile, "write_json", side_effect=OSError(5, "no")):
            self.assertEqual(len(finish(batch.Run(batch.open_photos(job), other))["failed"]), 2)
        self.assertEqual({p.name: p.read_bytes() for p in (job / "watermarked").iterdir()}, before)

    def test_a_path_outside_the_job_is_refused(self):
        job = self.make()

        def change(data):
            data["items"][1]["current"] = "../secret.jpg"
        jobfile.update_job(job, change)
        with self.assertRaisesRegex(jobfile.JobError, "outside"):
            batch.open_photos(job)


class ServerTests(Case):
    def serve(self, **options):
        srv = watermark_server.make_server(self.root / "data", lambda: str(self.root / "photos"), **options)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv

    def call(self, srv, path, body=None, method="POST", **headers):
        port = srv.server_address[1]
        link = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        self.addCleanup(link.close)
        data = body if isinstance(body, bytes) else json.dumps(body or {}).encode()
        link.request(method, path, data if method == "POST" else None, {"Host": f"127.0.0.1:{port}", "X-Watermark-Token": srv.token, **headers})
        answer = link.getresponse()
        data = answer.read()
        return answer.status, json.loads(data) if answer.getheader("Content-Type") == "application/json" else data

    def test_requests_need_the_host_and_token(self):
        srv = self.serve()
        self.assertEqual(self.call(srv, "/api/start", Host="evil.example")[0], 403)
        self.assertEqual(self.call(srv, "/", method="GET", Host="evil.example")[0], 403)
        for path, method in (("/api/start", "POST"), ("/api/logo", "GET"), ("/api/logo", "POST"), ("/api/photo?id=a", "GET")):
            self.assertEqual(self.call(srv, path, method=method, **{"X-Watermark-Token": "no"})[0], 401)
        self.assertEqual(self.call(srv, "/", method="GET")[0], 200)
        for path in ("/watermark.py", "/design/../watermark.py", "/api/other"):
            self.assertEqual(self.call(srv, path, method="GET")[0], 404)

    def test_a_full_run_and_the_next_start(self):
        self.folder()
        srv, settings = self.serve(), {**watermark.DEFAULTS, "size": 40}
        _, opened = self.call(srv, "/api/pick")
        session = opened["session"]
        self.assertEqual([p["name"] for p in opened["photos"]], ["a.png", "b2.jpg", "b10.jpg"])
        self.assertEqual(self.call(srv, "/api/run", {"session": session, "settings": settings})[1], {"error": "Choose a logo first."})
        self.assertEqual(self.call(srv, "/api/logo?name=x.png", b"no")[0], 409)
        self.assertEqual(self.call(srv, "/api/logo?name=My%20logo.svg", fx.logo_png())[0], 200)
        self.assertEqual(self.call(srv, f"/api/photo?session={session}&id=b2.jpg", method="GET")[0], 200)
        for query, status in ((f"session={session}&id=../x", 404), ("session=old&id=b2.jpg", 409)):
            self.assertEqual(self.call(srv, "/api/photo?" + query, method="GET")[0], status)
        for bad in ({"session": "old", "settings": settings}, {"session": session}, {"session": session, "settings": {**settings, "size": 900}}):
            self.assertEqual(self.call(srv, "/api/run", bad)[0], 409)
        self.assertEqual(self.call(srv, "/api/run", {"session": session, "settings": settings, "logo": srv.app.logo_id})[0], 200)
        for _ in range(200):
            _, state = self.call(srv, "/api/progress", {"session": session})
            if state["state"] != "running":
                break
            time.sleep(0.05)
        self.assertEqual((state["state"], state["saved"]), ("done", 3))
        _, again = self.call(self.serve(), "/api/start")
        self.assertEqual((again["logo"], again["settings"]), ("My logo.svg", settings))

    def test_no_change_during_a_run(self):
        self.folder()
        srv, hold = self.serve(), threading.Event()
        self.addCleanup(hold.set)
        srv.app.set_logo("a.png", fx.logo_png())
        session = srv.app.open(self.root / "photos")["session"]
        with mock.patch.object(watermark, "mark", side_effect=lambda *a: hold.wait(20) and b"data"):
            body = {"session": session, "settings": watermark.DEFAULTS, "logo": srv.app.logo_id}
            self.assertEqual(self.call(srv, "/api/run", body)[0], 200)
            for path, data in (("/api/run", body), ("/api/pick", {}), ("/api/logo?name=a", fx.logo_png())):
                status, answer = self.call(srv, path, data)
                self.assertEqual(status, 409)
                self.assertIn("Wait", answer["error"])
            hold.set()
            srv.app.run.thread.join(20)

    def test_a_run_cannot_start_for_a_folder_that_another_tab_replaces(self):
        self.folder()
        app = self.serve().app
        app.set_logo("a.png", fx.logo_png())
        session = app.open(self.root / "photos")["session"]
        scanning, go, errors, real = threading.Event(), threading.Event(), [], batch.open_photos

        def slow(path):
            scanning.set()
            go.wait(20)
            return real(path)

        def run():
            try:
                app.act("run", {"session": session, "settings": watermark.DEFAULTS, "logo": app.logo_id})
            except jobfile.JobError as err:
                errors.append(str(err))
        with mock.patch.object(batch, "open_photos", slow):
            threads = [threading.Thread(target=app.open, args=(self.root / "photos",)), threading.Thread(target=run)]
            threads[0].start()
            scanning.wait(20)
            threads[1].start()
            time.sleep(0.1)
            go.set()
            for thread in threads:
                thread.join(20)
        self.assertIsNone(app.run)
        self.assertIn("different folder", errors[0])

    def test_a_run_uses_the_logo_that_its_tab_shows(self):
        self.folder()
        app = self.serve().app
        app.set_logo("a.png", fx.logo_png())
        shown = app.logo_png()[2]["X-Logo-Id"]
        session = app.open(self.root / "photos")["session"]
        app.set_logo("b.png", fx.logo_png())  # in another tab
        body = {"session": session, "settings": watermark.DEFAULTS}
        for old in (shown, None):
            with self.assertRaisesRegex(jobfile.JobError, "different logo"):
                app.act("run", {**body, "logo": old})
        self.assertIsNone(app.run)
        app.act("run", {**body, "logo": app.logo_png()[2]["X-Logo-Id"]})
        app.run.thread.join(20)
        self.assertEqual(app.run.status()["state"], "done")

    def test_a_job_opens_at_the_start(self):
        job = JobTests.make(self)
        _, start = self.call(self.serve(job=job), "/api/start")
        self.assertEqual((start["opened"]["job"], len(start["opened"]["photos"])), (True, 2))
        shutil.rmtree(job)
        _, start = self.call(self.serve(job=job), "/api/start")
        self.assertIn("could not be opened", start["error"])


if __name__ == "__main__":
    unittest.main()
