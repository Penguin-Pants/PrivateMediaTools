"""Entry point for the portable Windows runtime."""

import ctypes
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def notify(message):
    ctypes.windll.user32.MessageBoxW(None, message, "Local Video Pixelator", 0x10)


def main():
    os.chdir(ROOT)
    tools = ROOT / "tools"
    for name in ("ffmpeg.exe", "ffprobe.exe", "exiftool.exe"):
        if not (tools / name).is_file():
            raise FileNotFoundError
    os.environ["PATH"] = str(tools) + os.pathsep + os.environ.get("PATH", "")
    os.environ["MPLBACKEND"] = "Agg"
    import app

    def choose():
        launcher = ROOT / "Local Video Pixelator.exe"
        paths = app.run(app.check_picker, str(launcher), "--pick").decode("utf-16-le")
        return [path for path in paths.split("\n") if path]

    def ready(url):
        ctypes.windll.user32.PostMessageW(ctypes.c_void_p(int(sys.argv[1])), 0x10, 0, 0)
        try:
            app.launch(url)
        except OSError:
            notify(app.BROWSER)

    app.main(open_browser=ready, file_picker=choose)


if __name__ == "__main__":
    try:
        # Windowless processes may have no standard streams.
        with open(os.devnull, "w", encoding="utf-8") as sink:
            sys.stdout = sys.stdout or sink
            sys.stderr = sys.stderr or sink
            main()
    except (Exception, SystemExit):  # noqa: BLE001 - no console for startup errors
        notify(
            "Pixelator could not start. Extract the entire ZIP into a new folder and open the app there."
        )
        sys.exit(1)
