"""Read finished photos and videos as upright RGB pictures. Nothing here writes a file."""
import io

import av
import numpy
import pillow_heif
from PIL import Image, ImageOps

import finder

pillow_heif.register_heif_opener()

STEP = 0.2  # seconds between the checked pictures of a video
MOST = 200  # faces in one result, so that job.json stays small
KINDS = {".jpg": "photo", ".jpeg": "photo", ".png": "photo", ".heic": "photo", ".heif": "photo",
         ".mp4": "video", ".mov": "video"}


def kind_of(path):
    return KINDS.get(path.suffix.lower())


def photo(path):
    """Return (picture, color profile)."""
    with Image.open(path) as image:
        # HEIC is upright on open. convert() drops transparency, so a face behind it shows too.
        upright = image if path.suffix.lower() in (".heic", ".heif") else ImageOps.exif_transpose(image)
        profile = image.info.get("icc_profile") if image.mode in ("RGB", "RGBA") else None
        return numpy.asarray(upright.convert("RGB")), profile


def open_video(path):
    # Force the local MOV/MP4 reader, also for a file with a wrong name.
    return av.open(str(path), format="mov", options={"protocol_whitelist": "file"})


def start_of(stream):
    return float((stream.start_time or 0) * stream.time_base)


def upright(frame):
    return numpy.ascontiguousarray(numpy.rot90(frame.to_ndarray(format="rgb24"), round(frame.rotation / 90)))


def frames(path, every=False, stop=lambda: None, progress=lambda part: None, counts=None):
    """Yield (seconds, picture) for five pictures of each second and the last one, or for every picture."""
    with open_video(path) as video:
        stream = video.streams.video[0]
        stream.thread_type = "AUTO"
        start, due = start_of(stream), float("-inf")
        skipped = None
        length = float((stream.duration or 0) * stream.time_base)
        for frame in video.decode(stream):
            stop()
            if counts is not None:
                counts["decoded"] += 1
                counts["untimed"] += int(frame.time is None)
            if frame.time is None:
                continue
            seconds = max(0.0, frame.time - start)
            if every or seconds >= due - 0.001:
                due = (seconds if due < 0 or seconds > due + STEP else due) + STEP
                skipped = None
                yield seconds, upright(frame)
            else:
                skipped = seconds, frame
            if length:
                progress(min(1.0, seconds / length))
        if skipped:
            yield skipped[0], upright(skipped[1])


def frame_at(path, seconds):
    with open_video(path) as video:
        stream = video.streams.video[0]
        stream.thread_type = "AUTO"
        target, last = start_of(stream) + seconds, None
        video.seek(max(0, int(target / stream.time_base)), stream=stream)
        for frame in video.decode(stream):
            last = frame
            if frame.time is not None and frame.time >= target - 0.0005:
                break
        if last is None:
            raise ValueError("no picture at this time")
        return upright(last)


def look(picture):
    return [{"box": [round(v, 5) for v in box], "covered": finder.is_covered(picture, box)} for box in finder.find(picture)]


class Groups:
    """Join the finds of one face in consecutive pictures of a video."""

    def __init__(self, gap):
        self.gap, self.open, self.all = gap, [], []

    def add(self, seconds, faces):
        self.open = [g for g in self.open if seconds - g["to"] <= self.gap]
        free = list(self.open)
        for face in faces:
            group = next((g for g in free if g["covered"] == face["covered"] and finder.same(g["last"], face["box"])), None)
            if group is None:
                group = {"covered": face["covered"], "from": seconds, "box": face["box"], "time": seconds}
                self.open.append(group)
                self.all.append(group)
            else:
                free.remove(group)
            group.update(to=seconds, last=face["box"])
            if face["box"][2] * face["box"][3] > group["box"][2] * group["box"][3]:
                group.update(box=face["box"], time=seconds)

    def result(self):
        return [{"box": g["box"], "covered": g["covered"], **{k: round(g[k], 3) for k in ("time", "from", "to")}}
                for g in self.all]


def check(path, every=False, stop=lambda: None, progress=lambda part: None):
    """Examine one finished file. Returns the fields for `check` in job.json."""
    counts = {}
    if kind_of(path) == "photo":
        picture, _ = photo(path)
        size, faces, count, last = picture.shape[:2], look(picture), 1, None
    else:
        groups, count, size = Groups(2.5 * STEP), 0, (0, 0)
        counts = {"decoded": 0, "untimed": 0}
        for last, picture in frames(path, every, stop, progress, counts):
            groups.add(last, look(picture))
            size, count = picture.shape[:2], count + 1
        if not count:
            raise ValueError("the video has no pictures")
        faces = groups.result()
    faces.sort(key=lambda f: f["covered"])  # visible faces first, in time order
    return {**counts, **({} if last is None else {"length": round(last, 3)}), "width": size[1], "height": size[0], "pictures": count, "every": every and not counts.get("untimed"),
            "faces": faces[:MOST], "more": max(0, len(faces) - MOST)}


def jpeg(path, seconds=0.0, box=None, side=1920):
    """Return a picture of the file. box limits it to a face with some room around it. side 0 is full size."""
    picture, profile = photo(path) if kind_of(path) == "photo" else (frame_at(path, seconds), None)
    if box:
        height, width = picture.shape[:2]
        x, y, w, h = box[0] * width, box[1] * height, box[2] * width, box[3] * height
        room = 0.6 * max(w, h)
        picture = picture[max(0, int(y - room)):int(y + h + room) + 1, max(0, int(x - room)):int(x + w + room) + 1]
    if side:
        picture = finder.shrink(picture, side)
    output = io.BytesIO()
    Image.fromarray(picture).save(output, "JPEG", quality=90, icc_profile=profile)
    return output.getvalue()
