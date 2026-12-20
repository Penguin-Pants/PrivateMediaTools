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


class KeepDatesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.out = self.dir / keep_dates.OUT_DIR
        self.out.mkdir()
        self.old = time.time_ns() - 30 * DAY_NS
        for name in ["a.jpg", "B.JPEG", "c.png"]:
            (self.dir / name).write_bytes(b"original")
            os.utime(self.dir / name, ns=(self.old, self.old))
        for name in ["a.jpg", "B.JPEG", "orphan.jpg"]:
            (self.out / name).write_bytes(b"pixelated")

    def tearDown(self):
        self.tmp.cleanup()

    def quiet(self, fn, *args, **kwargs):
        out = StringIO()
        with redirect_stdout(out):
            result = fn(*args, **kwargs)
        return result, out.getvalue()

    def test_copies_modified_date_to_copies_with_same_name(self):
        done, _ = self.quiet(keep_dates.copy_dates, self.dir)
        self.assertEqual(done, 2)
        for name in ["a.jpg", "B.JPEG"]:
            self.assertEqual((self.out / name).stat().st_mtime_ns, self.old)
            self.assertEqual((self.out / name).read_bytes(), b"pixelated")

    def test_originals_are_not_changed(self):
        self.quiet(keep_dates.copy_dates, self.dir)
        self.assertEqual((self.dir / "a.jpg").read_bytes(), b"original")
        self.assertEqual((self.dir / "a.jpg").stat().st_mtime_ns, self.old)

    def test_reports_copies_without_original(self):
        _, out = self.quiet(keep_dates.copy_dates, self.dir)
        self.assertIn("orphan.jpg", out)
        self.assertNotEqual((self.out / "orphan.jpg").stat().st_mtime_ns, self.old)

    def test_passes_original_dates_to_setter(self):
        calls = {}
        self.quiet(keep_dates.copy_dates, self.dir,
                   setter=lambda p, c, a, m: calls.__setitem__(p.name, (c, a, m)))
        st = (self.dir / "a.jpg").stat()
        self.assertEqual(calls["a.jpg"], (keep_dates.created_ns(st), st.st_atime_ns, self.old))

    def test_failure_exits_with_error(self):
        def failing(path, created, accessed, modified):
            raise PermissionError("locked")

        with self.assertRaises(SystemExit):
            self.quiet(keep_dates.copy_dates, self.dir, setter=failing)

    def test_missing_output_folder_exits(self):
        for f in self.out.iterdir():
            f.unlink()
        self.out.rmdir()
        with self.assertRaises(SystemExit):
            self.quiet(keep_dates.copy_dates, self.dir)

    def test_filetime_conversion(self):
        self.assertEqual(keep_dates.to_filetime(0), 116_444_736_000_000_000)
        self.assertEqual(keep_dates.to_filetime(1_000_000_000), 116_444_736_010_000_000)


if __name__ == "__main__":
    unittest.main()
