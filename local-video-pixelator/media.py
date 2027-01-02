"""Bitrate-matched native-plane export and checked, no-clobber publication."""

import ctypes
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np

import quicktime
from tracking import (
    SCAN_SIDE,
    Tracker,
    detect,
    mosaic_grid,
    pixelate,
    raw_box,
    region,
    tracking_image,
    upright,
)


class Notice(ValueError):
    """Keep the diagnostic separate from the text intended for the editor."""

    def __init__(self, diagnostic, message):
        super().__init__(diagnostic)
        self.message = message


class SpaceNeeded(OSError):
    def __init__(self, required, available):
        super().__init__("Insufficient disk space")
        self.message = (
            f"Not enough space to export. This step needs {math.ceil(required / 1024**2):,} MiB. "
            f"Only {available // 1024**2:,} MiB are free. Free up space on the video drive and try again."
        )


def exiftool(stop, *args, output=None):
    # The Windows Perl launcher converts argv through the system code page.
    # ExifTool reads UTF-8 filenames from its argument file without that loss.
    if os.name != "nt":
        return run(stop, "exiftool", *args, output=output)
    with tempfile.TemporaryFile() as instructions:
        for arg in args:
            value = str(arg)
            if "\n" in value or "\r" in value:
                raise ValueError("Invalid line break in ExifTool argument")
            instructions.write(value.encode("utf-8") + b"\n")
        instructions.seek(0)
        return run(
            stop,
            "exiftool",
            "-charset",
            "filename=utf8",
            "-@",
            "-",
            stdin=instructions,
            output=output,
        )


