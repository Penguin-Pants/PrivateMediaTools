"""Start the five tools. Each tool also starts without the launcher."""
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from jobs import JobError

REPO = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"
NO_NODE = "Install Node.js 22 or later from https://nodejs.org, then try again."
BG_MODEL = "models/onnx-community/BiRefNet_lite-ONNX/onnx/model.onnx"  # the same check as in Start BGremover.cmd
VIDEO_ID = "video"

TOOLS = [
    {"id": VIDEO_ID, "name": "Local Video Pixelator", "about": "Cover faces in a video"},
    {"id": "photo", "name": "Bulk Speed Pixelator", "about": "Cover faces in a folder of photos"},
    {"id": "red-photo", "name": "Red Light Corrector: photos", "about": "Correct photos taken in red light"},
    {"id": "red-video", "name": "Red Light Corrector: videos", "about": "Correct videos taken in red light"},
    {"id": "frames", "name": "Frame Extractor", "about": "Save frames from a video"},
    {"id": "background", "name": "BGremover", "about": "Remove the background from an image"},
]


def open_page(url):
    """Open Chrome or Edge, which the tools need. Otherwise use the default browser."""
    if WINDOWS:
        for root in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            for path in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
                program = Path(os.environ.get(root, "")) / path
                if program.is_absolute() and program.is_file():
                    subprocess.Popen([str(program), url])
                    return
    webbrowser.open(url)


def spawn(args, cwd):
    return subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, start_new_session=not WINDOWS)


def console(args, cwd):
    """Start a program in its own window. The window stays open after an error."""
    if not WINDOWS:
        return spawn(args, cwd)
    # cmd removes the outer quotes and keeps the inner ones.
    return subprocess.Popen(f'cmd /d /s /c "{subprocess.list2cmdline(args)} || pause"', cwd=cwd,
                            creationflags=subprocess.CREATE_NEW_CONSOLE)


def serves(url, marker):
    """Return True if url answers with a page of the expected tool."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=2) as response:
            return marker in response.read(100_000)
    except OSError:
        return False


def node():
    found = shutil.which("node")
    if not found:
        raise JobError(NO_NODE)
    return found


def start_video(repo, program):
    if program:
        if not Path(program).is_file():
            raise JobError("Local Video Pixelator is not at the saved location. Choose the program again.")
        spawn([program], Path(program).parent)
        return
    folder = repo / "local-video-pixelator"
    python = folder / (".venv/Scripts/python.exe" if WINDOWS else ".venv/bin/python")
    if not python.is_file():
        raise JobError("Choose the program Local Video Pixelator.exe first.")
    console([str(python), "app.py"], folder)


def start_photo(repo, program):
    spawn([sys.executable, "bulk-speed-pixelator.pyw"], repo / "bulk-speed-pixelator")


def start_frames(repo, program):
    open_page((repo / "frame-extractor" / "index.html").as_uri())


def start_background(repo, program):
    folder, url = repo / "bgremover", "http://localhost:3000/"
    if serves(url, b"<title>BGremover"):
        open_page(url)
    elif WINDOWS:
        console([str(folder / "Start BGremover.cmd")], folder)
    else:
        program = node()
        # There is no window to show a large download, so the user does the setup.
        if not (folder / BG_MODEL).exists() or not (folder / "node_modules").is_dir():
            raise JobError("Set up BGremover first. In its folder, run npm ci and then npm run setup.")
        console([program, "scripts/serve.mjs", "--open"], folder)


def red_light_is_current(folder):
    """The app runs from a build in dist. Return False if the build is missing or old."""
    built = folder / "dist/red-light-corrector/SHA256SUMS.txt"
    if not built.is_file():
        return False
    sources = [p for part in ("src", "video", "packaging", "design", "design/fonts") for p in (folder / part).iterdir()]
    sources += [p for p in folder.iterdir() if p.is_file()]
    return all(p.stat().st_mtime <= built.stat().st_mtime for p in sources)


def start_red_light(repo, page):
    folder = repo / "red-light-corrector"
    dist = folder / "dist/red-light-corrector"
    url = f"http://127.0.0.1:{os.environ.get('RLC_VIDEO_PORT') or '18749'}/video.html"
    title = b"Red Light Corrector"
    if page == "video.html" and serves(url, title):
        open_page(url)
        return
    build = not red_light_is_current(folder)
    if page != "video.html" and (dist / page).is_file() and not shutil.which("node"):
        build = False  # an older build is better than no app
    program = node() if page == "video.html" or build else None

    def run():
        if build:
            # Needs a network connection. If it fails, the window shows why and an older build still starts.
            console([program, "packaging/build.mjs"], folder).wait()
        if not (dist / page).is_file():
            return
        if page != "video.html":
            open_page((dist / page).as_uri())
            return
        process = console([program, "launch.mjs"], dist)
        while process.poll() is None:
            if serves(url, title):
                open_page(url)
                return
            time.sleep(0.3)

    threading.Thread(target=run, daemon=True).start()


STARTERS = {
    VIDEO_ID: start_video,
    "photo": start_photo,
    "frames": start_frames,
    "background": start_background,
    "red-photo": lambda repo, program: start_red_light(repo, "index.html"),
    "red-video": lambda repo, program: start_red_light(repo, "video.html"),
}


def start(tool, program=None, repo=REPO):
    if tool not in STARTERS:
        raise JobError("This tool is unknown.")
    try:
        STARTERS[tool](repo, program)
    except OSError as err:
        raise JobError("The tool could not start. See its README.md for the setup.") from err
