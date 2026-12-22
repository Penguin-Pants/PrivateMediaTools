"""Synthetic test files. No real person is in them.

Run: python tests/make_fixtures.py <folder>
"""
import json
import sys
from fractions import Fraction
from pathlib import Path

import av
import numpy
from PIL import Image, ImageDraw


def portrait(size=260):
    """A drawn face. The real detectors find it. The same drawing is in the tests of Bulk Speed Pixelator."""
    im = Image.new("RGB", (320, 260), "#9ac1d1")
    d = ImageDraw.Draw(im)
    d.ellipse((75, 15, 245, 243), "#62403a")
    d.ellipse((84, 35, 236, 240), "#f4bd90")
    for x in (128, 192):
        d.arc((x-20, 86, x+20, 102), 180, 360, "#532c22", 4)
        d.ellipse((x-16, 100, x+16, 116), "white")
        d.ellipse((x-8, 100, x+8, 116), "#392928")
        d.ellipse((x-5, 102, x-1, 106), "white")
    d.line((160, 120, 151, 154, 165, 155), "#b77658", 3)
    d.arc((125, 155, 195, 198), 10, 170, "#812f31", 6)
    return im.resize((size * 320 // 260, size), Image.Resampling.LANCZOS)


def scene(faces, size=(1600, 1200)):
    """A wall with drawn faces. faces: (left, top, height) of each portrait."""
    im = Image.new("RGB", size, "#9ac1d1")
    for left, top, height in faces:
        im.paste(portrait(height), (left, top))
    return im


def mosaic(im, box, blocks=8):
    left, top, right, bottom = box
    part = im.crop(box)
    small = part.resize((blocks, max(1, round(blocks * part.height / part.width))), Image.Resampling.BOX)
    im.paste(small.resize(part.size, Image.Resampling.NEAREST), (left, top))
    return im


def video(path, pictures, rate=30):
    with av.open(str(path), "w", format="mp4") as out:
        stream = out.add_stream("libx264", rate=rate, options={"crf": "16", "g": "30"})
        stream.width, stream.height, stream.pix_fmt = *pictures[0].size, "yuv420p"
        for n, im in enumerate(pictures):
            frame = av.VideoFrame.from_ndarray(numpy.asarray(im), format="rgb24")
            frame.pts, frame.time_base = n, Fraction(1, rate)
            out.mux(stream.encode(frame))
        out.mux(stream.encode())


def make_job(folder):
    """A job with one file of each kind. Returns the items by id."""
    folder = Path(folder)
    for name in ("originals", "edited", "covered"):
        (folder / name).mkdir(parents=True, exist_ok=True)
    left, right = (200, 300, 420), (900, 380, 300)
    full = scene([left, right])
    full.save(folder / "originals/IMG_1.jpg", quality=92)
    first = mosaic(full.copy(), (260, 300, 640, 720))
    first.save(folder / "covered/IMG_1.jpg", quality=92)
    scene([]).save(folder / "originals/IMG_2.png")
    full.save(folder / "originals/IMG_3.jpg", quality=92)
    small = (1280, 720)
    plain, seen = scene([], small), scene([(500, 200, 300)], small)
    video(folder / "originals/IMG_4.mov", [seen] * 90)
    video(folder / "covered/IMG_4.mov", [plain] * 30 + [seen] * 30 + [plain] * 30)
    (folder / "originals/IMG_5.jpg").write_bytes(b"\xff\xd8\xff broken")

    def item(key, kind, name, status, boxes=None):
        return {"id": key, "kind": kind, "original": None, "made_from": None, "current": f"originals/{name}",
                "covered": f"covered/{name}" if status == "covered" else None, "selected": True, "status": status,
                "boxes": boxes, "later": 7}

    box = {"x": 260, "y": 300, "w": 380, "h": 420, "n": 8, "shape": "rect"}
    items = [item("one", "photo", "IMG_1.jpg", "covered", [box]), item("two", "photo", "IMG_2.png", "clear", []),
             item("three", "photo", "IMG_3.jpg", "new"), item("four", "video", "IMG_4.mov", "covered"),
             item("five", "photo", "IMG_5.jpg", "clear", [])]
    (folder / "job.json").write_text(json.dumps({
        "format": "private-media-tools-job", "version": 1, "name": "Garden party", "created": "2026-12-22T12:00:00Z",
        "state": "ready", "items": items, "problems": []}), encoding="utf-8")
    return {i["id"]: i for i in items}


if __name__ == "__main__":
    make_job(sys.argv[1])
