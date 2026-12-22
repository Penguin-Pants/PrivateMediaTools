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
        clip.undo_follow()
        clip.tracks.append({7: FACE})
        self.assertEqual(clip.coverage(), [[[1, 1]], [[7, 7]]])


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
        import recovery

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
