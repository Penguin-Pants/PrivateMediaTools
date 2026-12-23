"""Start the tools. Each tool also starts without the launcher."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

import jobfile
from jobfile import JobError

REPO = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"
NO_NODE = "Install Node.js 22 or later from https://nodejs.org, then try again."
BG_MODEL = "models/onnx-community/BiRefNet_lite-ONNX/onnx/model.onnx"  # the same check as in Start BGremover.cmd
VIDEO_ID = "video"
FRAMES = "frame-extractor/index.html"

TOOLS = [
    # kind None: photos and videos
    {"id": "sort", "kind": None, "name": "Media Sorter", "about": "Keep or reject each photo and video"},
    {"id": VIDEO_ID, "kind": "video", "name": "Local Video Pixelator", "about": "Cover faces in a video"},
    {"id": "photo", "kind": "photo", "name": "Bulk Speed Pixelator", "about": "Cover faces in a folder of photos"},
    {"id": "red-photo", "kind": "photo", "name": "Red Light Corrector: photos", "about": "Correct photos taken in red light"},
    {"id": "red-video", "kind": "video", "name": "Red Light Corrector: videos", "about": "Correct videos taken in red light"},
    {"id": "frames", "kind": "video", "name": "Frame Extractor", "about": "Save frames from a video"},
    {"id": "background", "kind": "photo", "name": "BGremover", "about": "Remove the background from an image"},
    {"id": "check", "kind": None, "name": "Final Check", "about": "Look for visible faces in the finished files"},
    {"id": "watermark", "kind": "photo", "name": "Batch Watermark", "about": "Add your logo to a folder of photos"},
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


def environment(job):
    """Give the job folder to the tool. Without a job, remove a value that the launcher itself got."""
    env = {k: v for k, v in os.environ.items() if k.upper() != jobfile.VARIABLE}
    return {**env, jobfile.VARIABLE: str(job)} if job else env


def spawn(args, cwd, job=None):
    # The launcher runs without a console (pythonw). A tool that inherits its invalid output handles crashes at its first print.
    return subprocess.Popen(args, cwd=cwd, env=environment(job), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=not WINDOWS)


def console(args, cwd, job=None):
    """Start a program in its own window. The window stays open after an error."""
    if not WINDOWS:
        return spawn(args, cwd, job)
    # cmd removes the outer quotes and keeps the inner ones.
    return subprocess.Popen(f'cmd /d /s /c "{subprocess.list2cmdline(args)} || pause"', cwd=cwd,
                            env=environment(job), creationflags=subprocess.CREATE_NEW_CONSOLE)


OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def serves(url, marker):
    """Return True if url answers with a page of the expected tool."""
    try:
        with OPENER.open(url, timeout=2) as response:
            return marker in response.read(100_000)
    except OSError:
        return False


def page_address(url, job=None):
    """Add the id of the job and the way back to the launcher to the address of a page."""
    values = {"job": job, "launcher": os.environ.get(jobfile.LAUNCHER)}
    query = urllib.parse.urlencode({k: v for k, v in values.items() if v}, quote_via=urllib.parse.quote)
    return f"{url}?{query}" if query else url


def open_running(url, job):
    """Open the page of a tool that runs on a fixed address. The tool gets the job folder first."""
    job_id = None
    if job:
        origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(url))
        # A web page of another site cannot send this Origin.
        request = urllib.request.Request(origin + "/api/job", json.dumps({"folder": str(job)}).encode(), {
            "Origin": origin, "Content-Type": "application/json", "X-RLC-Video": "1"})
        try:
            with OPENER.open(request, timeout=30) as response:
                job_id = json.loads(response.read())["job"]
        except (OSError, ValueError, KeyError) as err:
            raise JobError("The tool is open, but it could not open the job. Close its window, then try again.") from err
    open_page(page_address(url, job_id))


def node():
    found = shutil.which("node")
    if not found:
        raise JobError(NO_NODE)
    return found


def start_video(repo, program, job, page):
    if program:
        if not Path(program).is_file():
            raise JobError("Local Video Pixelator is not at the saved location. Choose the program again.")
        spawn([program], Path(program).parent, job)
        return
    folder = repo / "local-video-pixelator"
    python = folder / (".venv/Scripts/python.exe" if WINDOWS else ".venv/bin/python")
    if not python.is_file():
        raise JobError("Choose the program Local Video Pixelator.exe first.")
    console([str(python), "app.py"], folder, job)


def start_photo(repo, program, job, page):
    spawn([sys.executable, "bulk-speed-pixelator.pyw"], repo / "bulk-speed-pixelator", job)


def start_sort(repo, program, job, page):
    spawn([sys.executable, "media-sorter.pyw"], repo / "sorter", job)


def start_check(repo, program, job, page):
    spawn([sys.executable, "final-check.pyw"], repo / "final-check", job)


def start_watermark(repo, program, job, page):
    spawn([sys.executable, "batch-watermark.pyw"], repo / "batch-watermark", job)


def start_frames(repo, program, job, page):
    """The tool is one page and has no local program. The launcher serves it, and reads and saves the files of a job."""
    address, _, token = page.partition("#")
    open_page(f"{page_address(address + FRAMES, job.name if job else None)}#{token}")


def start_background(repo, program, job, page):
    folder, url = repo / "bgremover", "http://localhost:3000/"
    if serves(url, b"<title>BGremover"):
        open_running(url, job)
    elif WINDOWS:
        console([str(folder / "Start BGremover.cmd")], folder, job)
    else:
        program = node()
        # There is no window to show a large download, so the user does the setup.
        if not (folder / BG_MODEL).exists() or not (folder / "node_modules").is_dir():
            raise JobError("Set up BGremover first. In its folder, run npm ci and then npm run setup.")
        console([program, "scripts/serve.mjs", "--open"], folder, job)


def red_light_is_current(folder):
    """The app runs from a build in dist. Return False if the build is missing or old."""
    built = folder / "dist/red-light-corrector/SHA256SUMS.txt"
    if not built.is_file():
        return False
    sources = [p for part in ("src", "video", "packaging", "design", "design/fonts") for p in (folder / part).iterdir()]
    sources += [p for p in folder.iterdir() if p.is_file()]
    return all(p.stat().st_mtime <= built.stat().st_mtime for p in sources)


def start_red_light(repo, name, job):
    """Photos and videos use the same local program, because a page from disk cannot open a job or set file dates."""
    folder = repo / "red-light-corrector"
    dist = folder / "dist/red-light-corrector"
    origin = f"http://127.0.0.1:{os.environ.get('RLC_VIDEO_PORT') or '18749'}/"
    title = b"Red Light Corrector"
    if serves(origin, title):
        open_running(origin + name, job)
        return
    program = node()

    def run():
        if not red_light_is_current(folder):
            # Needs a network connection. If it fails, the window shows why and an older build still starts.
            console([program, "packaging/build.mjs"], folder).wait()
        if not (dist / name).is_file():
            return
        process = console([program, "launch.mjs"], dist)
        while process.poll() is None:
            if serves(origin, title):
                try:
                    open_running(origin + name, job)
                except JobError:
                    open_page(page_address(origin + name, "closed"))  # the page shows that the job is not open
                return
            time.sleep(0.3)

    threading.Thread(target=run, daemon=True).start()


STARTERS = {
    VIDEO_ID: start_video,
    "sort": start_sort,
    "photo": start_photo,
    "frames": start_frames,
    "background": start_background,
    "check": start_check,
    "watermark": start_watermark,
    "red-photo": lambda repo, program, job, page: start_red_light(repo, "index.html", job),
    "red-video": lambda repo, program, job, page: start_red_light(repo, "video.html", job),
}


def start(tool, program=None, repo=REPO, job=None, page=""):
    """Start a tool. job is a job folder or None. page is the address of the launcher page."""
    found = next((t for t in TOOLS if t["id"] == tool), None)
    if not found:
        raise JobError("This tool is unknown.")
    # Media Sorter also opens rejected files, because the user can change a choice there.
    find = jobfile.items_all if tool == "sort" else lambda data: jobfile.items(data, found["kind"])
    if job and not find(jobfile.open_ready(job)):
        raise JobError(f"This job has no {found['kind'] or 'file'}s for {found['name']}. Choose a different job.")
    # Each tool gets this value and shows a link back to the launcher.
    address = urllib.parse.urlsplit(page)
    os.environ[jobfile.LAUNCHER] = f"{address.port}.{address.fragment}" if address.port else ""
    try:
        STARTERS[tool](repo, program, job, page)
    except OSError as err:
        raise JobError("The tool could not start. See its README.md for the setup.") from err
