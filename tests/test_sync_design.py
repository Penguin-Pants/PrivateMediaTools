import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sync-design.py"
spec = importlib.util.spec_from_file_location("sync_design", SCRIPT)
design = importlib.util.module_from_spec(spec)
spec.loader.exec_module(design)


class SyncDesign(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "design/fonts").mkdir(parents=True)
        (self.root / "design/theme.css").write_bytes(b'src: url("fonts/a.woff2") format("woff2");\n')
        (self.root / "design/fonts/a.woff2").write_bytes(b"font")
        (self.root / "design/logo.svg").write_bytes(b"logo")

    def sync(self, check=False):
        return design.sync(self.root, ["tool/design"], ["page.html"] if (self.root / "page.html").exists() else [], check)

    def test_folder(self):
        missing = ["tool/design/fonts/a.woff2", "tool/design/theme.css"]
        self.assertEqual(self.sync(check=True), missing)
        self.assertFalse((self.root / "tool").exists())
        self.assertEqual(self.sync(), missing)
        self.assertEqual(self.sync(check=True), [])
        self.assertFalse((self.root / "tool/design/logo.svg").exists())
        (self.root / "tool/design/theme.css").write_bytes(b"changed")
        (self.root / "tool/design/fonts/old.woff2").write_bytes(b"old")
        self.assertEqual(self.sync(check=True), ["tool/design/fonts/old.woff2", "tool/design/theme.css"])
        self.sync()
        self.assertEqual(self.sync(check=True), [])

    def test_inline(self):
        self.sync()
        page = self.root / "page.html"
        page.write_bytes(f"<style>\n{design.START}{design.END}\n</style>".encode())
        self.assertEqual(self.sync(check=True), ["page.html"])
        self.sync()
        self.assertIn(b'url("data:font/woff2;base64,Zm9udA==") format("woff2");\n/* design', page.read_bytes())
        self.assertTrue(page.read_bytes().endswith(b"\n</style>"))
        self.assertEqual(self.sync(check=True), [])
        page.write_bytes(b"no lines")
        with self.assertRaises(ValueError):
            self.sync(check=True)


if __name__ == "__main__":
    unittest.main()
