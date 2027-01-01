"""Boxes are normalized to the upright preview. Frame indices are inclusive."""

from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from math import hypot
from pathlib import Path
from threading import Lock

import cv2
import numpy as np

HOLD = 4
GAP_SECONDS = 2.0
ALIKE = 0.5  # Least likeness to the last sighting. Walls stay below it.
FAR = 0.5  # Distance from the background, in box sizes, that only a head moves.
SAME = 5.0  # Most gray change of a background above that of the whole picture.
LEFT_SECONDS = 1.0  # A box that lies still on the background for this long ends.
MODELS = Path(__file__).resolve().parent / "models"
SCAN_SIDE = 1920  # Longest side for detection. Finds faces from about 40 px in 4K.
small_face_lock = Lock()  # The scan queue and an open video share one detector.
# A clear face reaches these scores in at least one frame, also when it is small, blurred
# or in red light. Bricks, balls, clothes and the back of a head stay below them.
CLEAR_SMALL, CLEAR_LARGE = 0.8, 0.85
BLOCKS = 12  # Most blocks along a padded box. About 8 then cross the face itself.


def upright(frame, turns, longest=None):
    size = {}
    if longest and longest < max(frame.width, frame.height):
        # Scale while converting. A full 4K RGB copy costs more than the scaling.
        scale = longest / max(frame.width, frame.height)
        size = {
            "width": max(1, round(frame.width * scale)),
            "height": max(1, round(frame.height * scale)),
        }
    return np.ascontiguousarray(
        np.rot90(frame.to_ndarray(format="rgb24", **size), turns)
    )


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


def appearance(gray, box, side=8):
    if gray is None:
        return None
    lft, top, right, bottom = region(gray, box)
    if min(right - lft, bottom - top) < 6:
        return None
    return cv2.resize(
        gray[top:bottom, lft:right], (side, side), interpolation=cv2.INTER_AREA
    ).astype(np.float32)


def likeness(a, b):
    """Compare two appearances without their brightness, from -1 to 1."""
    a, b = a - a.mean(), b - b.mean()
    size = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float((a * b).sum()) / size if size else 0.0


def background(previous, current, boxes):
    """Estimate how the picture outside the boxes moves, for example with the camera."""
    mask = np.full(previous.shape, 255, np.uint8)
    for box in boxes:
        lft, top, right, bottom = region(previous, pad(box))
        mask[top:bottom, lft:right] = 0
    corners = cv2.goodFeaturesToTrack(previous, 200, 0.01, 12, mask=mask)
    if corners is None:
        return None
    moved, ok, _ = cv2.calcOpticalFlowPyrLK(previous, current, corners, None)
    good = ok.ravel().astype(bool)
    if good.sum() < 8:
        return None
    return cv2.estimateAffinePartial2D(corners[good], moved[good])[0]


def unchanged(previous, current, motion, box):
    """Tell if the picture under a box only moves with the background."""
    lft, top, right, bottom = region(current, box)
    if min(right - lft, bottom - top) < 6:
        return False
    size = current.shape[1], current.shape[0]
    was = cv2.warpAffine(previous, motion, size, borderMode=cv2.BORDER_REPLICATE)
    change = cv2.absdiff(was, current)
    # Grain and camera shake change the whole picture, so they raise the limit.
    return change[top:bottom, lft:right].mean() < SAME + change.mean()


def overlap(a, b):
    x, y, w, h = a
    u, v, s, t = b
    area = max(0, min(x + w, u + s) - max(x, u)) * max(0, min(y + h, v + t) - max(y, v))
    return area / (w * h + s * t - area)


def assign(costs):
    """Rectangular Hungarian assignment. Each row has an unmatched column."""
    if not costs:
        return {}
    n, m = len(costs), len(costs[0])
    rows = [row + [1.65] * n for row in costs]
    u, v = [0.0] * (n + 1), [0.0] * (m + n + 1)
    owner = [0] * len(v)
    parent = [0] * len(v)
    for i in range(1, n + 1):
        owner[0] = i
        j = 0
        used = set()
        slack = [float("inf")] * len(v)
        while owner[j]:
            used.add(j)
            r = owner[j]
            for k, value in enumerate(rows[r - 1], 1):
                if k not in used and value - u[r] - v[k] < slack[k]:
                    slack[k] = value - u[r] - v[k]
                    parent[k] = j
            delta, next_j = min(
                (slack[k], k) for k in range(1, len(v)) if k not in used
            )
            for k in range(len(v)):
                if k in used:
                    u[owner[k]] += delta
                    v[k] -= delta
                else:
                    slack[k] -= delta
            j = next_j
        while j:
            owner[j] = owner[parent[j]]
            j = parent[j]
    return {owner[j] - 1: j - 1 for j in range(1, m + 1) if owner[j]}


