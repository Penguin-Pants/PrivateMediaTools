"""Date rules and the end of a tool. Run in job-format: python -m unittest discover -s tests -p "test_*.py"."""
import datetime
import queue
import struct
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dates
import dialogs


class Dates(unittest.TestCase):
    def test_parse(self):
        base = 1714972089 * 10 ** 9
        self.assertEqual(dates.parse("2024:05:06 07:08:09", "+02:00"), base)
        self.assertEqual(dates.parse("2024-05-06T05:08:09.250Z"), base + 250_000_000)
        self.assertEqual(dates.parse("2024:05:05 23:38:09", "-05:30", "25"), base + 250_000_000)
        for bad in (None, "", "0000:00:00 00:00:00", "    :  :     :  :  ", "2024:13:01 00:00:00", "x"):
            self.assertIsNone(dates.parse(bad))
        local = round(datetime.datetime(2024, 5, 6, 7, 8, 9).timestamp()) * 10 ** 9
        for offset in (None, "bad", "+24:00", "-99:99", "+05:60"):
            self.assertEqual(dates.parse("2024:05:06 07:08:09", offset), local)

    def test_macos_creation_date(self):
        with mock.patch("ctypes.CDLL") as libc:
            setter = libc.return_value.setattrlist
            setter.return_value = 0
            dates.set_created_macos("photo", 12345678901)
        setter.assert_called_once_with(b"photo", struct.pack("=HH5I", 5, 0, 512, 0, 0, 0, 0),
                                       struct.pack("=qq", 12, 345678901), 16, 0)


class Dialogs(unittest.TestCase):
    def test_a_tool_stops_only_without_page_and_work(self):
        srv, work = types.SimpleNamespace(last_ping=time.monotonic() - 60), [True, True]
        dialogs.serve(srv, 30, lambda: work and work.pop(), "Title")
        self.assertEqual(work, [])

    def test_the_time_of_a_dialog_does_not_count(self):
        srv, seen, later = types.SimpleNamespace(last_ping=time.monotonic()), [], []

        def ask(**_):
            srv.last_ping -= 60  # the user looks for the folder for a long time
            return "a/b"
        root = mock.Mock(after=lambda _, step: later.append(step), mainloop=lambda: [later.pop()() for _ in range(3)])
        window = types.SimpleNamespace(Tk=lambda: root, filedialog=types.SimpleNamespace(askdirectory=ask))
        requests, answer = queue.Queue(), queue.Queue()
        requests.put(answer)
        with mock.patch.dict(sys.modules, {"tkinter": window, "tkinter.filedialog": window.filedialog}):
            dialogs.serve(srv, 30, lambda: seen.append(1), "Title", requests)
        self.assertEqual(Path(answer.get_nowait()), Path("a/b"))
        self.assertEqual(seen, [])
        root.destroy.assert_not_called()


if __name__ == "__main__":
    unittest.main()
