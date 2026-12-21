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
