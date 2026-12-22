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
LOCK = Lock()


@lru_cache(maxsize=1)
def _interpreter():
    from ai_edge_litert.interpreter import Interpreter

    runtime = Interpreter(model_content=MODEL.read_bytes(), num_threads=1)
    runtime.allocate_tensors()
    return runtime


def _overlap(a, b):
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    intersection = width * height
    union = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in (a, b)) - intersection
    return intersection / union


def _decode(raw, logits, width, height, limit):
    # One anchor per cell in the 48x48 feature map. Offsets and sizes
    # are in input pixels. The remaining 12 values are facial landmarks.
    indices = np.flatnonzero(logits >= math.log(0.45 / 0.55))
    chosen = []
    for i in indices[np.argsort(-logits[indices])]:
        dx, dy, w, h = map(float, raw[i, :4])
        if w <= 0 or h <= 0:
            continue
        row, col = divmod(int(i), SIDE // STRIDE)
        x = (col + 0.5) * STRIDE + dx
        y = (row + 0.5) * STRIDE + dy
        rect = (x - w/2, y - h/2, x + w/2, y + h/2)
        if any(_overlap(rect, other) > 0.3 for other in chosen):
            continue
        chosen.append(rect)
        if len(chosen) == limit:
            break

    results = []
    scale = max(width, height) / SIDE
    for left, top, right, bottom in chosen:
        # Undo centered letterboxing and give the forehead and chin extra room.
        pad_x, pad_y = (right - left) * 0.15, (bottom - top) * 0.25
        x0 = max(0, math.floor((left - pad_x - SIDE/2) * scale + width/2))
        y0 = max(0, math.floor((top - pad_y - SIDE/2) * scale + height/2))
        x1 = min(width, math.ceil((right + pad_x - SIDE/2) * scale + width/2))
        y1 = min(height, math.ceil((bottom + pad_y - SIDE/2) * scale + height/2))
        if x1 > x0 and y1 > y0:
            results.append([x0, y0, x1 - x0, y1 - y0])
    return results


def detect(image, limit):
    scale = max(image.size) / SIDE
    # Transform directly into the model buffer, without a full-size RGB copy.
    sample = image.transform((SIDE, SIDE), Image.Transform.AFFINE,
                             (scale, 0, (image.width - max(image.size))/2,
                              0, scale, (image.height - max(image.size))/2),
                             Image.Resampling.BILINEAR).convert("RGB")
    pixels = np.asarray(sample, dtype=np.float32) / 127.5 - 1
    with LOCK:  # ThreadingHTTPServer shares one CPU interpreter.
        runtime = _interpreter()
        runtime.set_tensor(runtime.get_input_details()[0]["index"], pixels[None])
        runtime.invoke()
        boxes, scores = [runtime.get_tensor(t["index"])[0] for t in runtime.get_output_details()]
    return _decode(boxes, scores[:, 0], *image.size, limit)
