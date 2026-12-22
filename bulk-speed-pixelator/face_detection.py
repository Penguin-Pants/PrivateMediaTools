"""Offline BlazeFace full-range detection on an upright preview."""
import math
from functools import lru_cache
from pathlib import Path
from threading import Lock

import numpy as np
from PIL import Image

MODEL = Path(__file__).with_name("models") / "face_detection_full_range_sparse.tflite"
SIDE = 192
STRIDE = 4
TILE_OVERLAP = SIDE // 4
FINEST = 4  # Photo pixels for each model pixel. One tile then covers 768 px.
LOCK = Lock()


@lru_cache(maxsize=1)
def _interpreter():
    from ai_edge_litert.interpreter import Interpreter

    runtime = Interpreter(model_content=MODEL.read_bytes(), num_threads=1)
    runtime.allocate_tensors()
    return runtime


def _intersection(a, b):
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return width * height


def _inside(a, b):
    return _intersection(a, b) / ((a[2] - a[0]) * (a[3] - a[1]))


def _overlap(a, b):
    intersection = _intersection(a, b)
    union = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in (a, b)) - intersection
    return intersection / union


def _starts(length):
    # Tile positions that cover the whole length. One centered tile if it fits.
    if length <= SIDE:
        return [(length - SIDE) // 2]
    steps = math.ceil((length - SIDE) / (SIDE - TILE_OVERLAP))
    return [i * (length - SIDE) // steps for i in range(steps + 1)]


def _decode(raw, logits, left, top, width, height):
    # One anchor per cell in the 48x48 feature map. Offsets and sizes
    # are in input pixels. The remaining 12 values are facial landmarks.
    for i in np.flatnonzero(logits >= math.log(0.45 / 0.55)):
        dx, dy, w, h = map(float, raw[i, :4])
        if w <= 0 or h <= 0:
            continue
        row, col = divmod(int(i), SIDE // STRIDE)
        x = left + (col + 0.5) * STRIDE + dx
        y = top + (row + 0.5) * STRIDE + dy
        rect = (x - w/2, y - h/2, x + w/2, y + h/2)
        # A tile edge inside the photo can cut a face in two.
        cut = (rect[0] < left + 2 and left > 0 or rect[1] < top + 2 and top > 0
               or rect[2] > left + SIDE - 2 and left + SIDE < width
               or rect[3] > top + SIDE - 2 and top + SIDE < height)
        yield cut, float(logits[i]), rect


def _merge(found, limit):
    # Whole faces first, then the best scores. A cut face stays only if no
    # better box covers it, so a face at a tile edge is not dropped.
    chosen = []
    for cut, _, rect in sorted(found, key=lambda f: (f[0], -f[1])):
        if any(_overlap(rect, other) > 0.3 or cut and _inside(rect, other) > 0.5
               for other in chosen):
            continue
        chosen.append(rect)
        if len(chosen) == limit:
            break
    return chosen


def _scales(longest):
    # The whole photo finds large faces. Tiles at finer scales find small ones.
    scales = [longest / SIDE]
    scale = FINEST
    while scale < longest / SIDE:
        scales.append(scale)
        scale *= 2
    return scales


def _infer(tile):
    pixels = np.asarray(tile, dtype=np.float32) / 127.5 - 1
    with LOCK:  # ThreadingHTTPServer shares one CPU interpreter.
        runtime = _interpreter()
        runtime.set_tensor(runtime.get_input_details()[0]["index"], pixels[None])
        runtime.invoke()
        boxes, scores = [runtime.get_tensor(t["index"])[0] for t in runtime.get_output_details()]
    return boxes, scores[:, 0]


def detect(image, limit):
    found = []
    for scale in _scales(max(image.size)):
        width, height = (max(1, round(n / scale)) for n in image.size)
        # resize() averages the source pixels, which keeps small and noisy faces.
        small = image.resize((width, height), Image.Resampling.BILINEAR).convert("RGB")
        for top in _starts(height):
            for left in _starts(width):
                tile = small.crop((left, top, left + SIDE, top + SIDE))  # black outside
                for cut, score, rect in _decode(*_infer(tile), left, top, width, height):
                    found.append((cut, score, tuple(v * scale for v in rect)))

    results = []
    for left, top, right, bottom in _merge(found, limit):
        # Give the forehead and chin extra room.
        pad_x, pad_y = (right - left) * 0.15, (bottom - top) * 0.25
        x0, y0 = max(0, math.floor(left - pad_x)), max(0, math.floor(top - pad_y))
        x1 = min(image.width, math.ceil(right + pad_x))
        y1 = min(image.height, math.ceil(bottom + pad_y))
        if x1 > x0 and y1 > y0:
            results.append([x0, y0, x1 - x0, y1 - y0])
    return results
