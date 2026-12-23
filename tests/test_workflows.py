"""A tool test is skipped if the same files passed before. The skip must know each file that starts the test."""
import re
import unittest
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"


class SkippedTests(unittest.TestCase):
    def test_the_skip_uses_the_same_files_as_the_start(self):
        checked = 0
        for file in sorted(WORKFLOWS.glob("*.yml")):
            text = file.read_text(encoding="utf-8")
            keys = re.findall(r"key: passed-.*hashFiles\((.*)\)", text)
            if not keys:
                continue
            start = re.search(r"  pull_request:\n    paths:.*\n((?:      .*\n)+)", text)[1]
            paths = re.findall(r"^      - '(.*)'$", start, re.M)
            self.assertIn(f".github/workflows/{file.name}", paths)
            for key in keys:
                self.assertEqual(re.findall(r"'([^']*)'", key), paths, file.name)
                checked += 1
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()
