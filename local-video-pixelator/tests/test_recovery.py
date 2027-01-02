import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import recovery
from media import Clip


class Recovery(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, LOCALAPPDATA=d):
            path = Path(d) / "private.mov"
            path.write_bytes(b"one")

            def reopen():
                c = Clip(path, pts=[0, 1], status="Ready")
                recovery.identify(c, lambda: None)
                recovery.load(c)
                return c

            c = reopen()
            box = (0.1, 0.2, 0.3, 0.4)
            c.manual = {0: [box]}
            c.tracks = [{1: box}, {0: box}]
            c.disabled = {0}
            c.corrections = [(0, box), (0, None)]
            recovery.save(c, 1, 44)
            other = reopen()
            self.assertEqual(other.manual, c.manual)
            self.assertEqual(other.corrections, c.corrections)
            self.assertEqual(other.disabled, {0})
            self.assertEqual((other.frame, other.block), (1, 44))
            c.manual.clear()
            with patch("recovery.atomic", side_effect=OSError("disk full")):
                recovery.save(c, 0, 32)
            self.assertTrue(c.save_error)
            self.assertEqual(reopen().manual, {0: [box]})
            path.write_bytes(b"two")
            self.assertFalse(reopen().manual)
            path.write_bytes(b"one")
            recovery.delete(other)
            self.assertFalse(reopen().manual)
