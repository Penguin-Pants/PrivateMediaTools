"""Live checks of the face panel, lanes and portraits with synthetic video only.

Run with Playwright, PYTHONPATH=. and BROWSER set, like browser_messages.py.
Pass check names to run a part, such as `python tests/browser_tracks.py layout`.
Set TRACK_SCREENSHOTS to a folder to keep screenshots.
"""

import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from playwright.sync_api import sync_playwright

import app

REFERENCE = {"width": 1366, "height": 869}
LONG = (
    "The face has been hard to see for a while and another person walked past it. "
    "Check that the box still covers the right face."
)


def make(path, *source):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", *source, path], check=True
    )


def fill(clip, faces=14, problems=33):
    """Overlapping tracks, one gap, one single frame and coverage to the last frame."""
    count = len(clip.pts)
    clip.tracks = []
    for k in range(faces):
        start = k * count // (2 * faces)
        end = count if k == faces - 1 else start + count // 2
        box = (0.02 + 0.06 * (k % 14), 0.1 + 0.2 * (k // 14 % 4), 0.055, 0.16)
        clip.tracks.append(dict.fromkeys(range(start, end), box))
    if faces > 3:
        clip.tracks[1] = dict.fromkeys((4, 5, 6, 9, 11), (0.08, 0.1, 0.055, 0.16))
        clip.tracks[2] = {count // 2: (0.14, 0.1, 0.055, 0.16)}
    reasons = list(app.REASONS)
    clip.issues = []
    for n in range(problems if faces else 0):
        covered = sorted(clip.tracks[n % faces])
        at = covered[min(3 * (n // faces), len(covered) - 1)]
        reason = reasons[n % len(reasons)]
        clip.issues.append(
            {"track": n % faces, "start": at, "end": at, "reason": reason}
        )
    clip.disabled, clip.manual, clip.corrections = set(), {}, []
    clip.possible = set()
    clip.changed()


class Editor:
    def __init__(self, browser, url, folder):
        self.browser, self.url, self.folder = browser, url, folder
        self.page, self.requests = None, []

    def open(self, name="Demo.mov", faces=14, problems=33, viewport=REFERENCE, **page):
        if self.page:
            self.page.context.close()
        self.page = self.browser.new_page(viewport=viewport, **page)
        self.page.set_default_timeout(12000)
        self.page.on("dialog", lambda d: d.accept())
        self.requests = []
        self.page.on("request", lambda r: self.requests.append(r.url))
        app.app.state.file_picker = lambda: str(self.folder / name)
        self.page.goto(self.url)
        with patch("media.detect", return_value=[]):
            app.clips.clear()
            self.page.reload()
            self.page.wait_for_function(
                "()=>document.querySelector('#pick').disabled===false"
            )
            self.page.click("#pick")
            self.page.wait_for_function("()=>info && loaded>=0")
        self.set(faces, problems)
        return self.page

    def set(self, faces=14, problems=33):
        fill(app.clips[0], faces, problems)
        self.refresh()

    def refresh(self):
        self.page.evaluate("select(0)")
        self.page.wait_for_function("()=>info && loaded>=0")

    def portraits(self, count):
        self.page.wait_for_function(
            "n=>document.querySelectorAll('.portrait img').length===n", arg=count
        )

    def shot(self, name):
        if os.environ.get("TRACK_SCREENSHOTS"):
            self.page.screenshot(
                path=Path(os.environ["TRACK_SCREENSHOTS"]) / f"{name}.png"
            )


MEASURE = """()=>{
  const box=e=>{const r=e.getBoundingClientRect();return {l:r.left,t:r.top,r:r.right,b:r.bottom}};
  const all=s=>[...document.querySelectorAll(s)];
  const root=document.documentElement;
  return {
    view:[innerWidth,innerHeight], doc:[root.scrollWidth,root.scrollHeight],
    rows:all('.face').map(box), lanes:all('.lane').map(box), times:all('.face .time').map(box),
    pairs:all('.times').filter(e=>e.closest('.face')).map(e=>[...e.children].map(box)),
    clipped:all('.face .time,.face .who,.lane b').filter(e=>e.scrollWidth>e.clientWidth+1&&e.clientWidth).length,
    spill:all('.face').filter(e=>[...e.querySelectorAll('*')].some(c=>{const a=c.getBoundingClientRect(),b=e.getBoundingClientRect();
      return !c.closest('.portrait')&&(a.right>b.right+.5||a.left<b.left-.5||a.bottom>b.bottom+.5)})).length,
    scrollers:all('body *').filter(e=>/auto|scroll/.test(getComputedStyle(e).overflowY)&&!e.closest('dialog')).length,
    fixed:Object.fromEntries(['.stage','#screen','#seek','#faces','#problem','#jump','#pick','#export','#block'].map(s=>[s,box(document.querySelector(s))])),
    heads:all('#columns div').filter(e=>e.getBoundingClientRect().top<document.querySelector('#columns').getBoundingClientRect().bottom).length,
    columns:new Set(all('.face').map(e=>Math.round(e.getBoundingClientRect().left))).size,
  }}"""


def check_layout(e, faces, fits=False):
    m = e.page.evaluate(MEASURE)
    assert len(m["rows"]) == len(m["lanes"]) == faces and len(m["times"]) == 2 * faces
    assert m["doc"][0] <= m["view"][0], ("horizontal overflow", m["doc"], m["view"])
    assert not m["clipped"] and not m["spill"] and not m["scrollers"], m
    for start, end in m["pairs"]:
        assert start["t"] == end["t"] and start["b"] == end["b"]
        assert start["r"] <= end["l"]
    for a, b in zip(m["lanes"], m["lanes"][1:]):
        assert a["b"] <= b["t"] + 0.01, "lanes overlap"
    assert m["heads"] == m["columns"], (m["heads"], m["columns"])
    if fits:
        assert m["doc"][1] <= m["view"][1], ("vertical overflow", m["doc"], m["view"])
        inside = [*m["rows"], *m["lanes"], *m["times"], *m["fixed"].values()]
        for r in inside:
            assert 0 <= r["t"] < r["b"] <= m["view"][1], r
            assert 0 <= r["l"] < r["r"] <= m["view"][0], r
    return m


def layout(e):
    page = e.open(device_scale_factor=2)
    e.portraits(14)
    m = check_layout(e, 14, fits=True)
    print("reference", m["doc"], "stage", m["fixed"][".stage"])
    page.click("#jump")
    e.shot("reference")
    clip = app.clips[0]
    with patch.dict(app.REASONS, {"Late first detection": LONG}):
        clip.disabled = {3, 8}
        e.refresh()
        page.click("#jump")
        page.wait_for_function("t=>problem.innerText.includes(t)", arg=LONG)
        page.click("#images")
        e.portraits(0)
        check_layout(e, 14, fits=True)
        e.shot("reference-long-reason-off-hidden")
        page.click("#images")
        e.portraits(14)
    # Saved edits and a finished export add controls to the toolbar.
    page.locator(".identity input").first.uncheck()
    page.wait_for_function("()=>info?.saved && loaded>=0")
    assert page.is_visible("#forget")
    check_layout(e, 14, fits=True)
    clip.status = "Exported"
    page.evaluate("poll()")
    page.wait_for_selector("#report")
    page.wait_for_function("()=>info && loaded>=0")
    check_layout(e, 14, fits=True)
    e.shot("reference-saved-exported")
    clip.status = "Ready"
    page.evaluate("poll()")
    page.wait_for_selector("#report", state="hidden")
    # The page stays dark on a light system and uses only its own fonts.
    assert page.evaluate("matchMedia('(prefers-color-scheme: light)').matches")
    assert (
        page.evaluate("getComputedStyle(document.documentElement).backgroundColor")
        == "rgb(21, 16, 25)"
    )
    assert page.evaluate(
        "document.fonts.check('700 16px Rajdhani') && document.fonts.check('14px Inter')"
    )
    # Zoom of 200% on the reference window gives half as many CSS pixels.
    for width, height in [
        (1440, 900),
        (1920, 1080),
        (1024, 768),
        (960, 869),
        (959, 869),
        (683, 434),
        (390, 844),
        (320, 640),
    ]:
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(80)
        m = check_layout(e, 14, fits=(width, height) in [(1440, 900), (1920, 1080)])
        below = m["rows"][0]["t"] > m["lanes"][-1]["b"]
        assert below == (width < 960), width
        assert width != 959 or m["columns"] > 1, m["columns"]
        e.shot(f"size-{width}x{height}")
    page.set_viewport_size(REFERENCE)
    for faces in (0, 1, 30):
        e.set(faces)
        m = check_layout(e, faces)
        e.shot(f"faces-{faces}")
    assert "sections need review" in page.inner_text("#problem")
    e.set(0)
    assert "No faces found" in page.inner_text("#tracks")
    assert not page.is_visible("#review") and not page.is_visible("#playhead")
    # A long name shortens on screen. Its full text stays in the document.
    long = "A very long holiday recording name " * 6 + ".mov"
    (e.folder / long).write_bytes((e.folder / "Demo.mov").read_bytes())
    page = e.open(long)
    check_layout(e, 14, fits=True)
    assert page.locator("#files span").inner_text() == long.replace("  ", " ")


def hours(e):
    page = e.open("Hour.mov", viewport=REFERENCE)
    m = check_layout(e, 14, fits=True)
    assert page.inner_text("#clock").endswith("/ 01:00:50.000")
    texts = page.locator(".face .time").all_inner_texts()
    assert all(len(t) == 12 for t in texts), texts
    for width in (959, 390, 320):
        page.set_viewport_size({"width": width, "height": 844})
        check_layout(e, 14)
        e.shot(f"hour-{width}")
    clip = app.clips[0]
    clip.tracks = [dict.fromkeys(range(355, 361), (0.1, 0.1, 0.2, 0.2))]
    clip.issues = []
    e.refresh()
    assert page.locator(".face .time").all_inner_texts() == [
        "00:59:10.000",
        "01:00:00.000",
    ]


def uneven(e):
    """Variable frame rate: times come from timestamps, not from a frame rate."""
    page = e.open("Uneven.mov", faces=5, problems=5)
    clip = app.clips[0]
    steps = {b - a for a, b in zip(clip.pts, clip.pts[1:])}
    assert len(steps) > 1, steps
    base = eval(page.evaluate("info.base"))  # noqa: S307 - "1/n" from our own service
    for k, track in enumerate(clip.tracks):
        for n, part in ((min(track), "start"), (max(track), "end")):
            button = page.locator(f'.time[data-track="{k}"][data-part="{part}"]')
            ms = round((clip.pts[n] - clip.pts[0]) * base * 1000)
            assert button.inner_text() == f"00:{ms // 1000:02}.{ms % 1000:03}"
            button.click()
            shown = n if part == "start" else min(n + 1, len(clip.pts) - 1)
            page.wait_for_function("n=>loaded===n", arg=shown)
            ms = round((clip.pts[shown] - clip.pts[0]) * base * 1000)
            clock = page.inner_text("#clock")
            assert clock.startswith(f"00:{ms // 1000:02}.{ms % 1000:03}"), (clock, ms)


THUMB = """()=>{const r=seek.getBoundingClientRect();return {x:r.left,y:r.top,width:r.width,height:r.height}}"""


def thumb_centre(page):
    """Find the slider thumb by its color in the rendered pixels."""
    clip = page.evaluate(THUMB)
    data = np.frombuffer(page.screenshot(clip=clip), np.uint8)
    picture = cv2.imdecode(data, cv2.IMREAD_COLOR)[:, :, ::-1].astype(int)
    found = (np.abs(picture - (0xE8, 0x2D, 0x87)).sum(2) < 12).any(0)
    xs = np.flatnonzero(found)
    return clip["x"] + (xs[0] + xs[-1] + 1) / 2 / (picture.shape[1] / clip["width"])


CENTRE = "s=>{const r=document.querySelector(s).getBoundingClientRect();return (r.left+r.right)/2}"
EDGES = "s=>[...document.querySelectorAll(s)].map(e=>{const r=e.getBoundingClientRect();return [r.left,r.right,r.top,r.bottom]})"


def lanes(e):
    page = e.open(device_scale_factor=4)
    last = page.evaluate("info.times.length-1")
    middle = last // 2
    centres = {}
    for n in (0, middle, last):
        page.evaluate("n=>show(n)", n)
        page.wait_for_function("n=>loaded===n", arg=n)
        centres[n] = thumb_centre(page)
        off = abs(centres[n] - page.evaluate(CENTRE, "#playhead i"))
        print("frame", n, "thumb to playhead", round(off, 3), "px")
        assert off <= 1, (n, off)
    step = (centres[last] - centres[0]) / last

    def x(n):
        return centres[0] + step * min(last, max(0, n))

    clip = app.clips[0]
    ranges = page.evaluate("info.trackRanges")
    assert ranges[1] == [[4, 6], [9, 9], [11, 11]]
    for k, expected in enumerate(ranges):
        bars = page.evaluate(EDGES, f'.lane[data-track="{k}"] .bar')
        assert len(bars) == len(expected)
        for (left, right, top, bottom), (a, b) in zip(bars, expected):
            width = max(3, x(b + 0.5) - x(a - 0.5))
            middle_x = (x(b + 0.5) + x(a - 0.5)) / 2
            assert abs(left - middle_x + width / 2) <= 1, (k, a, b)
            assert abs(right - middle_x - width / 2) <= 1, (k, a, b)
            for tick in page.evaluate(EDGES, f'.lane[data-track="{k}"] .doubt'):
                assert tick[2] >= bottom, "a warning covers the track color"
    assert abs(page.evaluate(EDGES, '.lane[data-track="13"] .bar')[0][1] - x(last)) <= 1
    # The slider and playhead still agree after a resize.
    page.set_viewport_size({"width": 700, "height": 900})
    assert abs(thumb_centre(page) - page.evaluate(CENTRE, "#playhead i")) <= 1
    page.set_viewport_size(REFERENCE)
    # Colors are distinct, never amber and visible on a normal and a selected lane.
    colors = page.evaluate(
        """()=>{const c=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
        return [...Array(60).keys()].map(k=>{c.fillStyle=faceColor(k);c.fillRect(0,0,1,1);return [...c.getImageData(0,0,1,1).data].slice(0,3)})}"""
    )
    assert len({tuple(c) for c in colors}) == 60
    surface, selected, warning = (
        (0x24, 0x1D, 0x29),
        (0x41, 0x23, 0x39),
        (0xF2, 0xCB, 0x75),
    )
    for c in colors:
        assert contrast(c, surface) >= 3 and contrast(c, selected) >= 3, c
        hue = cv2.cvtColor(np.uint8([[c]]), cv2.COLOR_RGB2HSV)[0, 0, 0] * 2
        assert not 20 <= hue <= 60, (c, hue)
    assert contrast(warning, surface) >= 3 and contrast(warning, selected) >= 3
    assert page.locator(".lane b").all_inner_texts() == [str(k + 1) for k in range(14)]
    # A warning without a face goes to its own strip and selects nobody.
    page.click('.who[data-track="4"]')
    clip.issues = [{"track": 99, "start": 7, "end": 8, "reason": "Scene changed"}]
    e.refresh()
    assert page.is_visible("#strip") and page.locator("#strip .doubt").count() == 1
    page.click("#jump")
    page.wait_for_function("()=>loaded===7")
    assert "Face" not in page.inner_text("#problem").split(".")[0]
    assert page.locator(".face.selected").count() == 0
    # One frame has one position. There is no division by zero.
    page = e.open("One.mov", faces=1, problems=1, device_scale_factor=4)
    assert page.evaluate("info.times.length") == 1
    assert abs(thumb_centre(page) - page.evaluate(CENTRE, "#playhead i")) <= 1
    left, right, *_ = page.evaluate(EDGES, ".lane .bar")[0]
    assert abs(right - left - 3) < 0.1
    page.click(".face .time >> nth=1")
    assert page.evaluate("frame") == 0


def luminance(c):
    v = [x / 255 for x in c]
    v = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
    return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]


def contrast(a, b):
    a, b = sorted((luminance(a), luminance(b)), reverse=True)
    return (a + 0.05) / (b + 0.05)


STATE = "()=>[frame,playing,info.revision,info.disabled.length,serial]"


def drawn_box(e):
    """The box shows while you draw it, on black, white, magenta and cream video."""
    page = e.open("Colors.mov", faces=0, device_scale_factor=2)
    page.click("#draw")
    rect = page.locator("#screen").bounding_box()
    y = rect["y"] + rect["height"] / 2
    page.mouse.move(rect["x"] + 10, rect["y"] + 10)
    page.mouse.down()
    page.mouse.move(rect["x"] + rect["width"] - 10, y)
    e.shot("drawing")
    for part in range(4):
        x = rect["x"] + rect["width"] * (part + 0.5) / 4
        shot = page.screenshot(clip={"x": x, "y": y - 12, "width": 2, "height": 24})
        column = cv2.imdecode(np.frombuffer(shot, np.uint8), 1)[:, 1, ::-1].astype(int)
        best = max(contrast(c, column[0]) for c in column)
        print("video color", column[0], "box contrast", round(best, 1))
        assert best >= 3, (part, column.tolist())
    page.mouse.up()
    page.wait_for_selector("#manual button")


def behaviour(e):
    page = e.open()
    clip = app.clips[0]
    last = len(clip.pts) - 1

    def at(n):
        page.wait_for_function("n=>loaded===n", arg=n)

    # Selection changes neither the frame, playback nor the edits.
    before = page.evaluate(STATE)
    page.click('.who[data-track="6"]')
    assert page.evaluate("document.activeElement.dataset.part") == "who"
    page.click('.lane[data-track="9"]')
    assert page.evaluate("document.activeElement.dataset.part") == "lane"
    assert page.evaluate(STATE) == before
    for kind in (".face", ".lane"):
        assert page.locator(f"{kind}.selected").count() == 1
        assert page.locator(f'{kind}.selected[data-track="9"]').count() == 1
    assert page.get_attribute('.who[data-track="9"]', "aria-pressed") == "true"
    # Both times, against the frame that the service decodes.
    for k in (1, 2, 5, 13):
        covered = sorted(clip.tracks[k])
        start, end = page.locator(f'.time[data-track="{k}"]').all()
        page.evaluate("playing=true")
        start.click()
        at(covered[0])
        assert not page.evaluate("playing")
        assert page.inner_text("#clock").startswith(start.inner_text())
        end.click()
        at(min(covered[-1] + 1, last))
        assert end.inner_text() == page.evaluate("n=>stamp(n)", covered[-1])
        name = end.get_attribute("aria-label")
        assert f"Face {k + 1} ends at {end.inner_text()}" in name
        assert ("final frame" in name) == (covered[-1] == last)
    # Every problem in turn, then back to the first one.
    issues = page.evaluate("info.issues")
    assert len(issues) == 33
    for n, issue in enumerate([*issues, issues[0]]):
        page.click("#jump")
        at(issue["start"])
        text = page.inner_text("#problem")
        assert text.startswith(f"{n % 33 + 1}/33 · Face {issue['track'] + 1} · Frame")
        assert issue["reason"] in text
        assert page.evaluate("selected") == issue["track"]
    # Toggle with the keyboard. Focus, selection, scale and times stay.
    page.click('.who[data-track="7"]')
    times = page.locator(".face .time").all_inner_texts()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Space")
    page.wait_for_function("()=>info?.disabled.includes(7) && loaded>=0")
    assert clip.disabled == {7}
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == (
        "Pixelate face 8"
    )
    assert page.locator('.face.off.selected[data-track="7"]').count() == 1
    assert "Off" in page.inner_text('.lane[data-track="7"]')
    assert "Off" in page.inner_text('.face[data-track="7"]')
    assert page.locator('.lane[data-track="7"] .doubt').count() == 0
    assert page.locator(".face .time").all_inner_texts() == times
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.dataset.part") == "who"
    assert (
        page.evaluate("getComputedStyle(document.activeElement).outlineStyle")
        == "solid"
    )
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    at(min(clip.tracks[7]))
    # Fast changes to several faces all arrive.
    page.evaluate(
        "[0,3,5].forEach(k=>document.querySelector(`.identity input[data-track='${k}']`).click())"
    )
    page.wait_for_function("()=>info?.disabled.length===4 && loaded>=0")
    assert clip.disabled == {0, 3, 5, 7}
    # A failed refresh puts the last confirmed state back.
    page.wait_for_timeout(300)
    page.route("**/toggle", lambda r: r.abort())
    page.route("**/info", lambda r: r.abort())
    page.click('.identity input[data-track="4"]')
    page.wait_for_function(
        "()=>document.querySelector('#status').innerText.includes('lost its connection')"
    )
    assert page.locator('.identity input[data-track="4"]').is_checked()
    assert page.locator(".face").count() == 14 and page.evaluate("!!info")
    page.unroute("**/toggle")
    page.unroute("**/info")
    # Undo of the selected tracked box clears it and moves focus to the nearest face.
    clip.manual = {10: [(0.4, 0.4, 0.1, 0.2)]}
    clip.disabled = set()
    clip.changed()
    e.refresh()
    page.evaluate("show(10)")
    page.wait_for_selector("#follow")
    page.fill("#endFrame", "30")
    page.click("#follow")
    page.wait_for_selector('.face[data-track="14"]')
    page.click('.who[data-track="14"]')
    page.click("#undoTrack")
    page.wait_for_function("()=>info?.tracks.length===14 && loaded>=0")
    assert page.evaluate("selected") is None
    assert page.evaluate("document.activeElement.dataset.track") == "13"
    assert page.is_visible("#manual button")
    # No remaining problems.
    clip.issues = []
    e.refresh()
    assert page.is_disabled("#jump")
    # A late answer from the first video never replaces the second one.
    held = []
    page.route("**/info", lambda r: held.append(r) if not held else r.continue_())
    page.evaluate("void select(0)")
    while not held:
        page.wait_for_timeout(20)
    app.app.state.file_picker = lambda: str(e.folder / "Other.mov")
    with patch("media.detect", return_value=[]):
        page.click("#pick")
        page.wait_for_function("()=>info?.times.length===30")
    held[0].fulfill(
        json={
            "tracks": [[0, 1]],
            "trackRanges": [[[0, 1]]],
            "times": [0, 1],
            "base": "1/30",
            "issues": [],
            "disabled": [],
            "manual": {},
            "video": "old",
        }
    )
    page.wait_for_timeout(200)
    assert page.evaluate("info.times.length") == 30
    assert page.locator(".face").count() == 0
    # Exported copies keep times and selection but lock the checkboxes.
    e.set(3, 3)
    app.clips[0].status = "Exported"
    page.evaluate("poll()")
    page.wait_for_function("()=>document.querySelector('.identity input')?.disabled")
    page.click('.who[data-track="1"]')
    page.click('.time[data-track="1"]')
    assert page.evaluate("selected") == 1


def portraits(e):
    files = {p: p.stat().st_mtime_ns for p in e.folder.rglob("*") if p.is_file()}
    running, most, lock = [], [], threading.Lock()
    original = app.Clip.portrait

    def counted(self, frames):
        with lock:
            running.append(1)
            most.append(len(running))
        try:
            time.sleep(0.05)
            return original(self, frames)
        finally:
            with lock:
                running.pop()

    with patch.object(app.Clip, "portrait", counted):
        page = e.open()
        assert page.locator(".portrait").all_inner_texts()[:14] == [
            str(k + 1) for k in range(14)
        ]
        e.portraits(14)
        assert 1 <= max(most) <= 2, max(most)
        # An edit reuses unchanged portraits.
        calls = len(most)
        page.locator(".identity input").first.uncheck()
        page.wait_for_function("()=>info?.disabled.length===1 && loaded>=0")
        e.portraits(14)
        assert len(most) == calls
        # Hidden portraits leave memory and stay hidden after refreshes.
        page.evaluate(
            "window.revoked=0;const o=URL.revokeObjectURL;URL.revokeObjectURL=u=>{revoked++;o.call(URL,u)};0"
        )
        page.click("#images")
        state = page.evaluate("[revoked,portraits.size]")
        assert state == [14, 0], state
        page.locator(".identity input").first.check()
        page.wait_for_function("()=>info?.disabled.length===0 && loaded>=0")
        e.refresh()
        page.reload()
        page.wait_for_selector(".face")
        page.wait_for_timeout(300)
        assert page.locator(".portrait img").count() == 0 and len(most) == calls
        # An answer that arrives after hiding is discarded.
        page.click("#images")
        page.wait_for_timeout(20)
        page.click("#images")
        page.wait_for_timeout(300)
        assert page.locator(".portrait img").count() == 0
        page.click("#images")
        e.portraits(14)
        # Opening another video releases the portraits at once.
        app.app.state.file_picker = lambda: time.sleep(0.5) or ""
        page.click("#pick")
        assert page.evaluate("portraits.size") == 0
        page.wait_for_function("()=>info && loaded>=0")
    # Failed images keep the number and every control.
    with patch.object(app.Clip, "portrait", side_effect=RuntimeError("secret")):
        e.set()
        page.evaluate("dropPortraits();loadPortraits()")
        page.wait_for_function("()=>portraits.size===14 && portraitRequests===0")
        assert page.locator(".portrait img").count() == 0
        assert page.locator(".who").nth(13).is_enabled()
        assert "secret" not in page.inner_text("body")
    page.route("**/crop", lambda r: r.fulfill(status=200, body="broken"))
    page.evaluate("dropPortraits();loadPortraits()")
    page.wait_for_function("()=>portraits.size===14 && portraitRequests===0")
    page.wait_for_timeout(200)
    assert page.locator(".portrait img").count() == 0
    page.unroute("**/crop")
    # The preview still hides an enabled face. The portrait shows it.
    clip = app.clips[0]
    k = 5
    n = min(clip.tracks[k]) + 1
    covered = cv2.imdecode(np.frombuffer(clip.preview(n, 32), np.uint8), 1)
    clip.disabled = set(range(14))
    plain = cv2.imdecode(np.frombuffer(clip.preview(n, 32), np.uint8), 1)
    h, w = plain.shape[:2]
    x, y, bw, bh = clip.tracks[k][n]
    area = np.s_[int(y * h) : int((y + bh) * h), int(x * w) : int((x + bw) * w)]
    assert np.abs(covered[area].astype(int) - plain[area]).mean() > 3
    # Seeking does not wait for slow portraits.
    clip.disabled = set()

    def slow(self, frames):
        time.sleep(1.5)
        return original(self, frames)

    with patch.object(app.Clip, "portrait", slow):
        e.refresh()
        page.evaluate("dropPortraits();loadPortraits()")
        page.wait_for_timeout(50)
        began = time.monotonic()
        page.evaluate("show(20)")
        page.wait_for_function("()=>loaded===20")
        waited = time.monotonic() - began
        print("seek during slow portraits", round(waited, 2), "s")
        assert waited < 1
        page.evaluate("dropPortraits();imagesHidden=true")
        time.sleep(1.6)
    # Nothing left the device and no portrait reached the disk.
    origin = app.origin + "/"
    assert all(u.startswith((origin, "blob:" + origin)) for u in e.requests)
    now = {p: p.stat().st_mtime_ns for p in e.folder.rglob("*") if p.is_file()}
    for path in set(now) - set(files):
        assert path.suffix in (".json", ".position", ".scan"), path
        assert b"\xff\xd8\xff" not in path.read_bytes()
    assert all(now[p] == t for p, t in files.items() if p.suffix == ".mov")


PLAYER = """()=>{
  const box=s=>{const r=document.querySelector(s).getBoundingClientRect();return [r.top,r.bottom]};
  const hit=document.elementFromPoint(...(r=>[r.left+r.width/2,r.top+r.height/2])(play.getBoundingClientRect()));
  return {stage:box('.stage'), play:box('#play'), seek:box('#seek'), lanes:box('#lanes'),
    reachable:play.contains(hit), high:innerHeight, scroll:scrollY};
}"""


def check_player(page, scrolled=False):
    """The controls touch the video and both are in the window."""
    m = page.evaluate(PLAYER)
    assert 0 <= m["stage"][0] and m["seek"][1] <= m["high"], m
    assert 0 <= m["play"][0] - m["stage"][1] <= 12, m
    assert m["play"][1] <= m["seek"][0] + 1 and m["seek"][1] <= m["high"], m
    assert m["reachable"], m
    assert not scrolled or m["scroll"] > 300, m
    return m


def many(e):
    """73 finds with two clear faces. The video and its controls never leave the window."""
    page = e.open(faces=73, problems=90)
    clip = app.clips[0]
    assert page.locator(".lane").count() == 73
    for width, height in ((1366, 869), (1920, 1080), (1024, 600)):
        page.set_viewport_size({"width": width, "height": height})
        page.evaluate("scrollTo(0,0)")
        m = check_player(page)
        assert m["lanes"][0] >= m["seek"][1] - 1, m
        for part in (0.3, 1):
            page.evaluate("p=>scrollTo(0,p*document.body.scrollHeight)", part)
            page.wait_for_timeout(50)
            check_player(page, scrolled=part == 1)
    page.set_viewport_size(REFERENCE)
    page.evaluate("scrollTo(0,document.body.scrollHeight)")
    e.shot("many-scrolled")
    page.click("#play")
    page.wait_for_function("()=>loaded>=3")
    page.click("#play")
    assert page.evaluate("scrollY") > 300

    # Only the clear faces are in the list at first.
    clip.possible = set(range(2, 73))
    clip.changed()
    page.evaluate("scrollTo(0,0)")
    e.refresh()
    shown = ".face:visible"
    assert page.locator(shown).count() == 2
    assert page.locator(".lane").count() == 2
    assert page.inner_text("#faces") == "2"
    assert "Possible faces (71)" in page.inner_text("#possible")
    assert {r["track"] for r in page.evaluate("info.issues")} == {0, 1}
    assert page.evaluate("document.documentElement.scrollHeight <= innerHeight")
    page.wait_for_function("()=>portraits.has(0) && portraits.has(1) && portraitRequests===0")
    e.shot("many-closed")

    def disabled(n):
        page.wait_for_function(
            "n=>info?.disabled.length===n && loaded>=0 && !busy", arg=n
        )
        assert len(clip.disabled) == n

    # One checkbox for all possible faces, then all faces.
    assert page.is_checked("#coverPossible") and page.is_disabled("#allFaces")
    page.click("#coverPossible")
    disabled(71)
    assert clip.disabled == clip.possible
    page.click("#noFaces")
    disabled(73)
    assert page.is_disabled("#noFaces") and not clip.has_edits()
    page.click("#allFaces")
    disabled(0)
    page.click("#showPossible")
    assert page.locator(shown).count() == 73
    assert page.locator(".lane").count() == 73
    page.wait_for_function("()=>portraits.size>2")
    page.click('.identity input[data-track="5"]')
    disabled(1)
    assert page.evaluate("coverPossible.indeterminate")
    page.evaluate("scrollTo(0,document.body.scrollHeight)")
    check_player(page, scrolled=True)
    e.shot("many-open")
    page.click('.who[data-track="72"]')
    page.click("#showPossible")
    assert page.evaluate("selected") is None
    assert page.locator(shown).count() == 2
    # Fast clicks arrive in order.
    page.evaluate("noFaces.click();allFaces.disabled=false;allFaces.click()")
    disabled(0)
    # The export question counts the possible faces that stay visible.
    page.click("#coverPossible")
    disabled(71)
    page.evaluate("window.asked=[];window.confirm=t=>{asked.push(t);return false};0")
    page.click("#export")
    assert "71 possible faces stay visible. Only" in page.evaluate("asked[0]")
    page.click("#noFaces")
    disabled(73)
    page.click("#export")
    assert "71 possible faces stay visible. No faces" in page.evaluate("asked[1]")
    page.click("#allFaces")
    disabled(0)
    page.click("#export")
    assert "possible" not in page.evaluate("asked[2]")
    # Without a clear face, the page says where to look.
    clip.possible = set(range(73))
    clip.changed()
    e.refresh()
    assert "No clear faces found" in page.inner_text("#tracks")
    # An exported copy locks these controls too.
    clip.possible = set(range(2, 73))
    clip.status = "Exported"
    page.evaluate("poll()")
    page.wait_for_function("()=>document.querySelector('#coverPossible')?.disabled")
    assert page.is_disabled("#noFaces") and page.is_disabled("#allFaces")
    assert page.is_enabled("#showPossible")


FRAMES = """()=>{
  const c=document.querySelector('#screen').getBoundingClientRect();
  return [...document.querySelectorAll('#frames div')].filter(e=>e.offsetWidth).map(e=>{
    const r=e.getBoundingClientRect(), s=getComputedStyle(e);
    return {k:+e.dataset.track, text:e.innerText, line:s.borderTopStyle, wide:s.borderTopWidth,
      color:s.borderTopColor, lane:getComputedStyle(document.querySelector(`.lane[data-track="${e.dataset.track}"] .bar`)).borderTopColor,
      place:[(r.left-c.left)/c.width,(r.top-c.top)/c.height,r.width/c.width,r.height/c.height]};
  }).sort((a,b)=>a.k-b.k);
}"""


def frames(e):
    """Each listed face has a frame at its box, in its color and with its number."""
    page = e.open(faces=14, problems=0)
    clip = app.clips[0]
    clip.possible, clip.disabled = {12, 13}, {7, 12, 13}
    clip.changed()
    e.refresh()
    at = len(clip.pts) // 2 - 1

    def check(possible=False):
        found = page.evaluate(FRAMES)
        expected = [
            k
            for k, t in enumerate(clip.tracks)
            if page.evaluate("loaded") in t and (possible or k not in clip.possible)
        ]
        assert [f["k"] for f in found] == expected and expected, (found, expected)
        for f in found:
            box = clip.tracks[f["k"]][page.evaluate("loaded")]
            assert np.allclose(f["place"], box, atol=0.004), (f, box)
            assert f["text"] == str(f["k"] + 1) and f["color"] == f["lane"], f
            assert (f["line"] == "dashed") == (f["k"] in clip.disabled), f
        return found

    page.evaluate("n=>show(n)", at)
    page.wait_for_function("n=>loaded===n", arg=at)
    check()
    page.click("#showPossible")
    page.evaluate("n=>show(n)", at + 20)
    page.wait_for_function("n=>loaded===n", arg=at + 20)
    assert {7, 12} <= {f["k"] for f in check(possible=True)}
    e.shot("frames")
    page.click('.who[data-track="9"]')
    assert [f["k"] for f in check(True) if f["wide"] == "4px"] == [9]
    for width, height in ((1920, 1080), (960, 869), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(100)
        check(True)
    page.set_viewport_size(REFERENCE)
    page.click('.identity input[data-track="9"]')
    page.wait_for_function("()=>info?.disabled.length===4 && loaded>=0 && !busy")
    page.wait_for_timeout(200)
    check(True)
    # A frame never stops the drawing of a box.
    page.click("#draw")
    r = page.locator("#screen").bounding_box()
    page.mouse.move(r["x"] + r["width"] * 0.3, r["y"] + r["height"] * 0.15)
    page.mouse.down()
    page.mouse.move(r["x"] + r["width"] * 0.6, r["y"] + r["height"] * 0.5)
    page.mouse.up()
    page.wait_for_selector("#manual button")
    # The choice to hide them stays after a refresh.
    page.click("#hideFrames")
    assert not page.evaluate(FRAMES)
    page.reload()
    page.wait_for_function("()=>typeof info!=='undefined' && info && loaded>=0")
    assert not page.evaluate(FRAMES)
    assert page.inner_text("#hideFrames") == "Show frames"
    page.click("#hideFrames")
    page.wait_for_timeout(100)
    check()
    page.set_viewport_size({"width": 960, "height": 869})
    page.evaluate("show(frame)")
    page.wait_for_selector("#follow")
    tools = page.evaluate(
        "[...document.querySelectorAll('.tools button')].filter(b=>b.offsetWidth).map(b=>{const r=b.getBoundingClientRect(),p=b.closest('.card').getBoundingClientRect();return r.left>=p.left&&r.right<=p.right})"
    )
    assert all(tools), tools


def split(e):
    """Stop a face at the shown frame, cover the rest again and undo."""
    page = e.open(faces=3, problems=0)
    clip = app.clips[0]
    clip.tracks = [
        dict.fromkeys(range(240), (0.1, 0.2, 0.1, 0.3)),
        dict.fromkeys(range(150, 240), (0.6, 0.2, 0.1, 0.3)),
    ]
    clip.changed()
    e.refresh()

    def go(n):
        page.evaluate("n=>show(n)", n)
        page.wait_for_function("n=>loaded===n", arg=n)

    def button(text, disabled=False):
        page.wait_for_function(
            "([t,d])=>{const b=document.querySelector('#split');"
            "return b.textContent===t&&b.disabled===d}",
            arg=[text, disabled],
        )

    go(0)
    button("Stop face here", disabled=True)
    # One pixelated face in the picture needs no selection, two faces do.
    go(100)
    button("Stop Face 1 here")
    go(200)
    button("Stop face here", disabled=True)
    size = page.locator("#screen").bounding_box()
    for x, name in ((0.65, "Face 2"), (0.15, "Face 1")):
        place = {"x": x * size["width"], "y": 0.3 * size["height"]}
        page.click("#screen", position=place)
        button(f"Stop {name} here")
    e.shot("split-before")
    page.click("#split")
    page.wait_for_function("()=>info?.tracks.length===3 && loaded===200")
    assert clip.disabled == {2} and len(clip.boxes(199)) == 2
    assert clip.boxes(200) == [clip.tracks[1][200]]
    assert "The rest is Face 3" in page.inner_text("#status")
    assert page.evaluate("document.activeElement.dataset.track") == "0"
    # A second click must not stop a different face.
    button("Stop face here", disabled=True)
    e.shot("split-after")
    page.click('.who[data-track="2"]')
    go(220)
    button("Start Face 3 here")
    page.click("#split")
    page.wait_for_function("()=>info?.tracks.length===4 && loaded===220")
    assert clip.disabled == {2} and len(clip.boxes(220)) == 2
    for count in (3, 2):
        assert page.inner_text("#undoTrack") == "Undo stop or start"
        page.click("#undoTrack")
        page.wait_for_function("n=>info?.tracks.length===n && loaded>=0", arg=count)
    assert not clip.disabled and len(clip.tracks[0]) == 240
    for width, height in ((1366, 869), (960, 869), (390, 844), (320, 640)):
        page.set_viewport_size({"width": width, "height": height})
        page.click('.who[data-track="0"]')
        m = page.evaluate(MEASURE)
        assert m["doc"][0] <= width, (width, m["doc"])


CHECKS = {
    "split": split,
    "layout": layout,
    "hours": hours,
    "uneven": uneven,
    "lanes": lanes,
    "drawn_box": drawn_box,
    "behaviour": behaviour,
    "portraits": portraits,
    "many": many,
    "frames": frames,
}

if __name__ == "__main__":
    names = sys.argv[1:] or list(CHECKS)
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
        os.environ["LOCALAPPDATA"] = folder
        root = Path(folder)
        encode = ("-c:v", "libx264", "-pix_fmt", "yuv420p")
        make(root / "Demo.mov", "testsrc2=s=640x360:r=30:d=8", *encode)
        # A large video, because the preview is shown smaller than its real size.
        stripes = "".join(
            f",drawbox=x={n}*iw/4:w=iw/4:h=ih:t=fill:c={c}"
            for n, c in enumerate(("black", "white", "0xE82D87", "0xFFF0DD"))
        )
        make(root / "Colors.mov", "color=s=3840x2160:r=10:d=0.5" + stripes, *encode)
        make(root / "Other.mov", "testsrc2=s=320x180:r=30:d=1", *encode)
        make(root / "One.mov", "testsrc2=s=320x180:r=30", "-frames:v", "1", *encode)
        make(root / "Hour.mov", "testsrc2=s=160x90:r=1/10:d=3660", *encode)
        uneven_times = (
            "testsrc2=s=320x180:r=30:d=2,setpts='if(lt(N,30),N,2.5*N-45)/30/TB'"
        )
        make(root / "Uneven.mov", uneven_times, "-fps_mode", "vfr", *encode)
        urls = queue.Queue()
        threading.Thread(
            target=app.main, args=(urls.put, lambda: ""), daemon=True
        ).start()
        browser = pw.chromium.launch(executable_path=os.environ["BROWSER"])
        editor = Editor(browser, urls.get(timeout=10), root)
        for name in names:
            CHECKS[name](editor)
            print(browser.version, name, "passed", flush=True)
        browser.close()