@dataclass
class Active:
    box: tuple
    confirmed: int
    time: float
    anchor: tuple
    detected: float
    look: np.ndarray | None
    velocity: tuple = (0.0, 0.0)
    face: np.ndarray | None = None  # A finer look at the last sighting.
    place: tuple = (0.0, 0.0)  # Movement against the background, in box sizes.
    far: float = 0.0  # Largest distance of place from its start.
    strange: float | None = None  # Since when the box does not look like the face.
    still: tuple | None = None  # Time and place where it came to rest since then.


class Tracker:
    def __init__(self, leave=True):
        self.leave = leave  # End a box that stays on the background.
        self.tracks = []
        self.active = {}
        self.history = deque(maxlen=96)
        self.scene_start = 0
        self.times = {}
        self.issues = []
        self.latest = {}
        self.clear = set()  # Tracks with at least one clear look at a face.
        self.possible = set()

    def warn(self, k, start, end, reason, evidence):
        last = self.latest.get((k, reason))
        if last and last["end"] + 1 >= start:
            last["end"] = max(last["end"], end)
            return
        issue = {
            "track": k,
            "start": start,
            "end": end,
            "reason": reason,
            "evidence": evidence,
        }
        self.latest[k, reason] = issue
        self.issues.append(issue)

    def _start(self, i, box, now, clear=True):
        k = len(self.tracks)
        if clear:
            self.clear.add(k)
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
        if min(track) < i:
            self.warn(k, min(track), i - 1, "Late first detection", "backward estimate")
        self.active[k] = Active(
            box,
            i,
            now,
            box,
            now,
            appearance(self.history[-1][2] if self.history else None, box),
            face=appearance(self.history[-1][2] if self.history else None, box, 24),
        )

    def _left(self, state, old, followed, motion, now, previous, gray):
        """Tell if the face is gone and its box only follows the background."""
        look = appearance(gray, state.box, 24)
        if state.face is None or look is None:
            return False
        # Without the movement of the background there is no proof. Keep the box.
        if motion is None or likeness(state.face, look) >= ALIKE:
            state.strange = state.still = None
            return False
        if state.strange is None:
            state.strange = now
            state.place, state.far = (0.0, 0.0), 0.0
            state.still = now, state.place
        if not followed and not unchanged(previous, gray, motion, state.box):
            # Something moves under the held box. The hold time applies.
            state.still = now, state.place
        elif followed:
            height, width = gray.shape
            x, y, w, h = old
            X, Y, W, H = state.box
            cx, cy = motion @ [(x + w / 2) * width, (y + h / 2) * height, 1]
            state.place = (
                state.place[0] + (X + W / 2 - cx / width) / W,
                state.place[1] + (Y + H / 2 - cy / height) / H,
            )
            state.far = max(state.far, hypot(*state.place))
            (x, y), (X, Y) = state.place, state.still[1]
            if hypot(x - X, y - Y) > 0.25:
                state.still = now, state.place
        # A head that turned away still moves against the background. Keep its box.
        return now - state.still[0] >= LEFT_SECONDS or (
            now - state.strange >= GAP_SECONDS and state.far < FAR
        )

    def add(self, i, boxes, gray=None, seconds=None):
        # A fifth value tells if the detector is sure. A box without it is sure.
        clear = [all(b[4:]) for b in boxes]
        boxes = [tuple(b[:4]) for b in boxes]
        now = seconds if seconds is not None else i / 30
        previous = self.history[-1][2] if self.history else None
        if previous is not None and (
            gray is None
            or previous.shape != gray.shape
            or cv2.mean(cv2.absdiff(previous, gray))[0] > 60
        ):
            for k in self.active:
                self.warn(k, i, i, "Scene changed", "cut")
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
                self.warn(k, i, i, "Track lost", "timeout")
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

        descriptors = [appearance(gray, b) for b in boxes]
        keys = list(self.active)
        costs = []
        guesses = {}
        uncertain = set()
        for k, state in self.active.items():
            # Limit extrapolation after a dropout. Predictions from a single
            # high frame-rate step should not travel far across a VFR gap.
            dt = min(0.25, now - state.time)
            x, y, w, h = state.box
            vx, vy = state.velocity
            motion = (x + vx * dt, y + vy * dt, w, h)
            if distance(state.box, motion) > 1.5:
                motion = state.box
            flow = predictions.get(k)
            guess = flow if flow and not (vx or vy) else motion
            guesses[k] = guess
            row = []
            for b, d in zip(boxes, descriptors):
                scale = max(b[2] / w, w / b[2], b[3] / h, h / b[3])
                change = (
                    float(np.mean(abs(state.look - d))) / 80
                    if state.look is not None and d is not None
                    else 0
                )
                error = distance(guess, b)
                if flow:
                    error = 0.7 * error + 0.3 * distance(flow, b)
                if scale > 2 or error > 1.55 or change > 1.45:
                    row.append(100.0)
                else:
                    row.append(
                        error
                        + 0.18 * (1 - overlap(guess, b))
                        + 0.25 * (scale - 1)
                        + change
                    )
            costs.append(row)
            ranked = sorted(row)
            if len(row) > 1 and ranked[0] < 1.65 and ranked[1] - ranked[0] < 0.16:
                uncertain.add(k)
            if now - state.detected > GAP_SECONDS:
                self.warn(k, i, i, "Long gap since detection", "prediction")
        for a, k in enumerate(keys):
            for other in keys[:a]:
                if distance(guesses[k], guesses[other]) < 1.1:
                    self.warn(k, i, i, "Faces crossing", "motion")
                    self.warn(other, i, i, "Faces crossing", "motion")
        assigned = {}
        disputed = set()
        contested = set()
        for a, j in (assign(costs) if boxes else {}).items():
            k = keys[a]
            if clear[j]:
                self.clear.add(k)
            if k in uncertain or any(
                abs(row[j] - costs[a][j]) < 0.12
                for n, row in enumerate(costs)
                if n != a
            ):
                # This detection is already contested by active tracks. Starting
                # a new enabled track for it on every frame duplicates masks.
                disputed.add(j)
                contested.add(k)
                self.warn(k, i, i, "Ambiguous match", "motion")
                continue
            assigned[k] = j
        before = {k: state.box for k, state in self.active.items()}
        for k, state in self.active.items():
            track = self.tracks[k]
            if k in assigned or k in predictions:
                box = boxes[assigned[k]] if k in assigned else predictions[k]
                if i > state.confirmed + 1:
                    self.warn(
                        k, state.confirmed + 1, i - 1, "Detection gap", "interpolation"
                    )
                    back = box
                    current = gray
                    for n, _, prev in reversed(list(self.history)[:-1]):
                        if n < state.confirmed:
                            break
                        back = follow(current, prev, back) or match_patch(
                            current, prev, back
                        )
                        if back is None or (
                            n == state.confirmed and distance(back, state.box) > 0.45
                        ):
                            self.warn(
                                k,
                                state.confirmed + 1,
                                i,
                                "Conflicting motion",
                                "backward check",
                            )
                            break
                        current = prev
                # Replace tentative holds with interpolation on reacquisition.
                for n in range(state.confirmed + 1, i):
                    t = (
                        (self.times[n] - state.time) / (now - state.time)
                        if n in self.times and now > state.time
                        else (n - state.confirmed) / (i - state.confirmed)
                    )
                    track[n] = pad([a + (b - a) * t for a, b in zip(state.box, box)])
                self.active[k] = Active(
                    box,
                    i,
                    now,
                    box if k in assigned else state.anchor,
                    now if k in assigned else state.detected,
                    descriptors[assigned[k]] if k in assigned else state.look,
                    tuple(
                        (box[j] - state.box[j]) / (now - state.time) for j in range(2)
                    )
                    if now > state.time
                    else (0.0, 0.0),
                )
                if k in assigned:
                    self.active[k].face = appearance(gray, box, 24)
                else:
                    for name in ("face", "place", "far", "strange", "still"):
                        setattr(self.active[k], name, getattr(state, name))
                track[i] = pad(box)
            else:
                track[i] = pad(state.box)
                self.warn(k, i, i, "No reliable motion", "held box")
        unseen = [k for k in self.active if k not in assigned and k not in contested]
        if self.leave and unseen and previous is not None and gray is not None:
            motion = background(previous, gray, before.values())
            for k in unseen:
                if self._left(
                    self.active[k],
                    before[k],
                    k in predictions,
                    motion,
                    now,
                    previous,
                    gray,
                ):
                    self.warn(k, i, i, "Track lost", "background")
                    del self.active[k]
        for j, box in enumerate(boxes):
            if j not in assigned.values() and j not in disputed:
                self._start(i, box, now, clear[j])

    def finish(self, count):
        for k in self.active:
            track = self.tracks[k]
            end = max(track)
            for n in range(end + 1, min(count, end + HOLD + 1)):
                track[n] = track[end]
        # Clear faces come first, so that their numbers have no gaps.
        order = sorted(range(len(self.tracks)), key=lambda k: k not in self.clear)
        place = {k: n for n, k in enumerate(order)}
        for issue in self.issues:
            issue["track"] = place[issue["track"]]
        self.tracks = [self.tracks[k] for k in order]
        self.possible = set(range(len(self.clear), len(self.tracks)))
        return self.tracks


