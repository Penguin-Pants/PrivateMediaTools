import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import app
from media import Clip


class ClipSelectionTests(unittest.TestCase):
    def test_shorter_clip_info_ignores_previous_frame(self):
        clip = Clip(
            Path("short.mp4"),
            info={"streams": [{"codec_type": "video", "time_base": "1/25"}]},
            pts=[0, 1],
            status="Ready",
        )
        previous = app.Edit(frame=100)
        with patch.object(app, "clips", [clip]):
            self.assertEqual(app.command("info", previous)["times"], [0, 1])
            with self.assertRaises(HTTPException) as error:
                app.command("preview", previous)
            self.assertEqual(error.exception.status_code, 400)
