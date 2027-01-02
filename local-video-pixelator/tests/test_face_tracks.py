"""Track coverage ranges and the protected local portrait crop."""

import asyncio
import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

import app
import media
import recovery
import tracking
from media import Clip

FACE = (0.25, 0.25, 0.25, 0.5)


def noop(*_):
    pass


def send(path, headers, body):
    """Post through the real middleware, without an extra HTTP client package."""
    data = json.dumps(body).encode()
    headers = {"host": app.origin[7:], "content-type": "application/json", **headers}
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
    }
    sent, wait = [], [{"type": "http.request", "body": data, "more_body": False}]

    async def receive():
        if wait:
            return wait.pop()
        await asyncio.sleep(60)

    async def collect(message):
        sent.append(message)

    asyncio.run(app.app(scope, receive, collect))
    content = b"".join(m.get("body", b"") for m in sent[1:])
    return SimpleNamespace(
        status_code=sent[0]["status"],
        headers={k.decode(): v.decode() for k, v in sent[0]["headers"]},
        content=content,
        text=content.decode(errors="replace"),
    )


class Coverage(unittest.TestCase):
    def test_ranges_split_at_missing_frames(self):
        keys = dict.fromkeys((11, 4, 6, 5, 9), FACE)
        self.assertEqual(media.ranges(keys), [[4, 6], [9, 9], [11, 11]])
        self.assertEqual(media.ranges({0: FACE}), [[0, 0]])
        self.assertEqual(media.ranges({}), [])

    def info(self, **values):
        clip = Clip(Path("unused"), pts=list(range(20)), status="Ready", **values)
        clip.info = {"streams": [{"codec_type": "video", "time_base": "1/30"}]}
        with patch.object(app, "clips", [clip]):
            return clip, app.command("info", app.Edit())

    def test_info_keeps_pairs_and_adds_parallel_ranges(self):
        first = dict.fromkeys((4, 5, 6, 9, 11), FACE)
        second = dict.fromkeys(range(15, 20), FACE)
        clip, info = self.info(
            tracks=[first, second], disabled={0}, manual={8: [FACE], 1: [FACE]}
        )
        # Disabled tracks keep their coverage. Drawn boxes stay out of it.
        self.assertEqual(info["tracks"], [(4, 11), (15, 19)])
        self.assertEqual(info["trackRanges"], [[[4, 6], [9, 9], [11, 11]], [[15, 19]]])
        self.assertEqual(info["manual"], {8: 1, 1: 1})
        for pair, ranges in zip(info["tracks"], info["trackRanges"], strict=True):
            flat = [n for r in ranges for n in r]
            self.assertEqual(flat, sorted(flat))
            self.assertEqual((flat[0], flat[-1]), tuple(pair))

    def test_info_without_tracks(self):
        _, info = self.info()
        self.assertEqual((info["tracks"], info["trackRanges"]), ([], []))

    def test_ranges_follow_corrections_and_undo(self):
        clip, _ = self.info(tracks=[{1: FACE}])
        self.assertEqual(clip.coverage(), [[[1, 1]]])
        clip.tracks.append(dict.fromkeys((3, 4), FACE))
        clip.corrections.append((3, FACE))
        self.assertEqual(clip.coverage(), [[[1, 1]], [[3, 4]]])
        clip.undo_correction()
        clip.tracks.append({7: FACE})
        self.assertEqual(clip.coverage(), [[[1, 1]], [[7, 7]]])