def shrink(rgb, longest):
    scale = longest / max(rgb.shape[:2])
    if scale >= 1:
        return rgb
    return cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)


@lru_cache(maxsize=1)
def small_face_detector():
    # Load from memory. OpenCV cannot open every Windows path by name.
    model = np.fromfile(MODELS / "face_detection_yunet_2023mar.onnx", np.uint8)
    return cv2.FaceDetectorYN.create(
        "onnx", model, np.empty(0, np.uint8), (320, 320), 0.6, 0.3
    )


def small_faces(rgb):
    """YuNet scans the whole picture at once, so no face is cut at a tile edge."""
    bgr = cv2.cvtColor(shrink(rgb, SCAN_SIDE), cv2.COLOR_RGB2BGR)
    height, width = bgr.shape[:2]
    with small_face_lock:
        detector = small_face_detector()
        detector.setInputSize((width, height))
        _, faces = detector.detect(bgr)
    return [
        (x / width, y / height, w / width, h / height, score >= CLEAR_SMALL)
        for x, y, w, h, score in (
            [] if faces is None else faces[:, [0, 1, 2, 3, 14]].tolist()
        )
        if w > 0 and h > 0 and x < width and y < height and x + w > 0 and y + h > 0
    ]


def same_face(a, b):
    """The models frame a face differently, so accept one box inside the other."""
    x, y, w, h = a[:4]
    u, v, s, t = b[:4]
    area = max(0, min(x + w, u + s) - max(x, u)) * max(0, min(y + h, v + t) - max(y, v))
    return area > 0.5 * min(w * h, s * t)


