import io
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_size_and_tracks import box, ffmpeg, make_mebx, noop

import media
import quicktime


def set_duration(path, ticks, explicit=False):
    data = bytearray(path.read_bytes())
    movie, tracks = quicktime.tracks(data)
    track = tracks[-1]
    mdia = track.child(b"mdia")
    info = mdia.child(b"minf")
    table = info.child(b"stbl")
    for atom, offset in [
        (track.child(b"tkhd"), 20),
        (mdia.child(b"mdhd"), 16),
        (track.child(b"edts").child(b"elst"), 8),
        (table.child(b"stts"), 12),
    ]:
        struct.pack_into(">I", data, atom.start + atom.header + offset, ticks)
    if explicit:
        sizes = table.child(b"stsz")
        size, count = struct.unpack_from(">II", data, sizes.start + 12)
        assert count == 1 and size
        struct.pack_into(">I", data, sizes.start + 12, 0)
        data = quicktime._replace(
            data,
            [movie, track, mdia, info, table, sizes],
            sizes.end,
            sizes.end,
            struct.pack(">I", size),
        )
    path.write_bytes(data)


class DataTiming(unittest.TestCase):
    def test_reject_different_boundaries(self):
        def table(fixed, sizes):
            stsz = box(b"stsz", struct.pack(">III", 0, fixed, 2) + sizes)
            stts = box(b"stts", struct.pack(">IIII", 0, 1, 2, 600))
            data = box(b"stbl", stsz + stts)
            return io.BytesIO(data), quicktime.parse(data)[0]

        fixed = table(4, b"")
        unequal = table(0, struct.pack(">II", 3, 5))
        equal = table(0, struct.pack(">II", 4, 4))
        self.assertFalse(quicktime.matching_sizes(*fixed, *unequal, noop))
        self.assertFalse(quicktime.matching_sizes(*unequal, *fixed, noop))
        self.assertTrue(quicktime.matching_sizes(*fixed, *equal, noop))

    def test_single_sample_export(self):
        with tempfile.TemporaryDirectory() as folder:
            tc = Path(folder) / "clock.mov"
            src = tc.with_name("source.mov")
            ffmpeg(
                "-f",
                "lavfi",
                "-i",
                "testsrc2=s=64x64:r=30",
                "-frames:v",
                "1958",
                "-video_track_timescale",
                "600",
                "-movie_timescale",
                "600",
                "-timecode",
                "01:00:00:00",
                tc,
            )
            make_mebx(tc, src)
            set_duration(src, 39158, explicit=True)
            clip = media.Clip(src)
            with patch("media.detect", return_value=[]):
                clip.scan(None, noop, noop)
            clip.manual[0] = [(0.1, 0.1, 0.6, 0.6)]
            remux = media.remux

            def simulate_drift(c, encoded, target, *args, **kwargs):
                remux(c, encoded, target, *args, **kwargs)
                set_duration(target, 39194)
                delta = media.timing_difference(c, target, 1, noop)
                self.assertEqual(delta["scale"], [600, 600])
                self.assertIn("stts", delta["changed_tables"])
                self.assertEqual(
                    delta["first_difference"],
                    [1, ["0", "0", "19579/300", False], ["0", "0", "19597/300", False]],
                )

            with patch("media.remux", side_effect=simulate_drift):
                media.export(clip, 16, noop, noop)
            self.assertEqual(clip.repair_status[1], "restored")
            self.assertEqual(
                media.payloads(src, noop),
                media.payloads(src.parent / "pixelated" / src.name, noop),
            )