class Split(unittest.TestCase):
    """A face that is right at first and wrong later stops at a chosen frame."""

    def clip(self, **fields):
        return Clip(
            Path("demo.mov"),
            pts=list(range(10)),
            tracks=[dict.fromkeys((1, 2, 3, 6, 7), FACE), {2: FACE}],
            status="Ready",
            **fields,
        )

    def split(self, clip, k, i):
        with patch.object(app, "clips", [clip]):
            app.command("split", app.Edit(track=k, frame=i))

    def test_a_face_stops_and_the_rest_can_be_covered_again(self):
        clip = self.clip()
        self.split(clip, 0, 3)
        self.assertEqual([len(clip.boxes(i)) for i in range(10)], [0, 1, 2] + 7 * [0])
        self.assertEqual(clip.coverage(), [[[1, 2]], [[2, 2]], [[3, 3], [6, 7]]])
        # The wrong part ends here, and the face is right again.
        self.split(clip, 2, 6)
        self.assertEqual(clip.disabled, {2})
        self.assertEqual([i for i in range(3, 10) if clip.boxes(i)], [6, 7])

    def test_undo_goes_back_in_order(self):
        issue = {"track": 0, "start": 2, "end": 6, "reason": "Track lost"}
        clip = self.clip(issues=[issue])
        before = [dict(t) for t in clip.tracks]
        self.split(clip, 0, 3)
        self.assertEqual(
            [(r["track"], r["start"], r["end"]) for r in clip.issues],
            [(0, 2, 2), (2, 3, 6)],
        )
        clip.tracks.append({8: FACE})
        clip.corrections.append((8, FACE))
        self.split(clip, 0, 2)
        clip.undo_correction()
        clip.undo_correction()
        self.assertEqual(clip.manual, {8: [FACE]})
        clip.undo_correction()
        self.assertEqual(clip.tracks, before)
        self.assertEqual(clip.disabled, set())
        self.assertEqual({r["track"] for r in clip.issues}, {0})
        self.assertFalse(clip.corrections)

    def test_a_possible_face_stays_possible(self):
        clip = self.clip(possible={0}, disabled={0})
        self.split(clip, 0, 3)
        self.assertEqual((clip.possible, clip.disabled), ({0, 2}, {0}))
        clip.undo_correction()
        self.assertEqual((clip.possible, clip.disabled), ({0}, {0}))

    def test_both_parts_need_a_covered_frame(self):
        for k, i in ((0, 1), (0, 8), (1, 2), (5, 3)):
            clip = self.clip()
            with self.subTest(k=k, i=i), self.assertRaises(app.PublicHTTP):
                self.split(clip, k, i)
            self.assertEqual(len(clip.tracks), 2)


class Possible(unittest.TestCase):
    """A find without one clear look at a face goes to a separate list."""

    def test_clear_faces_come_first_and_keep_their_warnings(self):
        tracker = tracking.Tracker()
        ball, face = (0.1, 0.1, 0.1, 0.1), (0.6, 0.6, 0.1, 0.1)
        tracker.add(0, [(*ball, False)], seconds=0)
        tracker.add(1, [(*ball, False), (*face, False)], seconds=0.1)
        tracker.add(2, [(*face, True)], seconds=0.2)  # One clear look is enough.
        tracker.add(3, [(*ball, False)], seconds=0.3)
        tracks = tracker.finish(4)
        self.assertEqual(tracker.possible, {1})
        self.assertEqual([round(t[3][0], 2) for t in tracks], [0.58, 0.08])
        # The ball was away in frame 2 and the face in frame 3.
        held = {
            r["track"]: r["start"]
            for r in tracker.issues
            if r["reason"] == "No reliable motion"
        }
        self.assertEqual(held, {1: 2, 0: 3})

    def test_a_drawn_box_is_always_a_face(self):
        tracker = tracking.Tracker()
        tracker.add(0, [FACE], seconds=0)
        tracker.finish(1)
        self.assertEqual(tracker.possible, set())

    def test_one_sure_model_is_enough(self):
        def large(score):
            box = SimpleNamespace(xmin=0.25, ymin=0.25, width=0.25, height=0.5)
            place = SimpleNamespace(relative_bounding_box=box)
            found = SimpleNamespace(score=[score], location_data=place)
            return SimpleNamespace(
                process=lambda rgb: SimpleNamespace(detections=[found])
            )

        picture = np.zeros((40, 40, 3), np.uint8)
        for small, score, expected in (
            ([], 0.7, False),
            ([], 0.9, True),
            ([(*FACE, False)], 0.7, False),
            ([(*FACE, False)], 0.9, True),
            ([(*FACE, True)], 0.7, True),
        ):
            with (
                self.subTest(small=small, score=score),
                patch.object(tracking, "small_faces", return_value=list(small)),
            ):
                boxes = tracking.detect(large(score), picture)
                self.assertEqual(boxes, [(*FACE, expected)])

    def test_faces_change_together(self):
        clip = Clip(Path("unused"), pts=list(range(5)), status="Ready")
        clip.info = {"streams": [{"codec_type": "video", "time_base": "1/30"}]}
        clip.tracks = [dict.fromkeys(range(5), FACE) for _ in range(4)]
        clip.possible = {2, 3}
        clip.issues = [
            {"track": k, "start": 0, "end": 1, "reason": "Track lost"} for k in range(4)
        ]
        with patch.object(app, "clips", [clip]):
            info = app.command("info", app.Edit())
            self.assertEqual((info["possible"], info["disabled"]), ([2, 3], []))
            self.assertEqual([r["track"] for r in info["issues"]], [0, 1])
            self.assertEqual(len(clip.boxes(0)), 4)
            app.command("cover", app.Edit(tracks={2, 3}, on=False))
            self.assertEqual(clip.disabled, {2, 3})
            app.command("cover", app.Edit(tracks={0, 1, 2, 3}, on=False))
            self.assertEqual(clip.boxes(0), [])
            app.command("cover", app.Edit(tracks={0, 3}))
            self.assertEqual(clip.disabled, {1, 2})
            for wrong in (None, set(), {4}, {-1, 0}):
                with self.subTest(wrong), self.assertRaises(app.PublicHTTP):
                    app.command("cover", app.Edit(tracks=wrong))
            self.assertEqual(clip.disabled, {1, 2})

    def test_saved_edits_keep_the_list_and_older_edits_still_open(self):
        with tempfile.TemporaryDirectory() as d:
            clip = Clip(Path("unused"), pts=[0, 1], project=Path(d) / "x.json")
            clip.tracks, clip.possible = [{0: FACE}, {1: FACE}], {1}
            recovery.save(clip, 0, 32)
            self.assertEqual(clip.save_error, "")
            other = Clip(Path("unused"), pts=[0, 1], project=clip.project)
            recovery.load(other)
            self.assertEqual((other.possible, other.tracks), ({1}, clip.tracks))
            data = json.loads(clip.project.read_bytes())
            del data["possible"]
            clip.project.write_text(json.dumps(data))
            recovery.load(other)
            self.assertEqual((other.possible, other.save_error), (set(), ""))
            data["possible"] = [2]
            clip.project.write_text(json.dumps(data))
            recovery.load(other)
            self.assertIn("Could not read", other.save_error)


