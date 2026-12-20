import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import keep_dates  # noqa: E402

DAY_NS = 86_400 * 10**9


def overwrite_like_browser(path, data):
    """Chrome writes a swap file, then moves it over the original."""
    swap = path.with_name(path.name + ".crswap")
    swap.write_bytes(data)
    os.replace(swap, path)


class KeepDatesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        for name in ["a.jpg", "B.JPEG", "c.png", "notes.txt"]:
            (self.dir / name).write_bytes(b"original")
        (self.dir / "sub").mkdir()
        (self.dir / "sub" / "d.jpg").write_bytes(b"original")
        old = time.time_ns() - 30 * DAY_NS
        for name in ["a.jpg", "B.JPEG", "c.png"]:
            os.utime(self.dir / name, ns=(old, old))
        self.old = old

    def tearDown(self):
        self.tmp.cleanup()

    def run_quiet(self, fn, *args, **kwargs):
        with redirect_stdout(StringIO()):
            return fn(*args, **kwargs)

    def test_save_lists_only_photos_in_the_folder(self):
        dates = self.run_quiet(keep_dates.save, self.dir)
        self.assertEqual(sorted(dates), ["B.JPEG", "a.jpg", "c.png"])
        stored = json.loads((self.dir / keep_dates.STORE).read_text(encoding="utf-8"))
        self.assertEqual(stored["a.jpg"]["modified_ns"], self.old)

    def test_save_refuses_to_replace_saved_dates(self):
        self.run_quiet(keep_dates.save, self.dir)
        with self.assertRaises(SystemExit):
            self.run_quiet(keep_dates.save, self.dir)
        self.run_quiet(keep_dates.save, self.dir, force=True)

    def test_restore_puts_back_modified_date_after_overwrite(self):
        self.run_quiet(keep_dates.save, self.dir)
        overwrite_like_browser(self.dir / "a.jpg", b"pixelated")
        self.assertNotEqual((self.dir / "a.jpg").stat().st_mtime_ns, self.old)
        self.run_quiet(keep_dates.restore, self.dir)
        self.assertEqual((self.dir / "a.jpg").stat().st_mtime_ns, self.old)
        self.assertEqual((self.dir / "a.jpg").read_bytes(), b"pixelated")
        self.assertFalse((self.dir / keep_dates.STORE).exists())

    def test_restore_passes_created_date_to_setter(self):
        self.run_quiet(keep_dates.save, self.dir)
        store = self.dir / keep_dates.STORE
        data = json.loads(store.read_text(encoding="utf-8"))
        data["a.jpg"]["created_ns"] = 123 * DAY_NS
        store.write_text(json.dumps(data), encoding="utf-8")
        calls = {}
        self.run_quiet(keep_dates.restore, self.dir,
                       setter=lambda p, c, a, m: calls.__setitem__(p.name, (c, a, m)))
        self.assertEqual(calls["a.jpg"][0], 123 * DAY_NS)
        self.assertEqual(calls["a.jpg"][2], self.old)

    def test_restore_keeps_store_when_a_file_fails(self):
        self.run_quiet(keep_dates.save, self.dir)

        def failing(path, created, accessed, modified):
            raise PermissionError("locked")

        with self.assertRaises(SystemExit):
            self.run_quiet(keep_dates.restore, self.dir, setter=failing)
        self.assertTrue((self.dir / keep_dates.STORE).exists())

    def test_restore_reports_missing_files(self):
        self.run_quiet(keep_dates.save, self.dir)
        (self.dir / "c.png").unlink()
        out = StringIO()
        with redirect_stdout(out):
            keep_dates.restore(self.dir)
        self.assertIn("c.png", out.getvalue())

    def test_restore_without_save_exits(self):
        with self.assertRaises(SystemExit):
            self.run_quiet(keep_dates.restore, self.dir)

    def test_filetime_conversion(self):
        self.assertEqual(keep_dates.to_filetime(0), 116_444_736_000_000_000)
        self.assertEqual(keep_dates.to_filetime(1_000_000_000), 116_444_736_010_000_000)


if __name__ == "__main__":
    unittest.main()
