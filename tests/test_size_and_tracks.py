"""Bitrate-matched size and Apple timed-metadata (mebx) track repair.

Run: python -m unittest tests.test_size_and_tracks
"""
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

import av

import media
import quicktime


def noop(*_):
    pass


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *args], check=True)


def box(kind, payload):
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def make_mebx(src, dst):
    """Turn the timecode track of src into an Apple "mebx" timed-metadata track, like an iPhone file."""
    data = open(src, "rb").read()
    key = box(b"\0\0\0\1", box(b"keyd", b"mdta" + b"com.apple.quicktime.still-image-time")
              + box(b"dtyp", b"\0\0\0\0\0\0\0\x4d"))
    entry = box(b"mebx", b"\0" * 6 + struct.pack(">H", 1) + box(b"keys", b"\0\0\0\0" + key))
    moov, traks = quicktime.tracks(data)
    hdlr, _, stsd, minf = quicktime.parts(traks[-1])
    path = [moov, traks[-1], traks[-1].child(b"mdia"), minf, minf.child(b"stbl"), stsd]
    data = quicktime._replace(data, path, stsd.children[0].start, stsd.children[0].end, entry)
    moov, traks = quicktime.tracks(data)
    hdlr = quicktime.parts(traks[-1])[0]
    at = hdlr.start + hdlr.header + 8
    data = data[:at] + b"meta" + data[at + 4:]
    moov, traks = quicktime.tracks(data)
    tref = traks[0].child(b"tref")
    if tref is not None:
        data = quicktime._replace(data, [moov, traks[0]], tref.start, tref.end, b"")
    open(dst, "wb").write(data)


def tags(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_tag_string",
                          "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True).stdout
    return out.split()


def data_md5(path, index):
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:{index}", "-c", "copy", "-f",
                           "data", "-"], capture_output=True, check=True).stdout


class MebxRepair(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_remuxed_mebx_track_is_repaired(self):
        tc = self.root / "tc.mov"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=160x120:r=30:d=1", "-f", "lavfi", "-i", "sine=d=1",
               "-c:v", "libx264", "-c:a", "aac", "-timecode", "01:00:00:00", tc)
        src = self.root / "src.mov"
        make_mebx(tc, src)
        self.assertEqual(tags(src)[-1], "data,mebx")
        out = self.root / "out.mov"
        ffmpeg("-copyts", "-i", src, "-map", "0", "-c", "copy", "-copy_unknown", out)
        self.assertEqual(tags(out)[-1], "data,stts")  # the bug: empty sample description
        self.assertEqual(quicktime.repair(src, out), [3])
        self.assertEqual(tags(out), tags(src))
        self.assertEqual(data_md5(out, 2), data_md5(src, 2))
        ffmpeg("-i", out, "-map", "0", "-c", "copy", "-f", "null", "-")
        self.assertEqual(quicktime.repair(src, out), [])  # nothing left to repair

    def test_copy_with_moov_first_is_refused(self):
        fast = self.root / "fast.mov"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=64x48:d=0.2", "-c:v", "libx264", "-movflags", "faststart", fast)
        with self.assertRaises(ValueError):
            quicktime.repair(fast, fast)

    def test_source_with_moov_first_is_read(self):
        tc = self.root / "tc.mov"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=160x120:r=30:d=1", "-c:v", "libx264", "-timecode", "01:00:00:00", tc)
        plain = self.root / "plain.mov"
        make_mebx(tc, plain)
        src = self.root / "src.mov"
        shutil.copyfile(plain, src)
        # ExifTool writes moov in front of mdat, as in many edited camera files.
        subprocess.run(["exiftool", "-q", "-overwrite_original", "-Keys:Make=Apple", str(src)], check=True)
        top = quicktime.parse(open(src, "rb").read())
        self.assertLess([b.kind for b in top].index(b"moov"), [b.kind for b in top].index(b"mdat"))
        out = self.root / "out.mov"
        ffmpeg("-i", src, "-map", "0", "-c", "copy", "-copy_unknown", out)
        self.assertEqual(quicktime.repair(src, out), [2])
        self.assertEqual(tags(out), tags(src))


class BitrateMatch(unittest.TestCase):
    def test_copy_size_close_to_original(self):
        root = Path(tempfile.mkdtemp())
        try:
            src = root / "src.mov"
            ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=2,noise=alls=10:allf=t", "-c:v", "libx265",
                   "-x265-params", "log-level=error", "-b:v", "3M", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1", src)
            clip = media.Clip(src)
            clip.info = media.probe(src, noop)
            with av.open(str(src)) as c:
                clip.pts = [f.pts for f in c.decode(video=0)]
            clip.manual = {i: [(0.3, 0.3, 0.2, 0.2)] for i in range(len(clip.pts))}
            out = root / "enc.mp4"
            media.encode(clip, out, 16, noop, noop)
            ratio = os.path.getsize(out) / os.path.getsize(src)
            self.assertLess(abs(ratio - 1), 0.15, ratio)
        finally:
            shutil.rmtree(root, ignore_errors=True)


class BFrameSourceTiming(unittest.TestCase):
    def test_vfr_source_with_b_frames_exports(self):
        """iPhone HEVC: decode-order durations give a different avg_frame_rate than frame times."""
        root = Path(tempfile.mkdtemp())
        try:
            src = root / "src.mov"
            ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=4", "-vf", "settb=1/600,setpts=N*20-floor(N/7)",
                   "-fps_mode", "passthrough", "-enc_time_base", "1/600", "-c:v", "libx265", "-x265-params",
                   "log-level=error", "-tag:v", "hvc1", "-video_track_timescale", "600", src)
            clip = media.Clip(src)
            clip.info = media.probe(src, noop)
            v = media.video(clip.info)
            # The fixture must show the mismatch: frame rate from decode deltas, not from the duration.
            frames = int(v["nb_frames"])
            self.assertNotEqual(Fraction(v["avg_frame_rate"]), Fraction(frames * 600, int(v["duration_ts"])))
            with av.open(str(src)) as c:
                clip.pts = [f.pts for f in c.decode(video=0)]
            clip.manual = {i: [(0.3, 0.3, 0.2, 0.2)] for i in range(len(clip.pts))}
            encoded, target = root / "enc.mp4", root / "out.mov"
            media.encode(clip, encoded, 16, noop, noop)
            media.remux(clip, encoded, target, noop)
            media.verify(clip, target, noop, True)  # checks each frame time and the duration
            self.assertEqual(media.video(media.probe(target, noop))["duration_ts"], v["duration_ts"])
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
