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

    def test_select_and_export_only_one_video(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            chosen = Path(folder) / "selected.MOV"
            chosen.touch()
            (Path(folder) / "other.mp4").touch()
            with (
                patch.object(app, "clips", []),
                patch.object(app, "job", {}),
                patch.object(
                    app.app.state, "file_picker", create=True, return_value=str(chosen)
                ) as picker,
                patch.object(app, "full_range_detector"),
                patch.object(app.Clip, "scan", autospec=True) as scan,
                patch.object(app, "export") as export,
            ):
                app.work("open", 32)
                scan.assert_called_once()
                self.assertEqual([c.path for c in app.clips], [chosen.resolve()])
                current = app.clips[0]
                current.status = "Ready"
                for invalid in ("", folder, str(chosen.with_suffix(".txt"))):
                    picker.return_value = invalid
                    app.work("open", 32)
                    self.assertIs(app.clips[0], current)
                scan.assert_called_once()
                app.work("export", 32)
                export.assert_called_once()
                self.assertIs(export.call_args.args[0], current)
