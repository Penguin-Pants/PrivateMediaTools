"""People that the user wants to cover. The tool only suggests them. The user covers each face (D-027, D-028).

A person is a few vectors of 128 numbers from SFace, made from faces that the user marked. A face is a suggestion
if its vector is close to the mean of a person. Nothing here covers a face, and nothing here goes off this computer.
The vectors stay in the job folder (people.json) and go with the job. For a plain folder they stay in memory only.
"""
import json
import math
import threading
from pathlib import Path

import jobfile

FORMAT = "private-media-tools-people"
SIZE = 128
LIMIT = 0.55  # cosine of two vectors. See docs/decision-log.md, D-027 (tested on 1,897 artificial people).
MIN_FACE = 48  # pixels of the face in the photo. A smaller face gets no suggestion.
MAX_EXAMPLES = 5
MAX_PEOPLE = 9
MODELS = Path(__file__).with_name("models")
FINDER, RECOGNIZER = "face_detection_yunet_2023mar.onnx", "face_recognition_sface_2021dec.onnx"
FACE_SCORE = 0.6
WORK_SIDE = 200  # a box is scaled down to this size before the search, as in the test of D-027
LOCK = threading.Lock()  # one finder and one recognizer for all requests


class NoFace(ValueError):
    """The message tells the user what to change."""


def available():
    try:
        import cv2  # noqa: F401
    except ImportError:
        return False
    return all((MODELS / name).is_file() for name in (FINDER, RECOGNIZER))


_models = {}


def _load():
    if not _models:
        import cv2
        import numpy
        # Load from memory. OpenCV cannot open every Windows path by name.
        _models["finder"] = cv2.FaceDetectorYN.create("onnx", numpy.fromfile(MODELS / FINDER, numpy.uint8),
                                                      numpy.empty(0, numpy.uint8), (320, 320), FACE_SCORE, 0.3)
        _models["recognizer"] = cv2.FaceRecognizerSF.create("onnx", numpy.fromfile(MODELS / RECOGNIZER, numpy.uint8),
                                                            numpy.empty(0, numpy.uint8))
    return _models["finder"], _models["recognizer"]


def check_size(width):
    if width < MIN_FACE:
        raise NoFace(f"This face is smaller than {MIN_FACE} pixels in the photo. It cannot be recognized.")


def embed(image, box):
    """Return the unit vector of the one face in the box. image is an upright RGB PIL image."""
    import cv2
    import numpy
    x, y, w, h = (float(box[key]) for key in ("x", "y", "w", "h"))
    pad = 0.5 * max(w, h)
    left, top = max(0, int(x - pad)), max(0, int(y - pad))
    right, bottom = min(image.width, int(x + w + pad) + 1), min(image.height, int(y + h + pad) + 1)
    if right - left < 2 or bottom - top < 2 or max(w, h) > 2 * max(image.size):
        raise NoFace("No face in this box.")
    scale = min(1.0, WORK_SIDE / max(w, h))
    crop = numpy.asarray(image.crop((left, top, right, bottom)).convert("RGB"))[:, :, ::-1]
    if scale < 1:
        crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    crop = numpy.ascontiguousarray(crop)
    cx, cy = (x + w / 2 - left) * scale, (y + h / 2 - top) * scale
    with LOCK:
        finder, recognizer = _load()
        finder.setInputSize((crop.shape[1], crop.shape[0]))
        faces = finder.detect(crop)[1]
        inside = [] if faces is None else [f for f in faces
                                           if abs(f[0] + f[2] / 2 - cx) <= w * scale / 2 and abs(f[1] + f[3] / 2 - cy) <= h * scale / 2]
        if not inside:
            raise NoFace("No face found in this box. Draw the box around one face that looks at the camera.")
        inside.sort(key=lambda f: -f[2] * f[3])
        if len(inside) > 1 and inside[1][2] * inside[1][3] >= 0.4 * inside[0][2] * inside[0][3]:
            raise NoFace("More than one face is in this box. Draw the box around one face.")
        check_size(inside[0][2] / scale)
        vector = recognizer.feature(recognizer.alignCrop(crop, inside[0]))[0].astype(numpy.float64)
    return (vector / numpy.linalg.norm(vector)).tolist()


class People:
    """The marked people of one job. path is people.json, or None to keep everything in memory."""

    def __init__(self, path=None):
        self.path, self.warning, self.lock = path, None, threading.RLock()
        self.people, self.next = [], 1
        if path is not None:
            self._read()

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data["format"] != FORMAT or data["version"] != 1:
                raise ValueError
            people = [{"id": str(p["id"]), "examples": [self._vector(v) for v in p["examples"]]} for p in data["people"]]
            if len({p["id"] for p in people}) != len(people):
                raise ValueError
            self.people, self.next = people, max([int(data["next"])] + [int(p["id"][1:]) + 1 for p in people])
        except FileNotFoundError:
            pass
        except (ValueError, KeyError, TypeError, OSError):
            self.warning = "The saved face data could not be read. It was ignored. Mark the people again."

    @staticmethod
    def _vector(value):
        if not isinstance(value, list) or len(value) != SIZE or not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
            raise ValueError
        vector = [float(v) for v in value]
        if not all(math.isfinite(v) for v in vector) or not any(vector):
            raise ValueError
        return vector

    def _save(self):
        if self.path is not None:
            jobfile.write_json(self.path, {"format": FORMAT, "version": 1, "next": self.next, "people": [
                {"id": p["id"], "examples": [[round(v, 5) for v in e] for e in p["examples"]]} for p in self.people]})

    @staticmethod
    def _name(person):
        return f"Person {person['id'][1:]}"

    def summary(self):
        with self.lock:
            return [{"id": p["id"], "name": self._name(p), "examples": len(p["examples"])} for p in self.people]

    def match(self, vector):
        """Return the id of the person whose mean is closest, if it is close enough."""
        import numpy
        best, best_score = None, LIMIT
        with self.lock:
            for person in self.people:
                mean = numpy.mean(person["examples"], axis=0)
                score = float(numpy.dot(mean / numpy.linalg.norm(mean), vector))
                if score >= best_score:
                    best, best_score = person["id"], score
        return best

    def mark(self, vector, person=None):
        """Add an example. Without a person, make a new person. Returns the id."""
        with self.lock:
            if person is None:
                if len(self.people) >= MAX_PEOPLE:
                    raise NoFace(f"You can mark at most {MAX_PEOPLE} people. Remove one first.")
                entry = {"id": f"p{self.next}", "examples": []}
                self.next += 1
                self.people.append(entry)
            else:
                entry = next((p for p in self.people if p["id"] == person), None)
                if entry is None:
                    raise KeyError(person)
            before = list(entry["examples"])
            entry["examples"] = (entry["examples"] + [vector])[-MAX_EXAMPLES:]
            try:
                self._save()
            except OSError:
                entry["examples"] = before
                if not before:
                    self.people.remove(entry)
                raise
            return entry["id"]

    def remove(self, person):
        with self.lock:
            before = list(self.people)
            self.people = [p for p in self.people if p["id"] != person]
            try:
                if self.path is not None and not self.people:
                    self.path.unlink(missing_ok=True)
                else:
                    self._save()
            except OSError:
                self.people = before
                raise

    def delete(self):
        """Delete all face data, also the file."""
        with self.lock:
            if self.path is not None:
                self.path.unlink(missing_ok=True)
            self.people = []
