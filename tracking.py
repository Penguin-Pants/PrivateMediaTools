"""Boxes are normalized to the upright preview. Frame indices are inclusive."""

from math import hypot

import cv2
import numpy as np

HOLD = 4
GAP = 12


def upright(frame, turns):
    return np.ascontiguousarray(np.rot90(frame.to_ndarray(format="rgb24"), turns))


def raw_box(box, turns):
    x, y, w, h = box
    for _ in range(turns % 4):
        x, y, w, h = 1 - y - h, x, h, w
    return x, y, w, h


def pad(box):
    x, y, w, h = box
    left, top = max(0, x - 0.24 * w), max(0, y - 0.38 * h)
    return left, top, min(1, x + 1.24 * w) - left, min(1, y + 1.24 * h) - top


def distance(a, b):
    x, y, w, h = a
    X, Y, W, H = b
    return hypot(
        (x + w / 2 - X - W / 2) / max(w, W), (y + h / 2 - Y - H / 2) / max(h, H)
    )


class Tracker:
    def __init__(self):
        self.tracks = []
        self.active = {}

    def add(self, i, boxes):
        self.active = {k: v for k, v in self.active.items() if i - v[0] <= GAP + 1}
        pairs = sorted(
            (distance(last, b), k, j)
            for k, (_, last) in self.active.items()
            for j, b in enumerate(boxes)
        )
        assigned = {}
        for d, k, j in pairs:
            if d <= 1.25 and j not in assigned and k not in assigned.values():
                assigned[j] = k
        for j, b in enumerate(boxes):
            if j in assigned:
                k = assigned[j]
                start, last = self.active[k]
                for n in range(start + 1, i + 1):
                    t = (n - start) / (i - start)
                    self.tracks[k][n] = pad([a + (z - a) * t for a, z in zip(last, b)])
            else:
                k = len(self.tracks)
                self.tracks.append({n: pad(b) for n in range(max(0, i - HOLD), i + 1)})
            self.active[k] = (i, b)

    def finish(self, count):
        for track in self.tracks:
            end = max(track)
            for n in range(end + 1, min(count, end + HOLD + 1)):
                track[n] = track[end]
        return self.tracks


def detect(detector, rgb):
    if max(rgb.shape[:2]) > 1280:
        scale = 1280 / max(rgb.shape[:2])
        rgb = cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    boxes = []
    for face in detector.process(rgb).detections or []:
        b = face.location_data.relative_bounding_box
        if b.width > 0 and b.height > 0:
            boxes.append((b.xmin, b.ymin, b.width, b.height))
    return boxes


def pixelate(frame, boxes, block, turns):
    # Work directly on planar samples, including padded strides and subsampled chroma.
    for plane, component in zip(frame.planes, frame.format.components):
        dtype = np.uint8 if component.bits == 8 else "<u2"
        pixels = np.ndarray(
            (plane.height, plane.width),
            dtype,
            buffer=plane,
            strides=(plane.line_size, np.dtype(dtype).itemsize),
        )
        for box in boxes:
            x, y, w, h = raw_box(box, turns)
            left, top = max(0, int(x * plane.width)), max(0, int(y * plane.height))
            right, bottom = (
                int(np.ceil((x + w) * plane.width)),
                int(np.ceil((y + h) * plane.height)),
            )
            roi = pixels[top:bottom, left:right]
            if not roi.size:
                continue
            small = cv2.resize(
                roi,
                (
                    max(1, round(w * frame.width / block)),
                    max(1, round(h * frame.height / block)),
                ),
                interpolation=cv2.INTER_AREA,
            )
            roi[:] = cv2.resize(small, roi.shape[::-1], interpolation=cv2.INTER_NEAREST)


def full_range_detector():
    from pathlib import Path

    from mediapipe.modules.face_detection.face_detection_pb2 import FaceDetectionOptions
    from mediapipe.python.solution_base import SolutionBase

    model = (
        Path(__file__).resolve().parent
        / "models/face_detection_full_range_sparse.tflite"
    )
    return SolutionBase(
        binary_graph_path="mediapipe/modules/face_detection/face_detection_full_range_cpu.binarypb",
        graph_options=FaceDetectionOptions(
            model_path=model.as_posix(), min_score_thresh=0.45
        ),
        outputs=["detections"],
    )
