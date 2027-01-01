"""Small synthetic fixtures for the real local tools and model."""

import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import av
import cv2
import numpy as np

from media import Clip, export, metadata, video_duration
from tracking import Tracker, full_range_detector, raw_box


def noop(*_):
    pass


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *args], check=True)


def synthetic_face():
    a = np.full((512, 512, 3), 170, np.uint8)
    cv2.ellipse(a, (256, 242), (133, 185), 0, 0, 360, (225, 180, 135), -1)
    for x in [201, 311]:
        cv2.ellipse(a, (x, 210), (31, 14), 0, 0, 360, (255, 255, 255), -1)
        cv2.circle(a, (x, 210), 13, (66, 55, 47), -1)
        cv2.circle(a, (x, 210), 7, (16, 16, 16), -1)
        cv2.ellipse(a, (x, 186), (32, 8), 0, 180, 360, (94, 58, 43), 8)
    cv2.ellipse(a, (256, 279), (22, 12), 0, 0, 180, (149, 100, 76), 6)
    cv2.ellipse(a, (256, 323), (40, 12), 0, 0, 180, (170, 75, 60), 10)
    return a


class MovTests(unittest.TestCase):
    def test_exact_vfr_span(self):
        info = {
            "avg_frame_rate": "593100/19769",
            "time_base": "1/600",
            "nb_frames": "1977",
        }
        self.assertEqual(video_duration(info, 1977, 39537), 39538)
        self.assertEqual(video_duration(info, 1976, 39537), 39537)
        info["avg_frame_rate"] = "0/0"
        self.assertEqual(video_duration(info, 1977, 39537), 39537)


class TrackingTests(unittest.TestCase):
    def test_padding_interpolation_hold_and_toggles(self):
        tracker = Tracker()
        tracker.add(5, [(0.2, 0.3, 0.2, 0.3), (0.8, 0.3, 0.1, 0.2)])
        tracker.add(9, [(0.8, 0.3, 0.1, 0.2), (0.3, 0.3, 0.2, 0.3)])
        tracks = tracker.finish(17)
        self.assertEqual(len(tracks), 2)
        self.assertEqual(list(tracks[0]), list(range(1, 14)))
        self.assertAlmostEqual(tracks[0][7][0], 0.25 - 0.24 * 0.2)
        clip = Clip(Path("unused"), tracks=tracks)
        clip.disabled.add(0)
        self.assertEqual(clip.boxes(7), [tracks[1][7]])
        clip.manual[7] = [(0, 0, 0.1, 0.1)]
        self.assertEqual(len(clip.boxes(7)), 2)
        self.assertEqual(len(clip.boxes(8)), 1)

    def test_two_second_hold_uses_time_and_stops_at_cut(self):
        tracker = Tracker()
        blank = np.zeros((90, 160), np.uint8)
        tracker.add(0, [(0.2, 0.3, 0.2, 0.3)], blank, 0)
        for i in range(1, 130):
            tracker.add(i, [], blank, i / 60)
        self.assertEqual(max(tracker.finish(130)[0]), 120)
        tracker = Tracker()
        tracker.add(0, [(0.2, 0.3, 0.2, 0.3)], blank, 0)
        tracker.add(1, [(0.2, 0.3, 0.2, 0.3)], 255 - blank, 0.04)
        before, after = tracker.finish(2)
        self.assertEqual(set(before), {0})
        self.assertEqual(set(after), {1})

    def test_vfr_reacquisition_uses_elapsed_time(self):
        tracker = Tracker()
        tracker.add(0, [(0.1, 0.2, 0.2, 0.2)], seconds=0)
        tracker.add(1, [], seconds=0.9)
        tracker.add(2, [(0.3, 0.2, 0.2, 0.2)], seconds=1)
        self.assertAlmostEqual(tracker.tracks[0][1][0], 0.28 - 0.24 * 0.2)

    def test_rotation(self):
        np.testing.assert_allclose(
            raw_box((0.1, 0.2, 0.3, 0.4), 1), (0.4, 0.1, 0.4, 0.3)
        )
        np.testing.assert_allclose(
            raw_box((0.1, 0.2, 0.3, 0.4), 3), (0.2, 0.6, 0.4, 0.3)
        )


