"""Lossless native-plane export and checked, no-clobber publication."""

import ctypes
import hashlib
import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np

from mov_metadata import descriptions, restore_mebx
from tracking import Tracker, detect, pixelate, tracking_image, upright


def run(stop, *args):
    with subprocess.Popen(
        args,
        stdout=subprocess.PIPE,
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


def open_video(path):
    # Force the local MOV/MP4 demuxer even for mislabeled input files.
    return av.open(str(path), format="mov", options={"protocol_whitelist": "file"})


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
        raise ValueError("Unsupported display matrix")
    return (angle // 90) % 4


@dataclass
class Clip:
    path: Path
    info: dict = field(default_factory=dict)
    pts: list = field(default_factory=list)
    tracks: list = field(default_factory=list)
    manual: dict = field(default_factory=dict)
    disabled: set = field(default_factory=set)
    status: str = "Queued"
    report: dict = field(default_factory=dict)
    stamp: tuple = ()
    error: str = ""

    def boxes(self, i):
        return [
            t[i] for k, t in enumerate(self.tracks) if k not in self.disabled and i in t
        ] + self.manual.get(i, [])

    def signature(self):
        s = self.path.stat()
        return s.st_size, s.st_mtime_ns, s.st_ino

    @property
    def turns(self):
        return rotation(video(self.info))

    def scan(self, detector, stop, progress):
        self.stamp = self.signature()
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
            raise ValueError("Select a file with one primary video stream")
        tracker = Tracker()
        self.pts.clear()
        with open_video(self.path) as src:
            for i, f in enumerate(src.decode(video=0)):
                stop()
                if f.pts is None or (i and f.pts <= self.pts[-1]):
                    raise ValueError("Missing or non-monotonic timestamps")
                self.pts.append(f.pts)
                rgb = upright(f, self.turns)
                tracker.add(
                    i,
                    detect(detector, rgb),
                    tracking_image(rgb),
                    float(f.pts * f.time_base),
                )
                progress(min(0.99, (i + 1) / int(v.get("nb_frames", i + 2))))
        if not self.pts:
            raise ValueError("No video frames")
        self.tracks = tracker.finish(len(self.pts))
        self.status = "Ready"

    def track_forward(self, start, stop, progress):
        """Promote one correction to a track only after tracking succeeds."""
        if self.signature() != self.stamp:
            raise ValueError("Original changed. Scan again.")
        seed = self.manual[start][-1]
        tracker = Tracker()
        tracker.scene_start = start
        with open_video(self.path) as src:
            src.seek(self.pts[start], stream=src.streams.video[0], backward=True)
            i = start
            for f in src.decode(video=0):
                stop()
                if f.pts < self.pts[start]:
                    continue
                if i >= len(self.pts) or f.pts != self.pts[i]:
                    raise ValueError("Frame unavailable. Scan again.")
                tracker.add(
                    i,
                    [seed] if i == start else [],
                    tracking_image(upright(f, self.turns)),
                    float(f.pts * f.time_base),
                )
                progress((i - start + 1) / (len(self.pts) - start))
                if not tracker.active:
                    break
                i += 1
        stop()
        if not tracker.tracks or len(tracker.tracks[0]) < 2:
            raise ValueError("Could not extend this box. The original box was kept.")
        track = tracker.tracks[0]
        self.tracks.append(track)
        self.manual[start].pop()
        return max(track)

    def preview(self, i, block):
        if not 0 <= i < len(self.pts):
            raise ValueError("Invalid frame")
        if self.signature() != self.stamp:
            raise ValueError("Original changed. Scan again.")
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
        raise ValueError("Frame unavailable")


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


def samples(frame):
    digest = hashlib.sha256()
    for plane, comp in zip(frame.planes, frame.format.components):
        rows = np.ndarray(
            (plane.height, plane.width * ((comp.bits + 7) // 8)),
            np.uint8,
            buffer=plane,
            strides=(plane.line_size, 1),
        )
        digest.update(np.ascontiguousarray(rows))
    return digest.digest()


def payloads(path, stop):
    with open_video(path) as container:
        streams = [
            s for s in container.streams if s.index != container.streams.video[0].index
        ]
        if not streams:
            return []
        hashes = {s.index: hashlib.sha256() for s in streams}
        for packet in container.demux(*streams):
            stop()
            if packet.size:
                digest = hashes[packet.stream.index]
                digest.update(packet.size.to_bytes(8, "big"))
                digest.update(packet)
        return [v.digest() for v in hashes.values()]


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


def encode(clip, path, block, stop, progress):
    v = video(clip.info)
    expected = []
    if v.get("field_order", "progressive") not in ("progressive", "unknown"):
        raise ValueError("Interlaced export is unsupported")
    codec = {
        "h264": "libx264",
        "hevc": "libx265",
        "av1": "libaom-av1",
        "vp9": "libvpx-vp9",
    }.get(v["codec_name"])
    if not codec or not re.fullmatch(r"yuvj?(420|422|444)p(10le|12le)?", v["pix_fmt"]):
        raise ValueError(
            f"Unsupported lossless export: {v['codec_name']} / {v['pix_fmt']}"
        )
    with open_video(clip.path) as src, av.open(str(path), "w") as dst:
        source = src.streams.video[0]
        tb = source.time_base
        duration = video_duration(v, len(clip.pts), source.duration)
        out = dst.add_stream(codec, rate=source.average_rate or source.guessed_rate)
        out.width, out.height, out.pix_fmt = source.width, source.height, v["pix_fmt"]
        out.time_base = out.codec_context.time_base = tb
        if source.sample_aspect_ratio:
            out.codec_context.sample_aspect_ratio = source.sample_aspect_ratio
        for key in ("color_range", "color_primaries", "color_trc", "colorspace"):
            setattr(out.codec_context, key, getattr(source.codec_context, key))
        if codec == "libx264":
            out.options = {"preset": "fast", "qp": "0", "bf": "0"}
        elif codec == "libx265":
            out.options = {
                "preset": "fast",
                "x265-params": ":".join(
                    [
                        "lossless=1:bframes=0:log-level=error:pools=2",
                        *hdr(clip.path, stop),
                    ]
                ),
            }
        elif codec == "libaom-av1":
            out.options = {"crf": "0", "b": "0", "cpu-used": "6", "lag-in-frames": "0"}
        else:
            out.options = {"lossless": "1", "lag-in-frames": "0", "cpu-used": "4"}
        durations = {}

        def mux(packets):
            for packet in packets:
                stop()
                packet.duration = durations.pop(packet.pts)
                dst.mux(packet)

        for i, f in enumerate(src.decode(video=0)):
            stop()
            if (
                f.pts != clip.pts[i]
                or f.format.name != out.pix_fmt
                or (f.width, f.height) != (out.width, out.height)
            ):
                raise ValueError("Video format or timing changed")
            # Never mutate a decoder reference frame used by subsequent frames.
            f.make_writable()
            pixelate(f, clip.boxes(i), block, clip.turns)
            expected.append(samples(f))
            f.pict_type = 0
            durations[f.pts] = (
                clip.pts[i + 1] - f.pts
                if i + 1 < len(clip.pts)
                else ((duration + clip.pts[0] - f.pts) if duration else f.duration)
            )
            mux(out.encode(f))
            progress(0.8 * (i + 1) / len(clip.pts))
        mux(out.encode())
    return expected


def remux(clip, encoded, target, stop):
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
        tag,
        "-avoid_negative_ts",
        "disabled",
        "-video_track_timescale",
        str(Fraction(v["time_base"]).denominator),
        "-movflags",
        "use_metadata_tags",
        target,
    )


def metadata(path, stop):
    tags = json.loads(
        run(
            stop,
            "exiftool",
            "-api",
            "LargeFileSupport=1",
            "-j",
            "-G1:4",
            "-a",
            "-s",
            "-n",
            "-ee",
            path,
        )
    )[0]
    tags.pop("SourceFile", None)
    return tags


def verify(clip, target, stop, expected):
    after = probe(target, stop)
    a, b = video(clip.info), video(after)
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
        if a.get(k) != b.get(k):
            raise ValueError(f"Changed {k}: {a.get(k)} → {b.get(k)}")
    if rotation(a) != rotation(b):
        raise ValueError("Rotation changed")

    def tracks(data):
        return [
            (s["codec_type"], s.get("codec_name", s.get("codec_tag_string")))
            for s in data["streams"]
        ]

    if tracks(clip.info) != tracks(after):
        raise ValueError(
            f"Stream layout changed from {tracks(clip.info)} to {tracks(after)}"
        )
    if clip.info["chapters"] != after["chapters"]:
        raise ValueError("Chapter table changed")
    if (
        expected
        and a["codec_name"] in {"hevc", "av1", "vp9"}
        and hdr(clip.path, stop) != hdr(target, stop)
    ):
        raise ValueError("HDR10 mastering or content light metadata changed")
    if payloads(clip.path, stop) != payloads(target, stop):
        raise ValueError("A copied stream payload changed")
    with open_video(target) as dst:
        count = 0
        for f in dst.decode(video=0):
            stop()
            if f.pts != clip.pts[count]:
                raise ValueError(f"Frame {count + 1} timestamp changed")
            if expected and samples(f) != expected[count]:
                raise ValueError(
                    f"Lossless sample verification failed at frame {count + 1}"
                )
            count += 1
        if count != len(clip.pts):
            raise ValueError("Frame count changed")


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


def export(clip, block, stop, progress):
    if clip.signature() != clip.stamp:
        raise ValueError("Original changed. Scan again.")
    # Normalize the parent first, including Windows short path aliases.
    folder = clip.path.parent.resolve(strict=True) / "pixelated"
    if (
        folder.is_symlink()
        or folder.is_junction()
        or (folder.exists() and folder.resolve() != folder)
    ):
        raise ValueError("Unsafe output directory")
    folder.mkdir(exist_ok=True)
    final = folder / clip.path.name
    if final.exists():
        raise FileExistsError("Output exists. Move it before exporting again.")
    stat = clip.path.stat()
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        expected = []
        originals = []
        target = Path(temp) / final.name
        if any(k not in clip.disabled for k in range(len(clip.tracks))) or any(
            clip.manual.values()
        ):
            encoded = Path(temp) / "encoded.mp4"
            if target == encoded:
                encoded = Path(temp) / "other.mp4"
            streams = clip.info["streams"]
            if any(s.get("codec_tag_string") == "mebx" for s in streams):
                originals = descriptions(clip.path, streams)
            expected = encode(clip, encoded, block, stop, progress)
            remux(clip, encoded, target, stop)
            if originals:
                restore_mebx(target, streams, originals)
            run(
                stop,
                "exiftool",
                "-api",
                "LargeFileSupport=1",
                "-overwrite_original",
                "-TagsFromFile",
                clip.path,
                "-all:all",
                "-Keys:all",
                "-UserData:all",
                "-ItemList:all",
                "-QuickTime:CreateDate",
                "-QuickTime:ModifyDate",
                target,
            )
        else:
            with clip.path.open("rb") as src, target.open("xb") as dst:
                while data := src.read(1024**2):
                    stop()
                    dst.write(data)
                    progress(0.8 * dst.tell() / stat.st_size)
        if originals and descriptions(target, streams) != originals:
            raise ValueError("Timed metadata descriptions changed")
        progress(0.85)
        verify(clip, target, stop, expected)
        dates(target, stat)
        before, after = metadata(clip.path, stop), metadata(target, stop)
        after["System:FileName"] = final.name
        after["System:Directory"] = str(folder)
        clip.report = {
            k: [before.get(k), after.get(k)]
            for k in sorted(before.keys() | after.keys())
            if before.get(k) != after.get(k)
        }
        stop()
        if clip.signature() != clip.stamp:
            raise ValueError("Original changed during export")
        if os.name == "nt":
            target.rename(final)  # Windows rename fails if the destination exists.
        else:
            os.link(target, final)
        clip.status = "Exported"