class Crop(unittest.TestCase):
    """A blue picture with one textured red 'face' in the upright view."""

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        picture = np.zeros((240, 320, 3), np.uint8)
        picture[:] = (200, 30, 20)
        picture[60:180, 80:160] = (20, 30, 220)
        picture[70:100, 90:110] = 255
        cv2.imwrite(str(cls.root / "upright.png"), picture)
        cls.plain = cls.root / "plain.mov"
        cls.turned = cls.root / "turned.mov"
        flat = cls.root / "flat.mov"

        def ffmpeg(*args):
            subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)

        make = ("-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "10", "-t", "1")
        still = ("-loop", "1", "-i", cls.root / "upright.png")
        ffmpeg(*still, *make, cls.plain)
        ffmpeg(*still, "-vf", "transpose=clock", *make, flat)
        ffmpeg("-display_rotation", "90", "-i", flat, "-c", "copy", cls.turned)

    def clip(self, path=None, tracks=None):
        clip = Clip(path or self.plain, status="Ready")
        clip.stamp = clip.signature()
        clip.info = media.probe(clip.path, noop)
        with media.open_video(clip.path) as src:
            clip.pts = [f.pts for f in src.decode(video=0)]
        clip.tracks = tracks or [dict.fromkeys(range(10), FACE)]
        return clip

    def portrait(self, clip, k=0):
        return clip.portrait(clip.portrait_frames(k))

    def decoded(self, data):
        picture = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        return picture, picture.reshape(-1, 3).mean(0)

    def test_crop_is_small_upright_and_unpixelated(self):
        for path in (self.plain, self.turned):
            with self.subTest(path.name):
                picture, mean = self.decoded(self.portrait(self.clip(path)))
                self.assertLessEqual(max(picture.shape[:2]), 96)
                self.assertGreater(picture.shape[0], picture.shape[1])
                self.assertGreater(mean[2], 150)  # The red face, not the blue scene.
                self.assertLess(mean[0], 90)
                h, w = picture.shape[:2]
                self.assertGreater(picture[h // 5, w // 4].min(), 180)  # Upright mark.

    def test_prefers_frames_outside_warnings(self):
        clip = self.clip()
        clip.tracks = [
            {i: FACE if i > 4 else (0.0, 0.0, 0.9, 0.9) for i in range(10)},
            {2: FACE},
        ]
        clip.issues = [
            {"track": 0, "start": 0, "end": 4, "reason": "Late first detection"},
            {"track": 1, "start": 2, "end": 2, "reason": "Track lost"},
        ]
        self.assertTrue(all(i > 4 for i, _ in clip.portrait_frames(0)))
        self.assertLessEqual(len(clip.portrait_frames(0)), 3)
        self.assertEqual(clip.portrait_frames(1), [(2, FACE)])

    def test_rejects_empty_and_whole_frame_crops(self):
        for box in ((0.5, 0.5, 0.0001, 0.0001), (0.0, 0.0, 1.0, 1.0)):
            with self.subTest(box), self.assertRaises(media.Notice):
                self.portrait(self.clip(tracks=[dict.fromkeys(range(10), box)]))
        # A box past the edge is clamped to the picture.
        self.portrait(self.clip(tracks=[{0: (0.9, 0.9, 0.4, 0.4)}]))

    def test_request_checks(self):
        clip = self.clip()
        app.origin, old = "http://127.0.0.1:1", app.origin
        self.addCleanup(setattr, app, "origin", old)
        good = {"origin": app.origin, "x-session": app.token}
        body = {"track": 0, "revision": clip.revision}

        def post(headers=good, **changes):
            return send("/crop", headers, {**body, **changes})

        before = sorted(p.name for p in self.root.iterdir())
        with patch.object(app, "clips", [clip]), patch.dict(app.job, busy=False):
            reply = post()
            self.assertEqual(reply.status_code, 200)
            self.assertEqual(reply.headers["content-type"], "image/jpeg")
            self.assertEqual(reply.headers["cache-control"], "no-store")
            self.assertEqual(post(headers={"origin": app.origin}).status_code, 403)
            self.assertEqual(
                post(headers={**good, "origin": "http://evil"}).status_code, 403
            )
            self.assertEqual(post(revision="stale").status_code, 409)
            self.assertEqual(post(revision=None).status_code, 409)
            self.assertEqual(post(track=1).status_code, 400)
            self.assertEqual(post(track=-1).status_code, 422)
            self.assertEqual(post(index=3).status_code, 404)
            # A path or box from the client has no effect.
            same = post(path="/etc/passwd", box=[0, 0, 1, 1], frame=5)
            self.assertEqual(same.content, reply.content)
            with patch.object(clip, "portrait", side_effect=RuntimeError("secret")):
                failed = post()
            self.assertEqual(failed.status_code, 422)
            self.assertNotIn("secret", failed.text)
            with patch.dict(app.job, busy=True):
                self.assertEqual(post().status_code, 409)
            clip.stamp = (0, 0, 0)
            self.assertEqual(post().status_code, 422)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), before)

    def test_preview_names_the_faces_of_its_picture(self):
        clip = self.clip(tracks=[{2: FACE}, {3: FACE}, {2: (0.5, 0.5, 0.1, 0.1)}])
        clip.disabled = {2}
        with patch.object(app, "clips", [clip]), patch.dict(app.job, busy=False):
            reply = app.command("preview", app.Edit(frame=2))
        self.assertEqual(
            json.loads(reply.headers["x-faces"]), [[0, *FACE], [2, 0.5, 0.5, 0.1, 0.1]]
        )
        # The picture itself has no frame. Only the box on the page shows it.
        self.assertEqual(reply.body, clip.preview(2, 32))

    def test_slow_crop_does_not_block_the_editor_and_goes_stale(self):
        clip = self.clip()
        started, release = threading.Event(), threading.Event()

        def slow(frames):
            started.set()
            release.wait(10)
            return b"late"

        result = []

        def request():
            try:
                app.crop(app.Edit(track=0, revision=revision))
            except app.PublicHTTP as exc:
                result.append(exc.status_code)

        revision = clip.revision
        with (
            patch.object(app, "clips", [clip]),
            patch.dict(app.job, busy=False),
            patch.object(clip, "portrait", slow),
        ):
            worker = threading.Thread(target=request)
            worker.start()
            self.assertTrue(started.wait(5))
            done = []
            other = threading.Thread(
                target=lambda: done.append(app.command("info", app.Edit()))
            )
            other.start()
            other.join(5)
            self.assertTrue(done)
            app.clips[:] = []
            release.set()
            worker.join(5)
        self.assertEqual(result, [409])


class Masks(unittest.TestCase):
    def test_new_reads_do_not_change_masks_or_saved_edits(self):
        """Coverage and portraits only read. The recovery format stays the same."""
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, LOCALAPPDATA=d):
            clip = Crop.clip(self, Crop.plain)
            clip.tracks = [dict.fromkeys(range(10), FACE), {3: FACE}]
            clip.disabled, clip.manual = {1}, {5: [(0.1, 0.1, 0.2, 0.2)]}
            before = [clip.boxes(i) for i in range(10)], clip.revision
            clip.coverage()
            clip.portrait(clip.portrait_frames(0))
            clip.portrait(clip.portrait_frames(1))
            self.assertEqual(
                ([clip.boxes(i) for i in range(10)], clip.revision), before
            )
            self.assertEqual(
                set(recovery.Snapshot.model_fields),
                {
                    "tracks",
                    "manual",
                    "disabled",
                    "corrections",
                    "issues",
                    "possible",
                    "frame",
                    "block",
                    "count",
                },
            )

    @classmethod
    def setUpClass(cls):
        Crop.setUpClass()
        cls.addClassCleanup(Crop.doClassCleanups)


if __name__ == "__main__":
    unittest.main()