@unittest.skipUnless(
    all(shutil.which(x) for x in ("ffmpeg", "ffprobe", "exiftool")),
    "Install FFmpeg and ExifTool",
)
class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.detector = full_range_detector()
        cls.addClassCleanup(cls.detector.close)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_one_detection_covers_moving_face_before_and_after(self):
        path = self.root / "moving.mp4"
        rng = np.random.default_rng(42)
        patch_rgb = rng.integers(30, 230, (48, 48, 3), dtype=np.uint8)
        positions = [20 + 2 * min(i, 140 - i) for i in range(120)]
        with av.open(str(path), "w") as out:
            stream = out.add_stream("libx264", rate=30)
            stream.width, stream.height = 240, 128
            for x in positions:
                rgb = np.full((128, 240, 3), 15, np.uint8)
                rgb[40:88, x : x + 48] = patch_rgb
                out.mux(stream.encode(av.VideoFrame.from_ndarray(rgb, format="rgb24")))
            out.mux(stream.encode())
        clip = Clip(path)
        # Simulate one detector hit, then a long dropout with a direction change.
        hits = [[] for _ in positions]
        hits[36] = [(positions[36] / 240, 40 / 128, 48 / 240, 48 / 128)]
        with patch("media.detect", side_effect=hits):
            clip.scan(None, noop, noop)
        self.assertEqual(len(clip.tracks), 1)
        for i, x in enumerate(positions):
            self.assertEqual(len(clip.boxes(i)), 1, f"uncovered frame {i}")
            left, top, w, h = clip.boxes(i)[0]
            self.assertLessEqual(left * 240, x)
            self.assertGreaterEqual((left + w) * 240, x + 48)
            self.assertLessEqual(top * 128, 40)
            self.assertGreaterEqual((top + h) * 128, 88)
        clip.manual[36] = hits[36].copy()

        def cancel():
            raise InterruptedError

        with self.assertRaises(InterruptedError):
            clip.track_forward(36, cancel, noop)
        self.assertTrue(clip.manual[36])
        self.assertEqual(len(clip.tracks), 1)
        self.assertEqual(clip.track_forward(36, noop, noop), 119)
        self.assertEqual(set(clip.tracks[1]), set(range(36, 120)))
        self.assertFalse(clip.manual[36])
        self.assertGreater(clip.tracks[1][70][0], clip.tracks[1][36][0] + 0.2)
        clip.disabled.add(1)
        export(clip, 24, noop, noop)
        with av.open(str(self.root / "pixelated" / path.name)) as result:
            for i, frame in enumerate(result.decode(video=0)):
                x = positions[i]
                region = frame.to_ndarray()[44:84, x + 4 : x + 44].astype(int)
                # Lossy encode: measure fine texture, not exact colors. The noise patch scores ~60.
                texture = max(
                    np.abs(np.diff(region, axis=0)).mean(), np.abs(np.diff(region, axis=1)).mean()
                )
                self.assertLess(texture, 8, f"visible texture at {i}")
        clip.disabled.add(0)
        self.assertFalse(any(clip.boxes(i) for i in range(len(positions))))

    def test_existing_output_with_noncanonical_parent(self):
        (self.root / "sub").mkdir()
        (self.root / "pixelated").mkdir()
        clip = Clip(self.root / "sub" / ".." / "source.mp4")
        clip.path.touch()
        clip.stamp = clip.signature()
        (self.root / "pixelated" / clip.path.name).touch()
        with self.assertRaises(FileExistsError):
            export(clip, 16, noop, noop)

    def test_bundled_detector_finds_synthetic_face(self):
        a = synthetic_face()
        path = self.root / "face.mp4"
        frame = self.root / "synthetic.png"
        cv2.imwrite(str(frame), a[:, :, ::-1])
        ffmpeg(
            "-loop",
            "1",
            "-i",
            frame,
            "-frames:v",
            "5",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            path,
        )
        clip = Clip(path)
        clip.scan(self.detector, noop, noop)
        self.assertEqual(len(clip.tracks), 1)
        self.assertEqual(len(clip.tracks[0]), 5)
        protected = clip.preview(2, 32)
        clip.disabled.add(0)
        self.assertNotEqual(protected, clip.preview(2, 32))

    def test_small_moving_faces_in_4k_keep_one_track_each(self):
        sizes = (60, 100, 150, 400)  # Face widths in pixels.
        faces = [
            cv2.resize(
                synthetic_face()[30:450, 100:412],
                (n * 312 // 266, n * 420 // 266),
                interpolation=cv2.INTER_AREA,
            )
            for n in sizes
        ]
        noise = np.random.default_rng(42).integers(-6, 7, (2160, 3840, 1))
        path = self.root / "small.mp4"
        centers = []
        with av.open(str(path), "w") as out:
            stream = out.add_stream("libx264", rate=30, options={"preset": "ultrafast"})
            stream.width, stream.height, stream.pix_fmt = 3840, 2160, "yuv420p"
            for i in range(8):
                rgb = np.full((2160, 3840, 3), 110, np.uint8)
                centers.append([])
                for k, face in enumerate(faces):
                    h, w = face.shape[:2]
                    x, y = 200 + 900 * k + 12 * i, 300 + 350 * k
                    rgb[y : y + h, x : x + w] = face
                    centers[-1].append(((x + w / 2) / 3840, (y + h / 2) / 2160))
                rgb = np.clip(rgb + noise, 0, 255).astype(np.uint8)
                out.mux(stream.encode(av.VideoFrame.from_ndarray(rgb, format="rgb24")))
            out.mux(stream.encode())
        clip = Clip(path)
        clip.scan(self.detector, noop, noop)
        self.assertEqual(len(clip.tracks), len(sizes))
        for i, row in enumerate(centers):
            for size, (cx, cy) in zip(sizes, row, strict=True):
                self.assertTrue(
                    any(
                        x < cx < x + w and y < cy < y + h for x, y, w, h in clip.boxes(i)
                    ),
                    f"{size} px face uncovered on frame {i}",
                )

    def edited(self, path):
        clip = Clip(path)
        clip.scan(self.detector, noop, noop)
        clip.disabled.update(range(len(clip.tracks)))
        clip.manual[1] = [(0.25, 0.25, 0.5, 0.5)]
        self.assertTrue(clip.preview(1, 16).startswith(b"\xff\xd8"))
        return clip

    def test_vfr_audio_timecode_and_metadata(self):
        path = self.root / "with space.MOV"
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x120:r=25",
            "-f",
            "lavfi",
            "-i",
            "sine",
            "-t",
            "0.6",
            "-vf",
            "select=not(eq(n\\,5))",
            "-fps_mode",
            "passthrough",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            "-timecode",
            "00:01:02:03",
            "-metadata",
            "com.apple.quicktime.content.identifier=TEST-ID",
            "-metadata",
            "com.apple.quicktime.make=Example",
            "-movflags",
            "use_metadata_tags",
            path,
        )
        original = path.read_bytes()
        clip = self.edited(path)
        self.assertGreater(len(set(np.diff(clip.pts))), 1)
        export(clip, 16, noop, noop)
        result = self.root / "pixelated" / path.name
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(path.stat().st_mtime_ns, result.stat().st_mtime_ns)
        if os.name == "nt":
            self.assertEqual(path.stat().st_birthtime_ns, result.stat().st_birthtime_ns)
        tags = metadata(result, noop)
        self.assertEqual(tags["Keys:ContentIdentifier"], "TEST-ID")
        self.assertEqual(tags["Keys:Make"], "Example")
        self.assertEqual(
            {k for k in tags if k.startswith(("Keys:", "UserData:", "ItemList:"))},
            {k for k in metadata(path, noop) if k.startswith(("Keys:", "UserData:", "ItemList:"))},
        )
        self.assertTrue(clip.report)
        with av.open(str(path)) as src, av.open(str(result)) as dst:
            for i, (before, after) in enumerate(
                zip(src.decode(video=0), dst.decode(video=0), strict=True)
            ):
                # Bitrate-matched re-encode: outside the box the copy is close, not identical.
                diff = np.abs(
                    before.to_ndarray()[:120].astype(int) - after.to_ndarray()[:120].astype(int)
                )
                if i == 1:
                    self.assertGreater(diff[30:90, 40:120].mean(), 5)
                    diff[30:90, 40:120] = 0
                self.assertLess(diff.mean(), 3)
        with self.assertRaises(FileExistsError):
            export(clip, 16, noop, noop)

    def test_hdr10_and_rotation(self):
        base = self.root / "base.mov"
        path = self.root / "rotated.mov"
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x120:r=24",
            "-t",
            "0.3",
            "-pix_fmt",
            "yuv420p10le",
            "-color_trc",
            "smpte2084",
            "-color_primaries",
            "bt2020",
            "-colorspace",
            "bt2020nc",
            "-c:v",
            "libx265",
            "-x265-params",
            "log-level=error:master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1):max-cll=1000,400",
            "-tag:v",
            "hvc1",
            base,
        )
        ffmpeg("-display_rotation", "90", "-i", base, "-c", "copy", path)
        clip = self.edited(path)
        self.assertEqual(clip.turns, 1)
        export(clip, 20, noop, noop)
        self.assertEqual(clip.status, "Exported")

    def test_subtitles_chapters_cancel_and_copy(self):
        sub = self.root / "sub.srt"
        sub.write_text("1\n00:00:00,000 --> 00:00:00,400\nhello\n")
        chapters = self.root / "chapters.txt"
        chapters.write_text(
            ";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=600\ntitle=Test\n"
        )
        path = self.root / "clip.mp4"
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x120:r=25",
            "-i",
            sub,
            "-i",
            chapters,
            "-map",
            "0",
            "-map",
            "1",
            "-map_chapters",
            "2",
            "-t",
            "0.6",
            "-c:v",
            "libx264",
            "-c:s",
            "mov_text",
            path,
        )
        clip = self.edited(path)

        def cancel():
            raise InterruptedError

        with self.assertRaises(InterruptedError):
            export(clip, 16, cancel, noop)
        self.assertFalse(list((self.root / "pixelated").iterdir()))
        export(clip, 16, noop, noop)
        other = self.root / "second.mp4"
        shutil.copyfile(path, other)
        copy = self.edited(other)
        copy.manual.clear()
        export(copy, 16, noop, noop)
        self.assertEqual(
            (self.root / "pixelated" / other.name).read_bytes(), path.read_bytes()
        )

    def test_six_apple_metadata_tracks(self):
        path = self.root / "phone.MOV"
        mapping = []
        inputs = []
        for i in range(6):
            packet = self.root / f"{i}.bin"
            packet.write_bytes(struct.pack(">III", 12, 1, 100 + i))
            inputs.extend(["-f", "data", "-i", packet])
            mapping.extend(["-map", str(i + 2)])
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x120:r=24",
            "-f",
            "lavfi",
            "-i",
            "sine",
            *inputs,
            "-map",
            "0",
            "-map",
            "1",
            *mapping,
            "-c:v",
            "libx265",
            "-x265-params",
            "log-level=error",
            "-tag:v",
            "hvc1",
            "-c:a",
            "aac",
            "-c:d",
            "copy",
            "-tag:d",
            "mebx",
            "-t",
            "0.5",
            path,
        )
        # FFmpeg writes an empty stsd for mebx. Supply six distinct sample
        # descriptions in this synthetic, trailing-moov fixture.
        data = bytearray(path.read_bytes())
        descriptions = []
        for i in range(6):
            pos = data.index(b"stsd" + struct.pack(">III", 0, 1, 24) + b"stts") - 4
            handler = data.rindex(b"mhlrurl ", 0, pos)
            data[handler + 4 : handler + 8] = b"meta"
            key = f"synthetic.key.{i}".encode()
            key_atom = struct.pack(">I4s", len(key) + 12, b"keyd") + b"mdta" + key
            entry = struct.pack(">I4s6xH", len(key_atom) + 32, b"mebx", 1)
            entry += (
                struct.pack(">I4sII", len(key_atom) + 16, b"keys", len(key_atom) + 8, 1)
                + key_atom
            )
            descriptions.append(entry)
            for atom in (b"moov", b"trak", b"mdia", b"minf", b"stbl", b"stsd"):
                offset = data.rindex(atom, 0, pos + 8) - 4
                size = struct.unpack_from(">I", data, offset)[0]
                struct.pack_into(">I", data, offset, size + len(entry))
            data[pos + 16 : pos + 16] = entry
        path.write_bytes(data)
        clip = self.edited(path)
        self.assertEqual(
            [s["codec_tag_string"] for s in clip.info["streams"][2:]], ["mebx"] * 6
        )
        export(clip, 16, noop, noop)
        output = self.root / "pixelated" / path.name
        self.assertEqual(path.read_bytes(), data)
        result = output.read_bytes()
        for entry in descriptions:
            self.assertEqual(result.count(entry), 1)

    def test_mov_edit_list_rounding_does_not_change_average_rate(self):
        path = self.root / "trim.MOV"
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=30",
            "-frames:v",
            "30",
            "-c:v",
            "libx264",
            "-video_track_timescale",
            "600",
            "-movie_timescale",
            "600",
            path,
        )
        # A movie edit ends one tick earlier than the sample table.
        data = bytearray(path.read_bytes())
        pos = data.index(b"elst") + 12
        self.assertEqual(struct.unpack_from(">I", data, pos)[0], 600)
        struct.pack_into(">I", data, pos, 599)
        path.write_bytes(data)
        clip = self.edited(path)
        self.assertEqual(clip.info["streams"][0]["duration_ts"], 599)
        export(clip, 16, noop, noop)
        self.assertEqual(clip.status, "Exported")

    def test_vfr_hevc_with_b_frames_keeps_frame_times(self):
        # iPhone HEVC: MOV derives avg_frame_rate from decode-order deltas, one tick off the frame times.
        path = self.root / "bframes.MOV"
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=320x240:r=30:d=4",
            "-vf",
            "settb=1/600,setpts=N*20-floor(N/7)",
            "-fps_mode",
            "passthrough",
            "-enc_time_base",
            "1/600",
            "-c:v",
            "libx265",
            "-x265-params",
            "log-level=error",
            "-tag:v",
            "hvc1",
            "-video_track_timescale",
            "600",
            "-movie_timescale",
            "600",
            path,
        )
        clip = self.edited(path)
        v = clip.info["streams"][0]
        frames = int(v["nb_frames"])
        self.assertNotEqual(
            Fraction(v["avg_frame_rate"]), Fraction(frames * 600, int(v["duration_ts"]))
        )
        export(clip, 16, noop, noop)
        self.assertEqual(clip.status, "Exported")
        with av.open(str(self.root / "pixelated" / path.name)) as result:
            self.assertEqual([f.pts for f in result.decode(video=0)], clip.pts)


