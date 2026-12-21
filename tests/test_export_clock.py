import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_pixelator import ffmpeg, noop

import media
import quicktime


class Clock(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "clock.mov"
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=128x128:r=30:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=sample_rate=48000:d=0.932",
            "-movie_timescale",
            "600",
            "-c:a",
            "aac",
            "-c:v",
            "libx264",
            self.path,
        )

    def test_inventory(self):
        clock, tracks = quicktime.timeline(self.path, noop)
        self.assertEqual(clock, 600)
        self.assertEqual(tracks[1]["scale"], 48000)
        self.assertEqual(tracks[0]["samples"], 30)

    def clip(self):
        clip = media.Clip(self.path)
        with patch("media.detect", return_value=[]):
            clip.scan(None, noop, noop)
        clip.manual[0] = [(0.1, 0.1, 0.6, 0.6)]
        return clip

    def test_remux_clock(self):
        clip = self.clip()
        target = self.path.with_name("assembled.mov")
        media.remux(clip, self.path, target, noop)
        self.assertEqual(quicktime.timeline(target, noop)[0], 600)

    def test_full_export(self):
        media.export(self.clip(), 32, noop, noop)
        self.assertEqual(
            media.payloads(self.path, noop),
            media.payloads(self.path.parent / "pixelated" / self.path.name, noop),
        )

    def test_retry_uses_one_encode(self):
        clip = self.clip()
        real = media.verify

        def fail_once(*args):
            if verify.call_count == 1:
                raise media.TrackMismatch("timing", "Timing changed")
            return real(*args)

        with (
            patch("media.encode", wraps=media.encode) as encode,
            patch("media.verify", side_effect=fail_once) as verify,
        ):
            media.export(clip, 32, noop, noop)
            self.assertEqual(verify.call_count, 2)
            encode.assert_called_once()

    def test_preflight_stops_before_encode(self):
        clip = self.clip()
        with (
            patch(
                "media.verify_copied",
                side_effect=media.TrackMismatch("timing", "Timing changed"),
            ),
            patch("media.encode", wraps=media.encode) as encode,
        ):
            with self.assertRaises(media.TrackMismatch):
                media.export(clip, 32, noop, noop)
            encode.assert_not_called()

    def test_audio_matrix(self):
        for rate in (44100, 48000):
            for clock in (600, 1000, rate):
                for offset in ("0", "0.0483333"):
                    with self.subTest(rate=rate, clock=clock, offset=offset):
                        path = self.path.with_name(f"{rate}-{clock}-{offset}.mov")
                        ffmpeg(
                            "-i",
                            self.path,
                            "-itsoffset",
                            offset,
                            "-f",
                            "lavfi",
                            "-i",
                            f"sine=sample_rate={rate}:d=0.932",
                            "-map",
                            "0:v",
                            "-map",
                            "1:a",
                            "-c:v",
                            "copy",
                            "-c:a",
                            "aac",
                            "-movie_timescale",
                            str(clock),
                            path,
                        )
                        c = media.Clip(path, media.probe(path, noop))
                        c.timeline = quicktime.timeline(path, noop)
                        target = path.with_name("copy-" + path.name)
                        media.remux(c, path, target, noop)
                        media.restore_tracks(c, target, noop)
                        media.verify_copied(c, target, noop)
                        self.assertEqual(
                            quicktime.timeline(target, noop)[1][1], c.timeline[1][1]
                        )

    def test_audio_corruption(self):
        clip = self.clip()
        for duration in ("0.31", "0.932"):
            target = self.path.with_name(duration + ".mov")
            ffmpeg(
                "-i",
                self.path,
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=900:sample_rate=48000:d={duration}",
                "-map",
                "0:v",
                "-map",
                "1:a",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-movie_timescale",
                "600",
                target,
            )
            media.restore_tracks(clip, target, noop)
            with self.assertRaisesRegex(media.TrackMismatch, "payload"):
                media.verify_copied(clip, target, noop)
        with (
            patch("media.priming", side_effect=[b"original", b"trimmed"]),
            self.assertRaisesRegex(media.TrackMismatch, "padding"),
        ):
            media.verify_copied(clip, self.path, noop)

    def test_hlg(self):
        self.path = self.path.with_name("hlg.mov")
        ffmpeg(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x128:r=25:d=0.4",
            "-pix_fmt",
            "yuv420p10le",
            "-color_trc",
            "arib-std-b67",
            "-color_primaries",
            "bt2020",
            "-colorspace",
            "bt2020nc",
            "-c:v",
            "libx265",
            "-tag:v",
            "hvc1",
            self.path,
        )
        clip = self.clip()
        media.export(clip, 24, noop, noop)
        self.assertEqual(clip.status, "Exported")

    def test_trimmed_audio(self):
        target = self.path.with_name("trimmed.mov")
        ffmpeg(
            "-i",
            self.path,
            "-itsoffset",
            "-0.048333",
            "-i",
            self.path,
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c",
            "copy",
            "-movie_timescale",
            "600",
            target,
        )
        self.path = target
        clip = self.clip()
        media.export(clip, 24, noop, noop)
        media.verify_copied(clip, self.path.parent / "pixelated" / target.name, noop)

    def test_extended_duration_fields(self):
        import io
        import struct

        raw = struct.pack(">I4sB3xQQIQ", 40, b"mdhd", 1, 0, 0, 48000, 2**33)
        box = quicktime.parse(raw)[0]
        self.assertEqual(
            quicktime.clock_fields(io.BytesIO(raw), box)[:2], (48000, 2**33)
        )

    def test_bad_table_size(self):
        data = bytearray(self.path.read_bytes())
        pos = data.index(b"stts")
        data[pos + 8 : pos + 12] = bytes.fromhex("ffffffff")
        self.path.write_bytes(data)
        with self.assertRaises(quicktime.MovieError):
            quicktime.timeline(self.path, noop)

    def test_padding_is_track_relative(self):
        def read(data):
            def probe(*args, output):
                output.write(data)

            with patch("media.run", side_effect=probe):
                return media.priming(self.path, noop)

        expected = read(b"1,1024,0\n2,2112,0\n")
        self.assertEqual(expected, read(b"2,2112,0\n1,1024,0\n"))
        self.assertNotEqual(expected, read(b"2,2112,0\n1,1023,0\n"))
