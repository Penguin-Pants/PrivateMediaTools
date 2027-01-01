"""Optional live message checks. Run with Playwright, PYTHONPATH=. and BROWSER set."""

import os
import queue
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

import app


def exercise(page, url, path):
    dialogs = []

    def accept(dialog):
        dialogs.append(dialog.message)
        dialog.accept()

    page.on("dialog", accept)
    page.set_default_timeout(12000)

    def text(selector, part):
        page.wait_for_function(
            "([s,t])=>document.querySelector(s).innerText.includes(t)",
            arg=[selector, part],
        )
        assert page.is_visible(selector), selector

    page.goto(url)
    assert page.title() == "Pixelator · Local video editor"
    text("#files", "No video loaded")
    text("#title", "Preview")
    text("#hint", "stays on this device")
    text("#status", "begin")
    text("#tracks", "Clear faces start selected")

    def delayed_pick():
        time.sleep(1)
        return ""

    app.app.state.file_picker = delayed_pick
    page.click("#start")
    text("#heading", "Choose an MP4")
    text("#status", "No video selected")
    app.app.state.file_picker = lambda: "wrong.txt"
    page.click("#pick")
    text("#status", "existing MP4")
    app.app.state.file_picker = lambda: str(path)
    with patch.object(app.Clip, "scan", side_effect=RuntimeError("Traceback secret")):
        page.click("#pick")
        text("#error", "could not be scanned")
        text("#heading", "Scan failed")
        assert "secret" not in page.inner_text("body")

    def cancelled_scan(self, detector, stop, progress):
        while True:
            stop()
            time.sleep(0.02)

    with patch.object(app.Clip, "scan", cancelled_scan):
        page.click("#start")
        text("#heading", "Looking for faces")
        page.click("#cancel")
        text("#status", "Scan cancelled")
        text("#heading", "Cancelled")
    with patch("media.detect", return_value=[]):
        page.click("#start")
        text("#tracks", "No faces found")
    page.wait_for_selector("#screen")
    assert "Open another video" in dialogs[-1]
    page.click("#play")
    page.wait_for_timeout(120)
    page.evaluate("pause()")
    page.click("#prev")
    page.wait_for_timeout(150)
    page.click("#draw")
    text("#draw", "Drag around")
    rect = page.locator("#screen").bounding_box()
    page.mouse.move(rect["x"] + 50, rect["y"] + 40)
    page.mouse.down()
    page.mouse.move(rect["x"] + 135, rect["y"] + 120)
    page.mouse.up()
    text("#manual", "drawn box")
    page.evaluate("edit('add',{box:[.1,.1,.2,.3]})")
    text("#manual", "2 drawn boxes")
    page.click("#undo")
    text("#manual", "1 drawn box")
    page.fill("#endFrame", "")
    page.click("#follow")
    text("#status", "whole frame")
    page.fill("#endFrame", "15")
    worker = app.work

    def delayed_work(*args):
        time.sleep(0.8)
        worker(*args)

    with patch.object(app, "work", delayed_work):
        page.click("#follow")
        text("#heading", "Following the selected box")
        text("#status", "right person")
    page.click("#undoTrack")
    page.wait_for_selector("#follow")
    page.click("#undo")
    page.wait_for_selector("#follow", state="hidden")
    clip = app.clips[0]
    # Exercise actual report and timeline rendering with controlled local state.
    clip.tracks = [{i: (0.12, 0.12, 0.25, 0.3) for i in range(20)}]
    clip.issues = [
        {"track": 0, "start": i, "end": i + int(i == 0), "reason": r}
        for i, r in enumerate(app.REASONS)
    ]
    page.evaluate("select(0)")
    text("#problem", "sections need review")
    for reason in app.REASONS.values():
        page.focus("#jump")
        page.keyboard.press("Enter")
        text("#problem", reason)
        if reason == app.REASONS["Late first detection"]:
            text("#problem", "Frames 1–2")
    page.locator("#tracks input").uncheck()
    page.wait_for_selector("#jump:disabled")
    text("#problem", "No sections need review")
    with patch.object(app, "export", side_effect=PermissionError("private")):
        page.click("#export")
        text("#error", "Access was denied")
        with patch("recovery.atomic", side_effect=OSError("disk full")):
            page.click("#saveEdits")
            text("#recovery", "Could not save")
        page.click("#saveEdits")
        text("#recovery", "Reopen the same video")
    with page.expect_download() as downloaded:
        page.click("#diagnostic")
    report = downloaded.value.path().read_text()
    assert (
        "Export failed" in report
        and "private" not in report
        and path.name not in report
    )
    assert "unchanged copy" in dialogs[-1]
    page.locator("#tracks input").check()
    page.wait_for_selector("#jump:enabled")
    with patch("media.shutil.disk_usage") as disk:
        disk.return_value.free = 0
        page.click("#export")
        text("#error", "Not enough space")
    assert "amber" in dialogs[-1]

    def wait_for_cancel(clip, path, block, stop, progress):
        progress(0.13)
        while True:
            stop()
            time.sleep(0.02)

    with (
        patch("media.encode", side_effect=wait_for_cancel),
        patch.object(app, "work", delayed_work),
    ):
        page.click("#export")
        text("#heading", "Preparing to save")
        text("#heading", "Applying pixelation")
        text("#hint", "13% complete")
        text("#files", "Working…")
        assert not page.is_visible("#error")
        if os.environ.get("MESSAGE_SCREENSHOT"):
            page.screenshot(path=os.environ["MESSAGE_SCREENSHOT"])
        assert "MiB" not in page.inner_text("#heading")
        page.click("#cancel")
        text("#status", "Export cancelled")
    with patch.object(clip, "preview", side_effect=RuntimeError("Traceback secret")):
        page.click("#next")
        text("#status", "nearby frame")
        text("#heading", "Preview unavailable")
    page.click("#prev")
    page.wait_for_selector("#screen")
    clip.issues = clip.issues[:1]
    page.evaluate("select(0)")
    text("#problem", "1 section needs")
    page.click("#export")
    text("#status", "Saved in")
    page.click("#report")
    text("#diff", "Sections to check")
    page.click("#dialog button")
    clip.report["Review:Inconclusive mosaic frames"] = [None, 1]
    clip.report["HDR:Dolby Vision metadata"] = ["Present", "Dropped"]
    clip.report["Keys:Location"] = ["example", None]
    clip.report["Global:FFprobe:sample"] = [None, "sample"]
    page.click("#report")
    text("#diff", "hard to verify")
    text("#diff", "Extra HDR")
    text("#diff", "Video details")
    text("#diff", "Other details")
    page.click("#dialog button")
    for i in range(110):
        clip.report[f"Track1:FFprobe:sample{i}"] = [None, i]
    page.evaluate("select(0)")
    page.click("#report")
    page.click("#more")
    page.wait_for_selector("#older")
    assert "FFprobe" not in page.inner_text("#diff")
    page.click("#older")
    page.click("#dialog button")
    assert (path.parent / "pixelated" / path.name).exists()
    with patch.object(
        clip.report, "page", side_effect=RuntimeError("Traceback secret")
    ):
        page.click("#report")
        text("#status", "comparison could not")
    with patch.object(clip, "review", side_effect=RuntimeError("Traceback secret")):
        page.evaluate("api('info').catch(showProblem)")
        text("#status", "could not finish")
    for route, code in [("/missing", 405), ("/missing/path", 404)]:
        missing = page.request.get(app.origin + route)
        assert missing.status == code and "Open the editor" in missing.json()["message"]
    assert page.request.post(app.origin + "/status").status == 403
    assert (
        page.request.get(
            app.origin + "/" + app.PAGE, headers={"Host": "wrong.invalid"}
        ).status
        == 403
    )
    # Send malformed requests through the real loopback server and client.
    for action, data, part in [
        ("info", {"block": -1}, "selection is invalid"),
        ("info", {"index": 8}, "no longer open"),
        ("follow", {}, "Draw a box"),
        ("info", {"revision": "stale"}, "edits changed"),
        ("preview", {"frame": 900}, "outside the video"),
        ("toggle", {}, "already saved"),
    ]:
        page.evaluate("([a,b])=>api(a,b).catch(showProblem)", [action, data])
        text("#status", part)
    for action, response, part in [
        (
            "info",
            {
                "status": 500,
                "json": {"detail": "Traceback secret", "message": "secret"},
            },
            "could not complete",
        ),
        ("info", {"status": 200, "body": "{"}, "incomplete response"),
        ("preview", {"status": 200, "body": "broken"}, "could not be displayed"),
        ("info", None, "lost its connection"),
    ]:
        pattern = "**/" + action

        def intercept(route, request, response=response):
            if response is None:
                route.abort()
            else:
                route.fulfill(**response)

        page.route(pattern, intercept)
        page.evaluate("a=>api(a).catch(showProblem)", action)
        text("#status", part)
        page.unroute(pattern)
    page.evaluate("() => { Promise.reject(new Error('Traceback secret')); }")
    text("#status", "Something went wrong")
    assert "secret" not in page.inner_text("body")
    page.evaluate(
        "() => { message('test'); setTimeout(()=>{throw Error('secret')},0); }"
    )
    text("#status", "Something went wrong")
    second = path.with_name("Copy.mov")
    second.write_bytes(path.read_bytes())
    app.app.state.file_picker = lambda: str(second)
    page.click("#pick")
    text("#status", "Restored local edits")
    page.wait_for_selector("#problem")
    text("#problem", "1 section needs")
    page.click("#forget")
    page.wait_for_selector("#forget", state="hidden")
    with patch("media.detect", return_value=[(0.1, 0.1, 0.25, 0.25)]):
        page.click("#pick")
        text("#status", "Scan complete. Check which faces are selected")

    def delayed_export(*args):
        time.sleep(0.8)
        raise PermissionError

    with patch.object(app, "export", delayed_export):
        page.click("#export")
        text("#heading", "Checking space")
        text("#error", "Access was denied")
        page.click("#saveEdits")
        text("#recovery", "Reopen the same video")
    assert "selected tracks" in dialogs[-1] and "amber" not in dialogs[-1]
    with patch("media.detect", return_value=[]):
        page.click("#pick")
        text("#status", "Restored local edits")
        assert page.locator("#tracks input").first.is_checked()
    page.locator("#tracks input").first.uncheck()
    page.wait_for_function("() => info?.disabled.length === 1")
    page.click("#export")
    text("#status", "Saved an unchanged copy")
    page.goto(url.split("#")[0] + "#expired")
    page.reload()
    text("#status", "session is unavailable")
    page.evaluate("message('test')")
    page.mouse.move(20, 25)
    text("#status", "session is unavailable")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
        os.environ["LOCALAPPDATA"] = folder
        path = Path(folder) / "Demo.mov"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=s=480x320:r=24:d=2",
                "-c:v",
                "libx264",
                path,
            ],
            check=True,
        )
        urls = queue.Queue()
        threading.Thread(
            target=app.main, args=(urls.put, lambda: ""), daemon=True
        ).start()
        browser = pw.chromium.launch(executable_path=os.environ["BROWSER"])
        page = browser.new_page()
        exercise(page, urls.get(timeout=10), path)
        print(browser.version, "message states passed")
        browser.close()