def detect(detector, rgb):
    """Faces from both models. YuNet finds small ones, BlazeFace very large ones.

    The fifth value of each box tells if a model is sure that it is a face.
    """
    boxes = small_faces(rgb)
    for face in detector.process(shrink(rgb, 1280)).detections or []:
        b = face.location_data.relative_bounding_box
        clear = face.score[0] >= CLEAR_LARGE
        box = (b.xmin, b.ymin, b.width, b.height, clear)
        if b.width <= 0 or b.height <= 0:
            continue
        same = [n for n, other in enumerate(boxes) if same_face(box, other)]
        if not same:
            boxes.append(box)
        elif clear:
            for n in same:
                boxes[n] = (*boxes[n][:4], True)
    return boxes


def mosaic_grid(frame, w, h, block):
    """Columns and rows of the mosaic. Large boxes get larger blocks."""
    width, height = frame.width * w, frame.height * h
    block = max(block, max(width, height) / BLOCKS)
    return max(1, round(width / block)), max(1, round(height / block))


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
                mosaic_grid(frame, w, h, block),
                interpolation=cv2.INTER_AREA,
            )
            roi[:] = cv2.resize(small, roi.shape[::-1], interpolation=cv2.INTER_NEAREST)


@lru_cache(maxsize=1)
def fingerprint():
    """Changes with this file and the models, so that an update never uses an old scan."""
    files = [
        Path(__file__),
        *sorted(MODELS.glob("*.tflite")),
        *sorted(MODELS.glob("*.onnx")),
    ]
    return sha256(b"".join(sha256(p.read_bytes()).digest() for p in files)).hexdigest()


def full_range_detector():
    from mediapipe.modules.face_detection.face_detection_pb2 import FaceDetectionOptions
    from mediapipe.python.solution_base import SolutionBase

    model = MODELS / "face_detection_full_range_sparse.tflite"
    return SolutionBase(
        binary_graph_path="mediapipe/modules/face_detection/face_detection_full_range_cpu.binarypb",
        graph_options=FaceDetectionOptions(
            model_path=model.as_posix(), min_score_thresh=0.45
        ),
        outputs=["detections"],
    )
