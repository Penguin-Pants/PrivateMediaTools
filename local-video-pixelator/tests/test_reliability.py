"""Deterministic, local fixtures for the reliability plan."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np
from test_pixelator import ffmpeg, noop

import media
from tracking import Tracker


class Coverage(unittest.TestCase):
    def crossing(self, textured):
        tracker = Tracker()
        for i, x in enumerate((20, 30, 40, 60, 70, 80)):
            image = np.zeros((100, 100), np.uint8)
            boxes = []
            for j, left in enumerate((x, 100 - x)):
                if textured:
                    image[20:37, left : left + 17] = 70 + 150 * j
                boxes.append((left / 100, 0.2, 0.17, 0.17))
            tracker.add(i, boxes[::-1] if i % 2 else boxes, image, i / 30)
        return tracker

    def test_tied_detections_do_not_multiply_tracks(self):
        tracker = Tracker()
        for i in range(10):
            tracker.add(i, [(0.25, 0.25, 0.15, 0.15)] * 2, seconds=i / 30)
        self.assertEqual(len(tracker.tracks), 2)
        self.assertTrue(any(r["reason"] == "Ambiguous match" for r in tracker.issues))

    def test_selected_identity(self):
        tracker = self.crossing(True)
        clip = media.Clip(Path("unused"), tracks=tracker.finish(6), disabled={1})
        for i, x in enumerate((20, 30, 40, 60, 70, 80)):
            (box,) = clip.boxes(i)
            self.assertLessEqual(box[0], x / 100)
            self.assertGreaterEqual(box[0] + box[2], (x + 17) / 100)
            self.assertFalse(box[0] < (108.5 - x) / 100 < box[0] + box[2])

    def test_ambiguous_crossing(self):
        t = self.crossing(False)
        self.assertTrue(any(r["start"] <= 3 and r["track"] == 0 for r in t.issues))


class Reliability(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "synthetic Ω.mov"
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=128x128:r=30:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=d=1",
            "-c:a",
            "pcm_s16le",
            "-c:v",
            "libx264",
            self.path,
        )
        self.clip = media.Clip(self.path)
        with patch("media.detect", return_value=[]):
            self.clip.scan(None, noop, noop)
        self.clip.manual[1] = [(0.1, 0.1, 0.6, 0.6)]

    def test_offset(self):
        b = self.path.with_name("late.mov")
        ffmpeg(
            "-i",
            self.path,
            "-itsoffset",
            "0.5",
            "-i",
            self.path,
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c",
            "copy",
            b,
        )
        self.assertEqual(float(media.probe(b, noop)["streams"][1]["start_time"]), 0.5)
        with self.assertRaisesRegex(ValueError, "timing"):
            media.verify(self.clip, b, noop, True)
        self.assertEqual(self.clip.diagnostic["track_type"], "audio")
        self.assertGreater(self.clip.diagnostic["affected"], 0)

    def test_missing_mask(self):
        with patch("media.pixelate"), self.assertRaisesRegex(ValueError, "mosaic"):
            media.export(self.clip, 24, noop, noop)
        self.assertFalse((self.path.parent / "pixelated" / self.path.name).exists())

    def test_correction(self):
        c = self.clip
        c.track_forward(1, noop, noop, end=6)
        self.assertEqual(list(c.tracks[-1]), list(range(1, 7)))
        c.undo_correction()
        self.assertEqual(len(c.tracks), 0)
        self.assertEqual(len(c.manual[1]), 1)

    def test_disk_preflight(self):
        with patch("media.shutil.disk_usage") as disk, patch("media.encode") as encode:
            disk.return_value.free = 0
            with self.assertRaisesRegex(OSError, "space"):
                media.export(self.clip, 24, noop, noop)
            encode.assert_not_called()

    def test_cancel_stages_and_retry(self):
        original = self.path.read_bytes()
        final = self.path.parent / "pixelated" / self.path.name

        def progress(_):
            pass

        for label in [
            "Encoding",
            "Remuxing",
            "Repairing",
            "Copying tags",
            "Verifying",
            "Comparing",
            "Publishing",
        ]:

            def interrupt(stage, prefix=label):
                if stage.startswith(prefix):
                    raise InterruptedError

            progress.stage = interrupt
            with self.assertRaises(InterruptedError):
                media.export(self.clip, 24, noop, progress)
            self.assertEqual(list(final.parent.iterdir()), [])
            self.assertEqual(original, self.path.read_bytes())
        media.export(self.clip, 24, noop, noop)
        self.assertTrue(final.exists())

    def test_destination_race(self):
        final = self.path.parent / "pixelated" / self.path.name

        def progress(_):
            pass

        def create(label):
            if label.startswith("Publishing"):
                final.write_bytes(b"other job")

        progress.stage = create
        with self.assertRaises(FileExistsError):
            media.export(self.clip, 24, noop, progress)
        self.assertEqual(final.read_bytes(), b"other job")

    def test_missing_encoded_mask(self):
        with self.assertRaisesRegex(ValueError, "Missing mosaic"):
            media.verify(self.clip, self.path, noop, True, 24)

    def test_duplicate_audio_and_high_frame_rates(self):
        for fps in (24, 25, 29.97, 30, 59.94, 60, 120, 240):
            with self.subTest(fps=fps):
                path = self.path.with_name(f"high-{fps}.mp4")
                ffmpeg(
                    "-f",
                    "lavfi",
                    "-i",
                    f"testsrc2=s=128x96:r={fps}",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine",
                    "-map",
                    "0",
                    "-map",
                    "1",
                    "-map",
                    "1",
                    "-t",
                    "0.25",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    path,
                )
                clip = media.Clip(path)
                with patch("media.detect", return_value=[]):
                    clip.scan(None, noop, noop)
                clip.manual[1] = [(0.2, 0.2, 0.4, 0.4)]
                media.export(clip, 12, noop, noop)
                self.assertEqual(clip.status, "Exported")

    def test_no_space_mid_write(self):
        def fail(clip, path, *args):
            path.write_bytes(b"partial")
            raise OSError(28, "No space left")

        with patch("media.encode", side_effect=fail), self.assertRaises(OSError):
            media.export(self.clip, 24, noop, noop)
        self.assertEqual(list((self.path.parent / "pixelated").iterdir()), [])

    def test_stale_source(self):
        self.path.write_bytes(b"replacement")
        with self.assertRaisesRegex(ValueError, "Original changed"):
            media.export(self.clip, 24, noop, noop)

    def test_malformed_header(self):
        import quicktime

        for data in (b"bad", b"\x00\x00\x00\x01moov", b"\xff\xff\xff\xffmdat"):
            with self.assertRaises(ValueError):
                quicktime.parse(data)


class Samples(unittest.TestCase):
    def test_render_planes_and_injected_errors(self):
        rng = np.random.default_rng(42)
        for fmt in ("yuv420p", "yuv420p10le"):
            for turn in range(4):
                frame = av.VideoFrame(160, 94, fmt)
                for plane in media.samples(frame):
                    plane[:] = rng.integers(0, 255, plane.shape)
                boxes = [(0.05, 0.1, 0.51, 0.5), (0.2, 0.3, 0.25, 0.25)]
                media.render(frame, boxes, 13, turn, 0)
                actual = media.pixelate
                for shifted, block in [([(0.45, 0.5, 0.5, 0.5)], 13), (boxes, 5)]:
                    with (
                        patch(
                            "media.pixelate",
                            side_effect=lambda f, b, s, t, shifted=shifted, block=block, actual=actual: (
                                actual(f, shifted, block, t)
                            ),
                        ),
                        self.assertRaisesRegex(ValueError, "mosaic"),
                    ):
                        media.render(frame, boxes, 13, turn, 1)

    def test_blocks_grow_with_the_box(self):
        def blocks(box, block, turn=0):
            frame = av.VideoFrame(3840, 2160, "yuv420p")
            for plane in media.samples(frame):
                plane[:] = np.random.default_rng(1).integers(0, 255, plane.shape)
            media.render(frame, [box], block, turn, 0)
            luma = next(media.samples(frame))
            x, y, w, h = media.raw_box(box, turn)
            patch = luma[
                int(y * 2160) + 1 : int((y + h) * 2160) - 1,
                int(x * 3840) + 1 : int((x + w) * 3840) - 1,
            ].astype(int)
            return tuple(
                1 + np.count_nonzero(np.abs(np.diff(patch, axis=k)).sum(1 - k))
                for k in (1, 0)
            )

        large = (0.25, 0.1, 0.25, 0.75)  # 960 x 1620 px
        self.assertEqual(blocks(large, 32), (7, 12))
        self.assertEqual(blocks(large, 4), (7, 12))
        self.assertLessEqual(max(blocks(large, 32, 1)), 12)
        # A setting that is already coarser stays in force.
        self.assertEqual(blocks((0.25, 0.25, 0.05, 0.1), 32), (6, 7))

    def test_timing_units_drift_and_missing(self):
        from fractions import Fraction
        from types import SimpleNamespace

        def stamp(scale, offset):
            return media.packet_time(
                SimpleNamespace(
                    pts=scale + offset,
                    dts=None,
                    duration=scale,
                    time_base=Fraction(1, scale),
                )
            )

        self.assertEqual(stamp(600, 0), stamp(90000, 0))
        self.assertNotEqual(stamp(600, 0), stamp(90000, 1))
        self.assertIsNone(stamp(600, 0)[1])

    @unittest.skipIf(__import__("os").name == "nt", "Sparse fixture runs on Linux")
    def test_sparse_extended_box(self):
        import struct
        import tracemalloc

        from test_size_and_tracks import box

        import quicktime

        with tempfile.TemporaryDirectory() as folder:
            original = Path(folder) / "original.mov"
            output = Path(folder) / "output.mov"

            def header(entry):
                data = box(b"stsd", struct.pack(">II", 0, 1) + entry)
                data = box(b"minf", box(b"stbl", data))
                return box(
                    b"moov",
                    box(
                        b"trak", box(b"mdia", box(b"hdlr", b"\0" * 8 + b"meta") + data)
                    ),
                )

            entry = box(b"mebx", b"\0" * 8)
            original.write_bytes(header(entry))
            peaks = []
            for size in (1 << 29, 10 << 29):
                with output.open("wb") as file:
                    file.write(struct.pack(">I4sQ", 1, b"mdat", size))
                    file.seek(size)
                    file.write(header(b""))
                tracemalloc.start()
                try:
                    self.assertEqual(quicktime.repair(original, output), [1])
                    peaks.append(tracemalloc.get_traced_memory()[1])
                finally:
                    tracemalloc.stop()
                with output.open("rb") as file:
                    file.seek(size)
                    self.assertEqual(file.read(), header(entry))
            self.assertLess(peaks[1] - peaks[0], 16 * 1024**2)

    def test_metadata_paging(self):
        report = media.Report()
        self.addCleanup(report.db.close)
        for i in range(210):
            report[f"Keys:{i:03d}"] = [None, i]
        self.assertEqual(len(report.page(0)), 100)
        self.assertEqual(len(report.page(200)), 10)
        self.assertEqual(report.page(100)["Keys:100"], [None, 100])

    def test_duration_and_missing_detection_warning(self):
        picture = np.random.default_rng(42).integers(0, 255, (80, 120), dtype=np.uint8)
        tracker = Tracker()
        tracker.add(0, [(0.2, 0.2, 0.4, 0.4)], picture, 0)
        for i in range(1, 28):
            tracker.add(i, [], picture, i / 10)
        self.assertIn(27, tracker.tracks[0])
        self.assertTrue(
            any(
                r["reason"] == "Long gap since detection" and r["start"] == 21
                for r in tracker.issues
            )
        )

    def test_stale_edit_and_track_toggle(self):
        from fastapi import HTTPException

        import app

        clip = media.Clip(
            Path("test.mov"),
            pts=[0],
            status="Ready",
            tracks=[{0: (0.1, 0.1, 0.2, 0.2)}],
        )
        clip.issues = [{"track": 0, "start": 0, "end": 0}]
        edit = app.Edit(revision=clip.revision)
        with patch.object(app, "clips", [clip]):
            app.command("toggle", edit)
            self.assertFalse(clip.review())
            with self.assertRaises(HTTPException) as stale:
                app.command("toggle", edit)
            self.assertEqual(stale.exception.status_code, 409)
            self.assertIn(0, clip.disabled)

    def test_exact_phone_rate(self):
        import struct

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "vfr.mov"
            ffmpeg(
                "-f",
                "lavfi",
                "-i",
                "testsrc2=s=64x64:r=30",
                "-vf",
                r"settb=1/600,setpts=PTS-2*gte(N\,1000)",
                "-frames:v",
                "1977",
                "-fps_mode",
                "passthrough",
                "-enc_time_base",
                "1:600",
                "-c:v",
                "libx264",
                "-bf",
                "0",
                "-video_track_timescale",
                "600",
                "-movie_timescale",
                "600",
                path,
            )
            raw = bytearray(path.read_bytes())
            # Set the last sample to 20 ticks and make the edit one tick shorter.
            offset = raw.index(b"stts")
            count = struct.unpack_from(">I", raw, offset + 8)[0]
            self.assertEqual(
                struct.unpack_from(">I", raw, offset + 4 + 8 * count)[0], 1
            )
            struct.pack_into(">I", raw, offset + 8 + 8 * count, 20)
            struct.pack_into(">I", raw, raw.index(b"elst") + 12, 39537)
            struct.pack_into(">I", raw, raw.index(b"mdhd") + 20, 39538)
            struct.pack_into(">I", raw, raw.index(b"mvhd") + 20, 39537)
            struct.pack_into(">I", raw, raw.index(b"tkhd") + 24, 39537)
            path.write_bytes(raw)
            clip = media.Clip(path)
            with patch("media.detect", return_value=[]):
                clip.scan(None, noop, noop)
            info = media.video(clip.info)
            self.assertEqual(info["avg_frame_rate"], "593100/19769")
            self.assertEqual(info["duration_ts"], 39537)
            clip.manual[1] = [(0.2, 0.3, 0.5, 0.5)]
            media.export(clip, 16, noop, noop)
            self.assertEqual(clip.status, "Exported")