def run(stop, *args, output=None, stdin=None):
    with subprocess.Popen(
        args,
        stdin=stdin,
        stdout=output if output is not None else subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    ) as proc:
        try:
            while True:
                stop()
                try:
                    out, err = proc.communicate(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    continue
        except BaseException:
            proc.kill()
            proc.communicate()
            raise
    if proc.returncode:
        raise RuntimeError(err.decode(errors="replace")[-1500:] or f"{args[0]} failed")
    return out


def open_video(path, whole=False):
    # Force the local MOV/MP4 demuxer even for mislabeled input files.
    container = av.open(str(path), format="mov", options={"protocol_whitelist": "file"})
    if whole:
        # Decode several frames at once. Single-frame reads skip this because it
        # delays the first frame.
        container.streams.video[0].thread_type = "AUTO"
    return container


def probe(path, stop):
    return json.loads(
        run(
            stop,
            "ffprobe",
            "-f",
            "mov",
            "-protocol_whitelist",
            "file",
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-show_chapters",
            "-of",
            "json",
            path,
        )
    )


def video(info):
    return next(s for s in info["streams"] if s["codec_type"] == "video")


def rotation(stream):
    angle = next(
        (s["rotation"] for s in stream.get("side_data_list", []) if "rotation" in s), 0
    )
    if angle % 90:
        raise Notice(
            "Unsupported display matrix",
            "The video has an unusual orientation. Choose a copy saved upright.",
        )
    return (angle // 90) % 4


def ranges(frames):
    """Join adjacent frame numbers into inclusive [first, last] pairs."""
    joined = []
    for i in sorted(frames):
        if joined and i == joined[-1][1] + 1:
            joined[-1][1] = i
        else:
            joined.append([i, i])
    return joined


@dataclass
class Clip:
    path: Path
    info: dict = field(default_factory=dict)
    pts: list = field(default_factory=list)
    tracks: list = field(default_factory=list)
    manual: dict = field(default_factory=dict)
    disabled: set = field(default_factory=set)
    possible: set = field(default_factory=set)  # Tracks without a clear look at a face.
    status: str = "Queued"
    report: "Report" = field(default_factory=lambda: Report())
    stamp: tuple = ()
    error: str = ""
    revision: str = field(default_factory=lambda: uuid.uuid4().hex)
    issues: list = field(default_factory=list)
    # A tracked box is (frame, box). A split is (number of the face, None).
    corrections: list = field(default_factory=list)
    timeline: tuple = ()
    audio_digest: bytes = b""
    diagnostic: dict = field(default_factory=dict)
    repair_status: dict = field(default_factory=dict)
    project: Path | None = None
    saved: bool = False
    save_error: str = ""
    scanned: bool = False  # The scan is kept on this device.
    block: int = 32
    frame: int = 0
    # Unlike the revision, this stays the same while the video is open.
    identity: str = field(default_factory=lambda: uuid.uuid4().hex)
    known_ranges: list = field(default_factory=list, repr=False)
    # The job folder, the item and its current file, if the video belongs to a job.
    job: tuple | None = None

    def coverage(self):
        """Covered ranges of every track, enabled or not. Reuse unchanged tracks."""
        known = self.known_ranges
        self.known_ranges = [
            known[k] if k < len(known) and known[k][0] is t else (t, ranges(t))
            for k, t in enumerate(self.tracks)
        ]
        return [r for _, r in self.known_ranges]

    def changed(self):
        self.revision = uuid.uuid4().hex

    def review(self):
        """Sections to check. A possible face is a question by itself, so it adds none."""
        skip = self.disabled | self.possible
        return sorted(
            (r for r in self.issues if r["track"] not in skip),
            key=lambda r: (r["start"], r["track"]),
        )

    def split(self, k, i):
        """Switch a face on or off from one frame on. The rest becomes the last face."""
        new, track, issues = len(self.tracks), self.tracks[k], []
        for r in self.issues:
            if r["track"] != k or r["end"] < i:
                issues.append(r)
                continue
            if r["start"] < i:
                issues.append(dict(r, end=i - 1))
            issues.append(dict(r, track=new, start=max(i, r["start"])))
        self.issues = issues
        self.tracks[k] = {n: b for n, b in track.items() if n < i}
        self.tracks.append({n: b for n, b in track.items() if n >= i})
        if k in self.possible:
            self.possible = self.possible | {new}
        if k not in self.disabled:
            self.disabled = self.disabled | {new}
        self.corrections.append((k, None))
        self.changed()

    def undo_correction(self):
        """Undo the last tracked box or split. Each one added the last face."""
        if not self.corrections:
            raise Notice("No correction to undo", "There is no tracked box to undo.")
        start, seed = self.corrections.pop()
        k = len(self.tracks) - 1
        rest = self.tracks.pop()
        self.disabled = self.disabled - {k}
        self.possible = self.possible - {k}
        if seed is None:  # A split. Here start is the number of the face.
            self.tracks[start] = self.tracks[start] | rest
            self.issues = [
                dict(r, track=start) if r["track"] == k else r for r in self.issues
            ]
        else:
            self.issues = [r for r in self.issues if r["track"] != k]
            self.manual.setdefault(start, []).append(seed)
        self.changed()

    def has_edits(self):
        return any(k not in self.disabled for k in range(len(self.tracks))) or any(
            self.manual.values()
        )

    def boxes(self, i):
        return [
            t[i] for k, t in enumerate(self.tracks) if k not in self.disabled and i in t
        ] + self.manual.get(i, [])

    def signature(self):
        s = self.path.stat()
        return s.st_size, s.st_mtime_ns, s.st_ino

    def check_source(self):
        """Stop if the file is not the one that was scanned."""
        if self.signature() != self.stamp:
            raise Notice(
                "Original changed. Scan again.",
                "The original video changed. Open it again and review your edits.",
            )

    @property
    def turns(self):
        return rotation(video(self.info))

    def inspect(self, stop):
        """Read the streams. Only a video with one main picture is supported."""
        self.info = probe(self.path, stop)
        v = video(self.info)
        if (
            sum(
                s["codec_type"] == "video" and not s["disposition"]["attached_pic"]
                for s in self.info["streams"]
            )
            != 1
            or v["disposition"]["attached_pic"]
        ):
            raise Notice(
                "Select a file with one primary video stream",
                "Choose a video with one main picture. This file may contain multiple camera views.",
            )
        return v

    def scan(self, detector, stop, progress):
        self.stamp = self.stamp or self.signature()
        v = self.inspect(stop)
        tracker = Tracker()
        self.pts.clear()
        waiting = None

        def track(i, faces, image, seconds):
            tracker.add(i, faces.result(), image, seconds)
            progress(min(0.99, (i + 1) / int(v.get("nb_frames", i + 2))))

        # Detect faces in one frame while the next one is decoded.
        with ThreadPoolExecutor(1) as worker, open_video(self.path, whole=True) as src:
            for i, f in enumerate(src.decode(video=0)):
                stop()
                if f.pts is None or (i and f.pts <= self.pts[-1]):
                    raise Notice(
                        "Missing or non-monotonic timestamps",
                        "The frames are out of order or missing timing information. Try a fresh copy of the video.",
                    )
                self.pts.append(f.pts)
                rgb = upright(f, self.turns, SCAN_SIDE)
                faces = worker.submit(detect, detector, rgb)
                if waiting:
                    track(*waiting)
                waiting = i, faces, tracking_image(rgb), float(f.pts * f.time_base)
            if waiting:
                track(*waiting)
        if not self.pts:
            raise Notice(
                "No video frames",
                "No frames could be read. Check that the video plays, then try another copy.",
            )
        self.timeline = quicktime.timeline(self.path, stop)
        self.tracks = tracker.finish(len(self.pts))
        self.issues, self.possible = tracker.issues, tracker.possible
        self.disabled = set(self.possible)  # The user decides which ones to cover.
        self.changed()
        self.status = "Ready"

    def track_forward(self, start, stop, progress, end=None):
        """Promote one correction to a track only after tracking succeeds."""
        if self.signature() != self.stamp:
            raise Notice(
                "Original changed. Scan again.",
                "The original video changed. Open it again and review your edits.",
            )
        end = len(self.pts) - 1 if end is None else end
        if not start < end < len(self.pts):
            raise Notice(
                "Choose a later end frame within this clip",
                "Choose an end frame after the current frame and within this video.",
            )
        seed = self.manual[start][-1]
        tracker = Tracker(leave=False)  # The user chose the last frame.
        tracker.scene_start = start
        with open_video(self.path) as src:
            src.seek(self.pts[start], stream=src.streams.video[0], backward=True)
            i = start
            for f in src.decode(video=0):
                stop()
                if f.pts < self.pts[start]:
                    continue
                if i >= len(self.pts) or f.pts != self.pts[i]:
                    raise Notice(
                        "Frame unavailable. Scan again.",
                        "This frame could not be read. Open the video again.",
                    )
                tracker.add(
                    i,
                    [seed] if i == start else [],
                    tracking_image(upright(f, self.turns)),
                    float(f.pts * f.time_base),
                )
                progress((i - start + 1) / (end + 1 - start))
                if i == end or not tracker.active:
                    break
                i += 1
        stop()
        if not tracker.tracks or len(tracker.tracks[0]) < 2:
            raise Notice(
                "Could not extend this box. The original box was kept.",
                "The box could not be tracked. Your box is still here. Try a clearer frame.",
            )
        track = tracker.tracks[0]
        self.issues.extend(dict(r, track=len(self.tracks)) for r in tracker.issues)
        self.corrections.append((start, seed))
        self.changed()
        self.tracks.append(track)
        self.manual[start].pop()
        return max(track)

    def preview(self, i, block):
        if not 0 <= i < len(self.pts):
            raise Notice("Invalid frame", "Select a frame within the video.")
        if self.signature() != self.stamp:
            raise Notice(
                "Original changed. Scan again.",
                "The original video changed. Open it again and review your edits.",
            )
        with open_video(self.path) as src:
            src.seek(self.pts[i], stream=src.streams.video[0], backward=True)
            for f in src.decode(video=0):
                if f.pts == self.pts[i]:
                    if not re.fullmatch(
                        r"yuvj?(420|422|444)p(10le|12le)?", f.format.name
                    ):
                        f = f.reformat(format="yuv444p")
                    f.make_writable()
                    pixelate(f, self.boxes(i), block, self.turns)
                    rgb = upright(f, self.turns)
                    scale = min(1, 1280 / max(rgb.shape[:2]))
                    if scale < 1:
                        rgb = cv2.resize(rgb, None, fx=scale, fy=scale)
                    return cv2.imencode(".jpg", rgb[:, :, ::-1])[1].tobytes()
        raise Notice(
            "Frame unavailable", "That frame could not be shown. Try a nearby frame."
        )

    def portrait_frames(self, k):
        """Up to three large boxes, away from uncertain frames where possible."""
        track = self.tracks[k]
        doubt = set()
        for r in self.issues:
            if r["track"] == k:
                doubt.update(range(r["start"], r["end"] + 1))
        frames = sorted(track.keys() - doubt or track)
        third = -(-len(frames) // 3)
        # One from each part of the track, so that one bad moment cannot fill the sample.
        best = [
            max(frames[n : n + third], key=lambda i: track[i][2] * track[i][3])
            for n in range(0, len(frames), third)
        ]
        best.sort(key=lambda i: -track[i][2] * track[i][3])
        return [(i, track[i]) for i in best]

    def portrait(self, frames):
        """A small upright crop of one face before pixelation. Never a whole frame."""
        if self.signature() != self.stamp:
            raise Notice(
                "Original changed. Scan again.",
                "The original video changed. Open it again and review your edits.",
            )
        best, sharpest = None, -1
        with open_video(self.path) as src:
            for i, box in frames:
                src.seek(self.pts[i], stream=src.streams.video[0], backward=True)
                f = next((f for f in src.decode(video=0) if f.pts >= self.pts[i]), None)
                if f is None or f.pts != self.pts[i]:
                    continue
                rgb = upright(f, self.turns)
                x0, y0, x1, y1 = region(rgb[:, :, 0], box)
                face = rgb[y0:y1, x0:x1]
                if min(x1 - x0, y1 - y0) < 6 or face.shape == rgb.shape:
                    continue
                scale = min(1, 96 / max(face.shape[:2]))
                face = cv2.resize(
                    face, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA
                )
                detail = cv2.Laplacian(
                    cv2.cvtColor(face, cv2.COLOR_RGB2GRAY), cv2.CV_64F
                ).var()
                if detail > sharpest:
                    best, sharpest = face, detail
                if detail > 100:  # Clear enough. Do not decode more frames.
                    break
        if best is None:
            raise Notice("No usable crop", "This face image could not be shown.")
        return cv2.imencode(".jpg", best[:, :, ::-1])[1].tobytes()


def hdr(path, stop):
    """Translate static HDR SEI units into the corresponding x265 options."""
    frames = json.loads(
        run(
            stop,
            "ffprobe",
            "-f",
            "mov",
            "-protocol_whitelist",
            "file",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-read_intervals",
            "%+#1",
            "-show_frames",
            "-show_entries",
            "frame=side_data_list",
            "-of",
            "json",
            path,
        )
    )["frames"]
    params = []
    for side in frames[0].get("side_data_list", []) if frames else []:
        kind = side["side_data_type"]
        if kind == "Content light level metadata":
            params.append(f"max-cll={side['max_content']},{side['max_average']}")
        elif kind == "Mastering display metadata":

            def val(name, unit, side=side):
                return round(Fraction(side[name]) * unit)

            coords = "".join(
                f"{label}({val(name + '_x', 50000)},{val(name + '_y', 50000)})"
                for label, name in [
                    ("G", "green"),
                    ("B", "blue"),
                    ("R", "red"),
                    ("WP", "white_point"),
                ]
            )
            params.append(
                f"master-display={coords}L({val('max_luminance', 10000)},{val('min_luminance', 10000)})"
            )
    return sorted(params)


def priming(path, stop):
    # PyAV 16 exposes the side-data type but not the skip/discard values.
    digests = {}
    with tempfile.TemporaryFile() as output:
        run(
            stop,
            "ffprobe",
            "-v",
            "error",
            "-f",
            "mov",
            "-protocol_whitelist",
            "file",
            "-select_streams",
            "a",
            "-show_entries",
            "packet=stream_index:packet_side_data=skip_samples,discard_padding",
            "-of",
            "csv=p=0",
            path,
            output=output,
        )
        output.seek(0)
        counts = {}
        for line in output:
            stop()
            fields = line.strip().split(b",")
            index = fields[0]
            if not index:
                continue
            counts[index] = counts.get(index, 0) + 1
            if len(fields) > 1 and any(fields[1:]):
                digests.setdefault(index, hashlib.sha256()).update(
                    repr((counts[index], fields[1:])).encode()
                )
    # Physical interleaving may change while each individual track stays intact.
    digest = hashlib.sha256()
    for index in sorted(digests):
        digest.update(index + b":" + digests[index].digest())
    return digest.digest()


def free_space(folder, need, stage):
    available = shutil.disk_usage(folder).free
    required = need + 16 * 1024**2
    if available < required:
        raise SpaceNeeded(required, available)
    return stage


def stage(progress, stop, label):
    stop()
    notify = getattr(progress, "stage", None)
    if notify:
        notify(label)
    stop()


def packet_time(packet):
    # Keep offsets relative to the movie. Do not normalize streams independently.
    def seconds(value):
        return None if value is None else value * packet.time_base

    return tuple(seconds(v) for v in (packet.pts, packet.dts, packet.duration))


def payloads(path, stop, physical=False):
    """Bound memory independently of interleaving and number of packets."""
    raw = {"protocol_whitelist": "file", "ignore_editlist": "1"}
    with (
        av.open(str(path), format="mov", options=raw) if physical else open_video(path)
    ) as container:
        streams = [
            s for s in container.streams if s.index != container.streams.video[0].index
        ]
        data = {s.index: (hashlib.sha256(), hashlib.sha256()) for s in streams}
        counts = dict.fromkeys(data, 0)
        if streams:
            for packet in container.demux(*streams):
                stop()
                if not packet.size:
                    continue
                i = packet.stream.index
                counts[i] += 1
                content, timing = data[i]
                content.update(packet.size.to_bytes(8, "big"))
                content.update(packet)
                timing.update(repr(packet_time(packet)).encode())
                for side in packet.iter_sidedata():
                    if side.data_type == "skip_samples":
                        timing.update(b"skip_samples")
        return {i: (counts[i], d.digest(), t.digest()) for i, (d, t) in data.items()}


def restore_tracks(clip, target, stop):
    clip.repair_status = {}
    scale, source = clip.timeline
    clock, result = quicktime.timeline(target, stop)
    if (
        scale != clock
        or len(source) != len(result)
        or len(source) != len(clip.info["streams"])
    ):
        return
    candidates = []
    for i, (before, after) in enumerate(zip(source, result)):
        clip.repair_status[i] = "no table change"
        if i == video(clip.info)["index"] or not before["samples"]:
            continue
        if before["scale"] != after["scale"] or before["samples"] != after["samples"]:
            clip.repair_status[i] = "different track clock or sample count"
            continue
        if any(
            before.get(k) != after.get(k)
            for k in ("duration", "length", "elst", "stts", "ctts")
        ):
            candidates.append(i)
            clip.repair_status[i] = "ambiguous track mapping"
    if not candidates:
        return
    for path, tracks in [(clip.path, source), (target, result)]:
        with open_video(path) as container:
            if [s.id for s in container.streams] != [t["id"] for t in tracks]:
                return
    left, right = payloads(clip.path, stop, True), payloads(target, stop, True)
    eligible = [
        i
        for i in candidates
        if i in left and i in right and left[i][0] and left[i][:2] == right[i][:2]
    ]
    restored = quicktime.restore_timing(clip.path, target, eligible, stop)
    for i in candidates:
        if i not in eligible:
            clip.repair_status[i] = "physical packets differ or absent"
        elif i not in restored:
            clip.repair_status[i] = "incompatible sample sizes or descriptions"
        else:
            clip.repair_status[i] = "restored"


def samples(frame):
    for plane, comp in zip(frame.planes, frame.format.components):
        dtype = np.dtype("u1" if comp.bits == 8 else "<u2")
        yield np.ndarray(
            (plane.height, plane.width),
            dtype,
            buffer=plane,
            strides=(plane.line_size, dtype.itemsize),
        )


def reference(frame, boxes, block, turns, luma_only=False):
    """Independent expansion by sample indices, with edits composed in order."""
    for plane in samples(frame):
        expected = plane.copy()
        regions = []
        height, width = plane.shape
        for box in boxes:
            x, y, w, h = raw_box(box, turns)
            roi = np.s_[
                max(0, int(y * height)) : int(np.ceil((y + h) * height)),
                max(0, int(x * width)) : int(np.ceil((x + w) * width)),
            ]
            patch = expected[roi]
            if not patch.size:
                raise Notice(
                    "Empty mosaic region",
                    "A box covers no pixels. Redraw it inside the picture and export again.",
                )
            cols, rows = mosaic_grid(frame, w, h, block)
            small = cv2.resize(patch, (cols, rows), interpolation=cv2.INTER_AREA)
            # Match OpenCV's reciprocal scale at floating-point boundaries.
            iy = (np.arange(patch.shape[0]) * (1 / (patch.shape[0] / rows))).astype(int)
            ix = (np.arange(patch.shape[1]) * (1 / (patch.shape[1] / cols))).astype(int)
            patch[:] = small[iy[:, None], ix]
            regions.append(roi)
        yield expected, regions
        if luma_only:
            return


def render(frame, boxes, block, turns, i):
    if not boxes:
        return
    expected = list(reference(frame, boxes, block, turns))
    pixelate(frame, boxes, block, turns)
    for n, (actual, (wanted, _)) in enumerate(
        zip(samples(frame), expected, strict=True)
    ):
        if not np.array_equal(actual, wanted):
            raise Notice(
                f"Incorrect mosaic at frame {i + 1}, plane {n}",
                f"Pixelation could not be applied on frame {i + 1}. Review the boxes there before trying again.",
            )


def verify_regions(original, result, boxes, block, turns, i):
    if not boxes:
        return False
    wanted, regions = next(reference(original, boxes, block, turns, True))
    source = next(samples(original))
    actual = next(samples(result))
    unit = 1 << (original.format.components[0].bits - 8)
    uncertain = False
    for roi in regions:
        area = source[roi].size

        def error(a, b, roi=roi, area=area):
            return cv2.norm(a[roi], b[roi], cv2.NORM_L1) / (area * unit)

        signal = error(wanted, source)
        edited = error(actual, wanted)
        untouched = error(actual, source)
        if area < 256 or signal < 4:
            uncertain = True
        elif untouched < edited * 0.55 and edited - untouched > signal * 0.45:
            raise Notice(
                f"Missing mosaic at frame {i + 1} (output resembles source)",
                f"Frame {i + 1} may still show an uncovered face. Review its boxes and export again.",
            )
        elif edited >= untouched * 0.85:
            uncertain = True
    return uncertain


def video_duration(v, count, fallback):
    # MOV edit lists can round the displayed duration by one tick. Recover
    # the exact sample-table span without changing individual presentation times.
    if v.get("nb_frames") != str(count):
        return fallback
    try:
        ticks = (
            Fraction(count, 1)
            / Fraction(v["avg_frame_rate"])
            / Fraction(v["time_base"])
        )
    except (KeyError, ValueError, ZeroDivisionError):
        return fallback
    return int(ticks) if ticks.denominator == 1 and ticks > 0 else fallback


def bitrate(clip, stop):
    """Average bit rate of the original video stream, from its packet sizes."""
    with open_video(clip.path) as src:
        stream = src.streams.video[0]
        size = 0
        tb, whole = stream.time_base, stream.duration
        for packet in src.demux(stream):
            stop()
            size += packet.size
    # The stream duration includes the last frame; the pts span does not.
    seconds = float(whole * tb) if whole else 0.0
    if seconds <= 0 and len(clip.pts) > 1:
        seconds = (
            float((clip.pts[-1] - clip.pts[0]) * tb)
            * len(clip.pts)
            / (len(clip.pts) - 1)
        )
    seconds = seconds or 1.0
    return max(100_000, int(size * 8 / seconds))


class GpuFailed(Exception):
    """The graphics card could not encode. The processor can still do the export."""


# Source pixel formats that NVENC takes without loss, and the layout it needs.
NVENC = {
    ("h264", "yuv420p"): ("h264_nvenc", "yuv420p"),
    ("h264", "yuvj420p"): ("h264_nvenc", "yuv420p"),
    ("hevc", "yuv420p"): ("hevc_nvenc", "yuv420p"),
    ("hevc", "yuvj420p"): ("hevc_nvenc", "yuv420p"),
    ("hevc", "yuv420p10le"): ("hevc_nvenc", "p010le"),
}


def gpu_encoder(v, static_hdr):
    # PyAV cannot pass HDR10 mastering data to NVENC, so x265 keeps those files.
    choice = NVENC.get((v["codec_name"], v["pix_fmt"]))
    return (
        choice
        if choice and not static_hdr and choice[0] in av.codecs_available
        else None
    )


def gpu_frame(frame, layout):
    """The same sample values in the layout NVENC needs."""
    if frame.format.name == layout:
        return frame
    if layout == "p010le":
        return frame.reformat(format=layout)
    # Copy the planes. A conversion from yuvj420p would also compress the range.
    copy = av.VideoFrame(frame.width, frame.height, layout)
    for source, target in zip(samples(frame), samples(copy), strict=True):
        target[:] = source
    copy.pts, copy.time_base = frame.pts, frame.time_base
    return copy


def encode(clip, path, block, stop, progress, card=True):
    """Encode on an NVIDIA card where possible. Return True if the card did it."""
    v = video(clip.info)
    if v.get("field_order", "progressive") not in ("progressive", "unknown"):
        raise Notice(
            "Interlaced export is unsupported",
            "This video uses interlaced frames. Choose a progressive copy to edit.",
        )
    codec = {
        "h264": "libx264",
        "hevc": "libx265",
        "av1": "libaom-av1",
        "vp9": "libvpx-vp9",
    }.get(v["codec_name"])
    if not codec or not re.fullmatch(r"yuvj?(420|422|444)p(10le|12le)?", v["pix_fmt"]):
        raise Notice(
            f"Unsupported export: {v['codec_name']} / {v['pix_fmt']}",
            "This video format cannot be exported with edits. Try a different MP4 or MOV copy.",
        )
    static_hdr = hdr(clip.path, stop) if v["codec_name"] == "hevc" else []
    gpu = gpu_encoder(v, static_hdr) if card else None
    if gpu:
        stage(progress, stop, "Encoding on the graphics card")
        try:
            encode_with(clip, path, block, stop, progress, *gpu)
            return True
        except GpuFailed as exc:
            # No NVIDIA card, an old driver, a busy card or a driver reset.
            clip.diagnostic["gpu"] = str(exc)
            stage(progress, stop, "Encoding")
    encode_with(clip, path, block, stop, progress, codec, v["pix_fmt"], static_hdr)
    return False


def encode_with(clip, path, block, stop, progress, codec, layout, static_hdr=()):
    v = video(clip.info)
    gpu = codec.endswith("_nvenc")
    with open_video(clip.path, whole=True) as src, av.open(str(path), "w") as dst:
        source = src.streams.video[0]
        tb = source.time_base
        duration = video_duration(v, len(clip.pts), source.duration)
        out = dst.add_stream(codec, rate=source.average_rate or source.guessed_rate)
        out.width, out.height, out.pix_fmt = source.width, source.height, layout
        out.time_base = out.codec_context.time_base = tb
        if source.sample_aspect_ratio:
            out.codec_context.sample_aspect_ratio = source.sample_aspect_ratio
        for key in ("color_range", "color_primaries", "color_trc", "colorspace"):
            setattr(out.codec_context, key, getattr(source.codec_context, key))
        # Match the original's video bitrate so the copy is about the same size (owner decision).
        # No B-frames: keeps decode order equal to presentation order, so timestamps copy 1:1.
        out.codec_context.bit_rate = bitrate(clip, stop)
        if gpu:
            out.options = {
                "preset": "p5",
                "tune": "hq",
                "rc": "vbr",
                "multipass": "qres",
                "spatial-aq": "1",
                "bf": "0",
            }
        elif codec == "libx264":
            out.options = {"preset": "medium", "bf": "0"}
        elif codec == "libx265":
            out.options = {
                "preset": "medium",
                "x265-params": ":".join(["bframes=0:log-level=error", *static_hdr]),
            }
        elif codec == "libaom-av1":
            out.options = {"cpu-used": "6", "lag-in-frames": "0"}
        else:
            out.options = {"cpu-used": "4", "lag-in-frames": "0"}
        durations = {}

        def mux(packets):
            for packet in packets:
                stop()
                packet.duration = durations.pop(packet.pts)
                dst.mux(packet)

        def submit(frame):
            try:
                return out.encode(frame)
            except av.FFmpegError as exc:
                if gpu:
                    raise GpuFailed(str(exc)) from exc
                raise

        for i, f in enumerate(src.decode(video=0)):
            stop()
            if (
                f.pts != clip.pts[i]
                or f.format.name != v["pix_fmt"]
                or (f.width, f.height) != (out.width, out.height)
            ):
                raise Notice(
                    "Video format or timing changed",
                    "The picture format or timing changed. Reopen the original and try again.",
                )
            # Never mutate a decoder reference frame used by subsequent frames.
            f.make_writable()
            render(f, clip.boxes(i), block, clip.turns, i)
            if gpu:
                f = gpu_frame(f, layout)
            f.pict_type = 0
            durations[f.pts] = (
                clip.pts[i + 1] - f.pts
                if i + 1 < len(clip.pts)
                else ((duration + clip.pts[0] - f.pts) if duration else f.duration)
            )
            mux(submit(f))
            progress(0.8 * (i + 1) / len(clip.pts))
        mux(submit(None))


def remux(clip, encoded, target, stop, physical=False, rehearsal=False):
    v = video(clip.info)
    # Keep the primary video in its original slot, including files with audio first.
    maps = ["-map", "1:v:0", "-map", "0", "-map", "-0:v:0"]
    if v["index"]:
        maps = []
        for s in clip.info["streams"]:
            maps.extend(["-map", "1:v:0" if s == v else f"0:{s['index']}"])
    for stream in clip.info["streams"]:
        i = stream["index"]
        maps.extend([f"-map_metadata:s:{i}", f"0:s:{i}"])
    tag = {"dvh1": "hvc1", "dvhe": "hev1"}.get(
        v["codec_tag_string"], v["codec_tag_string"]
    )
    run(
        stop,
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-copyts",
        "-f",
        "mov",
        "-protocol_whitelist",
        "file",
        *(["-ignore_editlist", "1"] if physical else []),
        "-i",
        clip.path,
        "-display_rotation:v:0",
        str(90 * clip.turns),
        "-i",
        encoded,
        *maps,
        "-copy_unknown",
        "-map_metadata",
        "0",
        "-map_chapters",
        "0",
        "-c",
        "copy",
        "-tag:v:0",
        "avc1" if rehearsal else tag,
        "-avoid_negative_ts",
        "disabled",
        "-movie_timescale",
        str((clip.timeline or quicktime.timeline(clip.path, stop))[0]),
        "-video_track_timescale",
        str(Fraction(v["time_base"]).denominator),
        "-movflags",
        "use_metadata_tags",
        target,
    )


def tags(path, stop):
    """Read ExifTool's JSON object one property at a time, including array values."""
    with tempfile.TemporaryFile() as output:
        exiftool(
            stop,
            "-api",
            "LargeFileSupport=1",
            "-j",
            "-G1:4",
            "-a",
            "-s",
            "-n",
            "-ee",
            path,
            output=output,
        )
        output.seek(0)
        decoder = json.JSONDecoder()
        buf = ""

        def take(symbol=None):
            nonlocal buf
            while True:
                stop()
                buf = buf.lstrip()
                if symbol and buf:
                    if not buf.startswith(symbol):
                        raise Notice(
                            "Invalid metadata record",
                            "The video details could not be read. Try a fresh copy.",
                        )
                    buf = buf[1:]
                    return
                if not symbol and buf:
                    try:
                        value, end = decoder.raw_decode(buf)
                    except json.JSONDecodeError:
                        pass
                    else:
                        if end < len(buf):
                            buf = buf[end:]
                            return value
                line = output.readline(8 * 1024**2)
                if not line or len(buf) + len(line) > 8 * 1024**2:
                    raise Notice(
                        "Incomplete or oversized metadata record",
                        "Some video details could not be checked. Try a fresh copy.",
                    )
                buf += line.decode("utf-8")

        take("[")
        take("{")
        while True:
            key = take()
            take(":")
            value = take()
            if key != "SourceFile":
                yield key, value
            if buf.lstrip().startswith(","):
                take(",")
            else:
                take("}")
                take("]")
                break


def metadata(path, stop):
    return dict(tags(path, stop))


class Report:
    """Private temporary database. SQLite removes it when this clip closes."""

    def __init__(self):
        self.db = sqlite3.connect("", check_same_thread=False)
        self.db.execute(
            "CREATE TABLE changes(name TEXT PRIMARY KEY, old TEXT, new TEXT)"
        )

    def stream_tags(self, before, after):
        for left, right in [
            (before["format"], after["format"]),
            *zip(before["streams"], after["streams"], strict=True),
        ]:
            group = "Global" if "index" not in left else f"Track{left['index'] + 1}"
            a, b = left.get("tags", {}), right.get("tags", {})
            for name in sorted(a.keys() | b.keys()):
                if a.get(name) != b.get(name):
                    self[f"{group}:FFprobe:{name}"] = [a.get(name), b.get(name)]

    def compare(self, source, target, final, stop):
        for name, value in tags(source, stop):
            self.db.execute(
                "INSERT OR REPLACE INTO changes(name,old) VALUES(?,?)",
                (name, json.dumps(value)),
            )
        for name, value in tags(target, stop):
            if name == "System:FileName":
                value = final.name
            elif name == "System:Directory":
                value = str(final.parent)
            self.db.execute(
                "INSERT INTO changes(name,new) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET new=excluded.new",
                (name, json.dumps(value)),
            )
        self.db.execute("DELETE FROM changes WHERE old IS new")
        self.db.commit()

    def __setitem__(self, name, values):
        self.db.execute(
            "INSERT OR REPLACE INTO changes VALUES (?,?,?)",
            (name, *map(json.dumps, values)),
        )

    def __len__(self):
        return self.db.execute("SELECT COUNT(*) FROM changes").fetchone()[0]

    def page(self, offset):
        return {
            k: [json.loads(a or "null"), json.loads(b or "null")]
            for k, a, b in self.db.execute(
                "SELECT name,old,new FROM changes ORDER BY name NOT LIKE 'Review:%',name LIMIT 100 OFFSET ?",
                (offset,),
            )
        }


class TrackMismatch(Notice):
    pass


def timing_difference(clip, target, index, stop):
    def times(container):
        for packet in container.demux(container.streams[index]):
            stop()
            if packet.size:
                yield [str(v) for v in packet_time(packet)] + [
                    any(
                        side.data_type == "skip_samples"
                        for side in packet.iter_sidedata()
                    )
                ]

    i = 0
    report = {"track_type": clip.info["streams"][index]["codec_type"], "affected": 0}
    report["repair"] = clip.repair_status.get(index, "unavailable")
    report["track_index"] = index
    if clip.timeline:
        clock, tracks = quicktime.timeline(target, stop)
        report["output_movie_clock"] = clock
        if index < min(len(clip.timeline[1]), len(tracks)):
            before, after = clip.timeline[1][index], tracks[index]
            for key in ("scale", "samples", "length", "duration", "edits"):
                report[key] = [before[key], after[key]]
            report["changed_tables"] = [
                k for k in ("stts", "ctts", "elst") if before.get(k) != after.get(k)
            ]
    with open_video(clip.path) as source, open_video(target) as copy:
        for i, (before, after) in enumerate(
            zip(times(source), times(copy), strict=True), 1
        ):
            if i == 1:
                report["start"] = [before, after]
            report["end"] = [before, after]
            if before != after:
                report.setdefault("first_difference", [i, before, after])
                report["affected"] += 1
    report["pattern"] = (
        "all"
        if report["affected"] == i
        else "isolated"
        if report["affected"] == 1
        else "partial"
    )
    return report


def verify_copied(clip, target, stop):
    original = payloads(clip.path, stop)
    copied = payloads(target, stop)
    for index, (count, content, timing) in original.items():
        other = copied.get(index)
        if not other or other[:2] != (count, content):
            clip.diagnostic.update(
                expected_packets=count, copied_packets=other[0] if other else 0
            )
            raise TrackMismatch(
                f"Track {index} packet count or payload changed (expected {count} packets)",
                "Some audio, captions or other data changed during export. Try a fresh copy of the original.",
            )
        if other[2] != timing:
            clip.diagnostic.update(timing_difference(clip, target, index, stop))
            raise TrackMismatch(
                f"Track {index} timing changed (timestamps, duration or priming)",
                "The original timing could not be preserved. No copy was saved. Your original is unchanged.",
            )
    if any(s["codec_type"] == "audio" for s in clip.info["streams"]) and (
        clip.audio_digest or priming(clip.path, stop)
    ) != priming(target, stop):
        clip.diagnostic["padding_changed"] = True
        raise TrackMismatch(
            "Audio timing changed (skip samples or discard padding)",
            "The sound could be out of sync. Try a different copy of the original.",
        )


def comparable(v, key, hidden):
    """A picture setting in a form that is equal when the picture is the same."""
    if key == "avg_frame_rate" and hidden:
        # A trimmed video keeps hidden frames, and its average includes them. The
        # copy has only the shown frames. verify() compares each time and the end.
        return None
    if key == "sample_aspect_ratio":
        # No value means square pixels. NVENC always writes the value.
        return v.get(key, "1:1")
    return v.get(key)


def verify(clip, target, stop, reencoded, block=32):
    after = probe(target, stop)
    a, b = video(clip.info), video(after)
    shown = str(len(clip.pts))
    hidden = reencoded and a.get("nb_frames", shown) != shown
    for k in (
        "codec_name",
        "width",
        "height",
        "pix_fmt",
        "time_base",
        "avg_frame_rate",
        "sample_aspect_ratio",
        "color_range",
        "color_space",
        "color_transfer",
        "color_primaries",
    ):
        if comparable(a, k, hidden) != comparable(b, k, hidden):
            clip.diagnostic["changed_setting"] = [k, a.get(k), b.get(k)]
            raise Notice(
                f"Changed {k}: {a.get(k)} → {b.get(k)}",
                "The picture settings or frame timing changed. The copy was not saved. Try another source copy.",
            )
    if rotation(a) != rotation(b):
        raise Notice(
            "Rotation changed",
            "The picture rotated during export. Try a copy saved upright.",
        )

    def tracks(data):
        return [
            (s["codec_type"], s.get("codec_name", s.get("codec_tag_string")))
            for s in data["streams"]
        ]

    if tracks(clip.info) != tracks(after):
        raise Notice(
            f"Stream layout changed from {tracks(clip.info)} to {tracks(after)}",
            "Some audio, captions or other tracks changed. The copy was not saved. Try another source copy.",
        )
    if clip.info["chapters"] != after["chapters"]:
        raise Notice(
            "Chapter table changed",
            "The chapters changed during export. Try a fresh copy of the original.",
        )
    if (
        reencoded
        and a["codec_name"] in {"hevc", "av1", "vp9"}
        and hdr(clip.path, stop) != hdr(target, stop)
    ):
        raise Notice(
            "HDR10 mastering or content light metadata changed",
            "The brightness or color information changed. Try a different copy of the original.",
        )
    verify_copied(clip, target, stop)
    if any(
        s.get("codec_tag_string") == "mebx" for s in clip.info["streams"]
    ) and quicktime.descriptions(clip.path, stop) != quicktime.descriptions(
        target, stop
    ):
        raise Notice(
            "Apple timed metadata descriptions changed",
            "The video’s timed information changed. Try a fresh copy of the original.",
        )
    uncertain = 0
    with (
        open_video(target, whole=True) as dst,
        open_video(clip.path, whole=True) as src,
    ):
        frames = src.decode(video=0)
        count = 0
        for f in dst.decode(video=0):
            stop()
            if count >= len(clip.pts):
                raise Notice(
                    "Extra video frame",
                    "The export added a frame. Reopen the original and try again.",
                )
            if f.pts != clip.pts[count]:
                raise Notice(
                    f"Frame {count + 1} timestamp changed from {clip.pts[count]} to {f.pts}",
                    f"The timing changed at frame {count + 1}. Reopen the original and try again.",
                )
            if reencoded:
                before = next(frames, None)
                if before is None or before.pts != f.pts:
                    raise Notice(
                        f"Source frame {count + 1} unavailable",
                        f"Frame {count + 1} could not be read. Check that the original plays through that point.",
                    )
                uncertain += verify_regions(
                    before, f, clip.boxes(count), block, clip.turns, count
                )
            count += 1
        if count != len(clip.pts):
            raise Notice(
                "Frame count changed",
                "The export lost frames. Reopen the original and try again.",
            )
        # Adjacent PTS pairs determine display spans. Check the last sample
        # separately because an edit list can round stream.duration.
        start = clip.pts[0]
        expected = video_duration(a, count, src.streams.video[0].duration)
        actual = video_duration(b, count, dst.streams.video[0].duration)
        if expected is None or actual is None:
            raise Notice(
                "Missing video sample span",
                "The video length could not be checked. Try a fresh copy.",
            )
        if expected != actual:
            raise Notice(
                f"Last sample end changed from {start + expected} to {start + actual}",
                "The last frame changed length. Try a different copy of the original.",
            )
    return uncertain


def dates(path, stat):
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    if os.name == "nt":
        import msvcrt

        ticks = ctypes.c_longlong(stat.st_birthtime_ns // 100 + 116444736000000000)
        with path.open("r+b") as handle:
            if not ctypes.windll.kernel32.SetFileTime(
                ctypes.c_void_p(msvcrt.get_osfhandle(handle.fileno())),
                ctypes.byref(ticks),
                None,
                None,
            ):
                raise ctypes.WinError()
    elif hasattr(stat, "st_birthtime") and os.sys.platform == "darwin":
        import datetime

        subprocess.run(
            [
                "SetFile",
                "-d",
                datetime.datetime.fromtimestamp(stat.st_birthtime).strftime(
                    "%m/%d/%Y %H:%M:%S"
                ),
                path,
            ],
            check=True,
        )


def rehearse(clip, folder, stop, progress):
    scale, tracks = clip.timeline
    streams = clip.info["streams"]
    risky = (
        scale != 1000
        or len(streams) > 2
        or any(t["edits"] > 1 for t in tracks)
        or any(
            s.get("start_pts", 0) or s.get("codec_tag_string") in ("apac", "mebx")
            for s in streams
        )
    )
    if len(streams) < 2 or not risky:
        return False
    stage(progress, stop, "Checking compatibility")
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        blank = Path(temp) / "blank.mp4"
        target = Path(temp) / ("trial" + clip.path.suffix)
        run(
            stop,
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=s=32x32:r=1:d=1",
            "-c:v",
            "libx264",
            blank,
        )
        for physical in (False, True):
            remux(clip, blank, target, stop, physical, rehearsal=True)
            quicktime.repair(clip.path, target, stop)
            restore_tracks(clip, target, stop)
            try:
                verify_copied(clip, target, stop)
                return physical
            except TrackMismatch:
                if physical:
                    raise
                target.unlink()


def assemble(clip, encoded, target, stop, progress, physical):
    folder = target.parent
    stat = clip.path.stat()
    stage(
        progress,
        stop,
        free_space(folder, stat.st_size + encoded.stat().st_size, "Remuxing"),
    )
    remux(clip, encoded, target, stop, physical)
    progress(0.81)
    # FFmpeg loses the sample description of Apple timed-metadata (mebx) tracks.
    stage(
        progress,
        stop,
        free_space(folder, target.stat().st_size, "Repairing track headers"),
    )
    quicktime.repair(clip.path, target, stop)
    restore_tracks(clip, target, stop)
    progress(0.82)
    stage(progress, stop, "Copying tags")
    quicktime.restore_tags(clip.path, target, stop)


def finish(clip, encoded, target, block, stop, progress, preferred):
    """Add the original tracks and tags, then check the copy."""
    for retry, physical in enumerate((preferred, not preferred)):
        if retry:
            stage(progress, stop, "Recovering timing")
            target.unlink()
        assemble(clip, encoded, target, stop, progress, physical)
        stage(progress, stop, "Verifying tracks and frames")
        progress(0.85)
        try:
            return verify(clip, target, stop, True, block)
        except TrackMismatch:
            if retry:
                raise


def export(clip, block, stop, progress, folder=None, publish=None):
    """Save the copy in pixelated/ next to the original.

    For a job, folder is its covered/ folder. publish moves the finished file to its final name.
    """
    clip.diagnostic = {}
    clip.repair_status = {}
    clip.check_source()
    # Normalize the parent first, including Windows short path aliases.
    folder = folder or clip.path.parent.resolve(strict=True) / "pixelated"
    if (
        folder.is_symlink()
        or folder.is_junction()
        or (folder.exists() and folder.resolve() != folder)
    ):
        raise Notice(
            "Unsafe output directory",
            f"Choose a folder where {folder.name} is a regular folder, not a shortcut or link.",
        )
    folder.mkdir(exist_ok=True)
    final = folder / clip.path.name
    if not publish and final.exists():
        raise FileExistsError("Output exists. Move it before exporting again.")
    revision = clip.revision
    stat = clip.path.stat()
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        target = Path(temp) / final.name
        reencoded = clip.has_edits()
        if reencoded:
            clip.timeline = clip.timeline or quicktime.timeline(clip.path, stop)
            if any(s["codec_type"] == "audio" for s in clip.info["streams"]):
                clip.audio_digest = priming(clip.path, stop)
            encoded = Path(temp) / "encoded.mp4"
            if target == encoded:
                encoded = Path(temp) / "other.mp4"
            free_space(folder, 3 * stat.st_size, "Encoding")
            preferred = rehearse(clip, folder, stop, progress)
            stage(progress, stop, free_space(folder, 3 * stat.st_size, "Encoding"))
            card = encode(clip, encoded, block, stop, progress)
            try:
                uncertain = finish(
                    clip, encoded, target, block, stop, progress, preferred
                )
            except TrackMismatch:
                raise
            except Notice as exc:
                if not card:
                    raise
                # Do not lose the export to a difference that only the card makes.
                clip.diagnostic["gpu"] = str(exc)
                stage(progress, stop, "Encoding")
                target.unlink(missing_ok=True)
                encode(clip, encoded, block, stop, progress, card=False)
                uncertain = finish(
                    clip, encoded, target, block, stop, progress, preferred
                )
            encoded.unlink()
        else:
            stage(progress, stop, free_space(folder, stat.st_size, "Copying"))
            with clip.path.open("rb") as src, target.open("xb") as dst:
                while data := src.read(1024**2):
                    stop()
                    dst.write(data)
                    progress(0.8 * dst.tell() / stat.st_size)
            stage(progress, stop, "Verifying tracks and frames")
            progress(0.85)
            uncertain = verify(clip, target, stop, False, block)
        progress(0.96)
        stage(progress, stop, "Comparing metadata and dates")
        dates(target, stat)
        clip.report.db.close()
        clip.report = Report()
        clip.report.compare(clip.path, target, final, stop)
        stop()
        final_info = probe(target, stop)
        clip.report.stream_tags(clip.info, final_info)
        if uncertain:
            clip.report["Review:Inconclusive mosaic frames"] = [None, uncertain]
        if clip.review():
            clip.report["Review:Uncertain intervals"] = [None, len(clip.review())]
        if (
            reencoded
            and any(
                "DOVI" in item.get("side_data_type", "")
                for item in video(clip.info).get("side_data_list", [])
            )
            and not any(
                "DOVI" in item.get("side_data_type", "")
                for item in video(final_info).get("side_data_list", [])
            )
        ):
            clip.report["HDR:Dolby Vision metadata"] = ["Present", "Dropped"]
        stage(progress, stop, "Publishing verified output")
        written = target.stat()
        if abs(written.st_mtime_ns - stat.st_mtime_ns) > 2_000_000_000 or (
            os.name == "nt"
            and abs(written.st_birthtime_ns - stat.st_birthtime_ns) > 2_000_000_000
        ):
            raise Notice(
                "Filesystem dates changed",
                "The copy could not keep the original file dates. Try a different drive.",
            )
        stop()
        if clip.signature() != clip.stamp or clip.revision != revision:
            raise Notice(
                "Original or edits changed during export",
                "The video or edits changed during export. Reopen the video and check your edits.",
            )
        if publish:
            publish(target)
        elif os.name == "nt":
            target.rename(final)  # Windows rename fails if the destination exists.
        else:
            os.link(target, final)
        clip.status = "Exported"
