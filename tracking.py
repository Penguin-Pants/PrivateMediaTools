"""Boxes are normalized to the upright preview. Frame indices are inclusive."""

from collections import deque
from dataclasses import dataclass
from math import hypot

import cv2
import numpy as np

HOLD = 4
GAP_SECONDS = 2.0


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


def tracking_image(rgb):
    scale = min(1.0, 720 / max(rgb.shape[:2]))
    if scale < 1:
        rgb = cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)


def region(gray, box):
    height, width = gray.shape
    x, y, w, h = box
    return (
        max(0, round(x * width)),
        max(0, round(y * height)),
        min(width, round((x + w) * width)),
        min(height, round((y + h) * height)),
    )


def follow(previous, current, box):
    """Estimate translation and zoom from features that survive a round trip."""
    x0, y0, x1, y1 = region(previous, box)
    if min(x1 - x0, y1 - y0) < 6:
        return None
    corners = cv2.goodFeaturesToTrack(previous[y0:y1, x0:x1], 40, 0.015, 3)
    if corners is None or len(corners) < 4:
        return None
    corners += np.float32([x0, y0])
    moved, ok, err = cv2.calcOpticalFlowPyrLK(
        previous, current, corners, None, maxLevel=3
    )
    back, valid, _ = cv2.calcOpticalFlowPyrLK(
        current, previous, moved, None, maxLevel=3
    )
    good = (ok & valid).ravel().astype(bool) & (err.ravel() < 28)
    good &= np.linalg.norm((back - corners).reshape(-1, 2), axis=1) < 1.5
    if good.sum() < max(4, len(corners) * 0.4):
        return None
    matrix, inliers = cv2.estimateAffinePartial2D(
        corners[good], moved[good], ransacReprojThreshold=2
    )
    if matrix is None or inliers.sum() < max(4, good.sum() * 0.6):
        return None
    scale = hypot(matrix[0, 0], matrix[1, 0])
    if not 0.82 <= scale <= 1.22:
        return None
    x, y, w, h = box
    height, width = current.shape
    cx, cy = matrix @ [(x + w / 2) * width, (y + h / 2) * height, 1]
    result = (
        cx / width - w * scale / 2,
        cy / height - h * scale / 2,
        w * scale,
        h * scale,
    )
    if not (0 <= cx < width and 0 <= cy < height) or distance(box, result) > 1:
        return None
    return result


def match_patch(previous, current, box):
    """Try local template matching when too few corners survive optical flow."""
    x0, y0, x1, y1 = region(previous, box)
    w, h = x1 - x0, y1 - y0
    if min(w, h) < 6:
        return None
    patch = previous[y0:y1, x0:x1]
    if patch.std() < 6:
        return None
    left, top = max(0, x0 - w), max(0, y0 - h)
    area = current[top : y1 + h, left : x1 + w]
    scores = cv2.matchTemplate(area, patch, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    if score < 0.8:
        return None
    return (
        box[0] + (x + left - x0) / current.shape[1],
        box[1] + (y + top - y0) / current.shape[0],
        *box[2:],
    )


@dataclass
class Active:
    box: tuple
    confirmed: int
    time: float
    anchor: tuple


class Tracker:
    def __init__(self):
        self.tracks = []
        self.active = {}
        self.history = deque(maxlen=96)
        self.scene_start = 0
        self.times = {}

    def _start(self, i, box, now):
        k = len(self.tracks)
        track = {i: pad(box)}
        # Walk back from a late first detection without retaining the whole video.
        last = box
        if self.history:
            current = self.history[-1][2]
            for n, _, previous in reversed(list(self.history)[:-1]):
                last = follow(current, previous, last) or match_patch(
                    current, previous, last
                )
                if last is None:
                    break
                track[n] = pad(last)
                current = previous
        first = min(track)
        for n in range(max(self.scene_start, first - HOLD), first):
            track[n] = track[first]
        self.tracks.append(dict(sorted(track.items())))
        self.active[k] = Active(box, i, now, box)

    def add(self, i, boxes, gray=None, seconds=None):
        now = seconds if seconds is not None else i / 30
        previous = self.history[-1][2] if self.history else None
        if previous is not None and (
            gray is None
            or previous.shape != gray.shape
            or cv2.mean(cv2.absdiff(previous, gray))[0] > 60
        ):
            self.history.clear()
            self.active.clear()
            self.scene_start = i
        if gray is not None:
            self.history.append((i, now, gray))
            while self.history and now - self.history[0][1] > GAP_SECONDS:
                self.history.popleft()
        # A VFR frame can occupy most of the gap. Weight interpolation by PTS.
        self.times[i] = now
        while self.times and now - self.times[next(iter(self.times))] > GAP_SECONDS:
            del self.times[next(iter(self.times))]
        predictions = {}
        for k, state in list(self.active.items()):
            if now - state.time > GAP_SECONDS:
                del self.active[k]
                continue
            # After an occlusion use the last reliable image, never seed from
            # whatever temporarily covered the face.
            reference = next(
                (
                    image
                    for n, _, image in reversed(self.history)
                    if n == state.confirmed
                ),
                None,
            )
            if reference is not None:
                prediction = follow(reference, gray, state.box) or match_patch(
                    reference, gray, state.box
                )
                if prediction and 0.5 <= prediction[2] / state.anchor[2] <= 2.5:
                    predictions[k] = prediction

        pairs = sorted(
            (distance(predictions.get(k, state.box), b), k, j)
            for k, state in self.active.items()
            for j, b in enumerate(boxes)
        )
        assigned = {}
        for d, k, j in pairs:
            if d <= 1.25 and j not in assigned.values() and k not in assigned:
                assigned[k] = j
        for k, state in self.active.items():
            track = self.tracks[k]
            if k in assigned or k in predictions:
                box = boxes[assigned[k]] if k in assigned else predictions[k]
                # Replace tentative holds with interpolation on reacquisition.
                for n in range(state.confirmed + 1, i):
                    t = (
                        (self.times[n] - state.time) / (now - state.time)
                        if n in self.times and now > state.time
                        else (n - state.confirmed) / (i - state.confirmed)
                    )
                    track[n] = pad([a + (b - a) * t for a, b in zip(state.box, box)])
                self.active[k] = Active(
                    box, i, now, box if k in assigned else state.anchor
                )
                track[i] = pad(box)
            else:
                track[i] = pad(state.box)
        for j, box in enumerate(boxes):
            if j not in assigned.values():
                self._start(i, box, now)

    def finish(self, count):
        for k in self.active:
            track = self.tracks[k]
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
