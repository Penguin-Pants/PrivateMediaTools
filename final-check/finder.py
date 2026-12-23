"""Find faces in a finished picture. Offline, on the CPU.

CenterFace is the main detector. Neither face cover tool uses it, so it does not repeat their misses.
YuNet runs too, because each model finds some faces that the other one misses.
"""
import math
from functools import lru_cache
from pathlib import Path

import cv2
import numpy

MODELS = Path(__file__).with_name("models")
SIDES = (1920, 640)  # small faces need the large size, very large faces need the small one
CENTER_SCORE, YUNET_SCORE = 0.35, 0.6  # low limits: an extra picture to look at is better than a missed face
# Measured on 861 test faces: at most 0.77 for a visible face, 0.98 for a typical mosaic of 12 blocks.
MOSAIC = 0.78
MIN_CHECK = 8  # pixels: a smaller area has too few blocks to measure


def load(name):
    # Load from memory. OpenCV cannot open every Windows path by name.
    return numpy.fromfile(MODELS / name, numpy.uint8)


@lru_cache(maxsize=1)
def centerface():
    return cv2.dnn.readNetFromONNX(load("centerface.onnx"))


@lru_cache(maxsize=1)
def yunet():
    return cv2.FaceDetectorYN.create("onnx", load("face_detection_yunet_2023mar.onnx"), numpy.empty(0, numpy.uint8),
                                     (320, 320), YUNET_SCORE, 0.3)


def shrink(rgb, side):
    scale = side / max(rgb.shape[:2])
    return rgb if scale >= 1 else cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)


def center_faces(rgb):
    """Yield (score, x, y, w, h). Positions are parts of the picture, from 0 to 1."""
    height, width = rgb.shape[:2]
    full = cv2.copyMakeBorder(rgb, 0, -height % 32, 0, -width % 32, cv2.BORDER_CONSTANT)
    net = centerface()
    net.setInput(cv2.dnn.blobFromImage(full))
    heat, scale, offset = net.forward(["537", "538", "539"])
    for row, col in zip(*numpy.where(heat[0, 0] > CENTER_SCORE)):
        h, w = (float(v) for v in numpy.exp(scale[0, :, row, col]) * 4)
        y, x = (float(v) for v in (numpy.array([row, col]) + offset[0, :, row, col] + 0.5) * 4)
        yield float(heat[0, 0, row, col]), (x - w / 2) / width, (y - h / 2) / height, w / width, h / height


def yunet_faces(rgb):
    height, width = rgb.shape[:2]
    detector = yunet()
    detector.setInputSize((width, height))
    _, faces = detector.detect(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    for face in [] if faces is None else faces.tolist():
        yield face[14], face[0] / width, face[1] / height, face[2] / width, face[3] / height


def same(a, b, least=0.4):
    """The models frame a face differently, so one box inside the other is the same face."""
    width = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    height = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return width > 0 and height > 0 and width * height > least * min(a[2] * a[3], b[2] * b[3])


def clip(box):
    x, y, w, h = box
    left, top, right, bottom = max(0.0, x), max(0.0, y), min(1.0, x + w), min(1.0, y + h)
    return (left, top, right - left, bottom - top) if right > left and bottom > top else None


def find(rgb):
    """Return the boxes of all faces, as (x, y, w, h) parts of the picture."""
    found = []
    for side in SIDES if max(rgb.shape[:2]) > SIDES[-1] else SIDES[:1]:
        small = numpy.ascontiguousarray(shrink(rgb, side))
        found += [*center_faces(small), *yunet_faces(small)]
    boxes = []
    for _, *box in sorted(found, reverse=True):
        box = clip(box)
        if box and not any(same(box, other) for other in boxes):
            boxes.append(box)
    return boxes


def step_share(gray):
    """Return how much of the horizontal change is in one quarter of the columns."""
    steps = numpy.sort((numpy.diff(gray, axis=1) ** 2).sum(axis=0))[::-1]
    return float(steps[:max(1, len(steps) // 4)].sum() / (steps.sum() + 1e-6))


def is_covered(rgb, box):
    """Return True if the middle of the box shows a mosaic.

    In a mosaic, the changes are at the edges of the blocks. In a face, also a blurred one, they are everywhere.
    In doubt the answer is False, so that the face shows as visible.
    """
    height, width = rgb.shape[:2]
    x, y, w, h = box
    part = rgb[max(0, int((y + 0.2 * h) * height)):int((y + 0.8 * h) * height),
               max(0, int((x + 0.2 * w) * width)):int((x + 0.8 * w) * width)]
    if min(part.shape[:2]) < MIN_CHECK:
        return False
    gray = part.astype(numpy.float32).mean(axis=2)
    return min(step_share(gray), step_share(gray.T)) > MOSAIC
