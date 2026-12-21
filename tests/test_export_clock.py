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