class LeavingFaces(unittest.TestCase):
    """10 frames a second. The detector sees the face only in the first second."""

    WALL, FIRST, SECOND = (
        cv2.resize(
            np.random.default_rng(n).integers(30, 220, size, np.uint8),
            None,
            fx=8,
            fy=8,
            interpolation=cv2.INTER_CUBIC,
        )
        for n, size in ((1, (60, 90)), (2, (10, 8)), (3, (10, 8)))
    )

    def track(
        self, picture, place=lambda i: (200, 160), count=60, seen=range(10), wall=None, **options
    ):
        wall = self.WALL if wall is None else wall
        tracker = Tracker(**options)
        for i in range(count):
            x, y = place(i)
            image = wall[40:400, 40:600].copy()
            face = picture(i)
            if face is not None:
                image[y : y + 80, x : x + 64] = face
            h, w = image.shape
            found = [(x / w, y / h, 64 / w, 80 / h)] if i in seen else []
            tracker.add(i, found, image, i / 10)
        return tracker, tracker.finish(count)

    def test_a_box_ends_soon_after_the_face_left(self):
        gone = lambda i: self.FIRST if i < 12 else None
        tracker, tracks = self.track(gone)
        self.assertEqual(len(tracks), 1)
        # Cover stays for one second, in case the face only turned away.
        self.assertGreaterEqual(max(tracks[0]), 20)
        self.assertLessEqual(max(tracks[0]), 26)
        self.assertEqual(tracker.issues[-1]["reason"], "Track lost")
        # The user chose the last frame of a drawn box. It does not end early.
        kept = self.track(gone, leave=False)[1]
        self.assertGreater(max(kept[0]), max(tracks[0]))

    def test_a_face_that_looks_the_same_stays_covered(self):
        _, tracks = self.track(lambda i: self.FIRST)
        self.assertEqual(max(tracks[0]), 59)

    def test_a_turned_head_that_moves_stays_covered(self):
        def turning(i):
            part = min(1, max(0, (i - 10) / 12))
            return cv2.addWeighted(self.FIRST, 1 - part, self.SECOND, part, 0)

        def one_way(i):
            return 60 + 6 * i, 160

        def back_and_forth(i):
            return 200 + round(40 * np.sin(i / 4)), 160

        plain = np.full_like(self.WALL, 128)
        for name, move, wall in (
            ("one way", one_way, self.WALL),
            ("back and forth", back_and_forth, self.WALL),
            ("before a plain wall", one_way, plain),
        ):
            with self.subTest(name):
                _, tracks = self.track(turning, move, 50, wall=wall)
                self.assertEqual(max(tracks[0]), 49)
                kept = self.track(turning, move, 50, wall=wall, leave=False)[1]
                self.assertEqual(tracks, kept)

    def test_a_face_behind_an_object_is_covered_when_it_returns(self):
        plain = np.full_like(self.FIRST, 90)
        # Hidden for 1.5 seconds. The detector finds it again 0.3 seconds late.
        hidden = range(12, 27)
        _, tracks = self.track(
            lambda i: plain if i in hidden else self.FIRST,
            count=40,
            seen=[*range(10), *range(30, 40)],
        )
        for i in set(range(40)) - set(hidden):
            self.assertTrue(
                any(
                    x * 560 <= 210 and (x + w) * 560 >= 254
                    for x, _, w, _ in (t[i] for t in tracks if i in t)
                ),
                f"uncovered at {i}",
            )
