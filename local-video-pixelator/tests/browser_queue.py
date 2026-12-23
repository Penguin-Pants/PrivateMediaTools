"""Live check of the scan queue in the page, with synthetic video only.

Run with Playwright, PYTHONPATH=. and BROWSER set, like browser_messages.py.
Set QUEUE_SCREENSHOTS to a folder to keep screenshots.
"""

import os
import queue
import subprocess
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

import app
import jobfile

FACE = (0.35, 0.3, 0.12, 0.25)


class Gate:
    """Let the test decide when each scan continues."""

    def __init__(self):
        self.go = threading.Event()

    def detect(self, *args):
        self.go.wait(30)
        return [FACE]


def exercise(browser, url, folder, others):
    page = browser.new_page(
        viewport={"width": 1366, "height": 869}, device_scale_factor=2
    )
    page.set_default_timeout(15000)
    page.on("dialog", lambda d: d.accept())

    def shot(name):
        if os.environ.get("QUEUE_SCREENSHOTS"):
            page.screenshot(path=Path(os.environ["QUEUE_SCREENSHOTS"]) / f"{name}.png")

    def text(selector, part):
        page.wait_for_function(
            "([s,t])=>document.querySelector(s).innerText.includes(t)",
            arg=[selector, part],
        )
        assert page.is_visible(selector), selector

    def options():
        return page.locator("#jobVideo option").all_text_contents()[1:]

    gate = Gate()
    with patch("media.detect", gate.detect):
        page.goto(url)
        text("#jobName", "Job Garden party")
        text("#scanJob", "Scan 3 videos")
        assert options() == [
            "IMG_0001.mov",
            "IMG_0002.mov",
            "IMG_0003.mov",
            "IMG_0004.mov · covered",
        ]
        shot("1-start")
        page.click("#scanJob")
        text("#queueText", "Scanning 1 of 3")
        text("#heading", "Scanning your videos")
        page.wait_for_selector("#scanJob", state="hidden")
        assert page.locator("#jobVideo option:disabled").count() == 1
        page.click("#stopQueue")
        text("#scanJob", "Scan 2 videos")
        gate.go.set()
        text("#scanJob", "Scan 3 videos")
        page.wait_for_selector("#queue", state="hidden")
        page.click("#scanJob")
        page.wait_for_function(
            "()=>document.querySelector('#queueText').innerText==='3 videos ready to review'"
        )
        page.wait_for_selector("#stopQueue", state="hidden")
        text("#heading", "ready to review")
        shot("2-ready")

        # A ready video opens without a scan, also while others scan.
        gate.go.clear()
        app.app.state.file_picker = lambda: [str(p) for p in others]
        page.click("#pick")
        text("#status", "Added 2 videos")
        text("#queueText", "Scanning 4 of 5")
        page.select_option("#jobVideo", label="IMG_0002.mov · ready to review")
        text("#status", "Loaded the saved scan")
        text("#faces", "1")
        text("#recovery", "Scan saved on this device")
        page.wait_for_function("()=>loaded>=0")
        text("#queueText", "Scanning 4 of 5")
        shot("3-review-during-scan")
        page.click("#next")  # the queue does not lock the editor or move the frame
        page.wait_for_timeout(1500)
        text("#position", "Frame 2 /")
        page.click("#export")
        text("#status", "Saved in the covered folder")
        assert "IMG_0002.mov · covered" in options()
        gate.go.set()
        text("#queueText", "4 videos ready to review")
        assert page.input_value("#jobVideo")
        assert options()[4:] == [
            "Beach.mp4 · ready to review",
            "Garden.mp4 · ready to review",
        ]
        page.reload()
        text("#queueText", "4 videos ready to review")
        text("#jobName", "Job Garden party")
        assert len(options()) == 6
        page.click("#forget")
        page.wait_for_selector("#recovery:empty", state="attached")

        # Without a job, the list holds the videos from the file dialog.
        app.app.state.job = None
        app.queue.clear()
        app.clips.clear()
        page.reload()
        page.wait_for_function("()=>!document.querySelector('#pick').disabled")
        page.wait_for_selector("#job", state="hidden")
        page.wait_for_timeout(500)
        assert "went wrong" not in page.inner_text("#status")
        page.click("#start")
        text("#queueText", "2 videos ready to review")
        text("#jobName", "Videos")
        page.select_option("#jobVideo", label="Beach.mp4 · ready to review")
        page.wait_for_function("()=>loaded>=0")
        page.click("#export")
        text("#status", "Saved in the pixelated folder")
        page.wait_for_function(
            "()=>document.querySelector('#jobVideo').innerText.includes('Beach.mp4 · saved')"
        )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as pw:
        os.environ["LOCALAPPDATA"] = temp
        root = Path(temp).resolve()
        folder = root / "Garden party"
        for name in ("originals", "edited", "covered", "../Other"):
            (folder / name).mkdir(parents=True)
        items, others = [], []
        for n in range(6):
            path = (
                folder / f"originals/IMG_000{n + 1}.mov"
                if n < 4
                else root / "Other" / ("Beach.mp4", "Garden.mp4")[n - 4]
            )
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i"]
                + [f"testsrc2=s=640x360:r=30:d=1.{n}", "-c:v", "libx264"]
                + ["-pix_fmt", "yuv420p", path],
                check=True,
            )
            if n < 4:
                items.append(jobfile.new_item("video", f"originals/{path.name}"))
            else:
                others.append(path)
        items[3]["status"] = "covered"
        jobfile.write_json(
            folder / "job.json",
            {"format": jobfile.FORMAT, "version": 1, "state": "ready", "items": items},
        )
        app.app.state.job = folder
        urls = queue.Queue()
        threading.Thread(
            target=app.main, args=(urls.put, lambda: ""), daemon=True
        ).start()
        browser = pw.chromium.launch(executable_path=os.environ["BROWSER"])
        exercise(browser, urls.get(timeout=10), folder, others)
        print(browser.version, "scan queue passed")
        browser.close()
