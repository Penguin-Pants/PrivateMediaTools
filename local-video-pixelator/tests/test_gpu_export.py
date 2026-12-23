"""NVENC selection, exact frame hand-over and the processor fallback.

The last test needs an NVIDIA card. It is skipped elsewhere.
Run: python -m unittest tests.test_gpu_export
"""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np

import media


def noop(*_):
    pass


def card():
    try:
        context = av.CodecContext.create("hevc_nvenc", "w")
        context.width, context.height, context.pix_fmt = 256, 256, "p010le"
        context.time_base = media.Fraction(1, 30)
        context.open()
    except (av.FFmpegError, ValueError):
        return False
    return True


FORMATS = {
    "hevc": ["-c:v", "libx265", "-x265-params", "log-level=error", "-tag:v", "hvc1"],
    "h264": ["-c:v", "libx264"],
}


class GpuExport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def clip(self, codec="hevc", pixels="yuv420p10le", *extra):
        path = self.root / f"{codec}-{pixels}.mov"
        source = "testsrc2=s=320x240:r=30:d=0.5"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source]
            + ["-f", "lavfi", "-i", "sine=d=0.5", "-pix_fmt", pixels]
            + [*FORMATS[codec], *extra, "-b:v", "2M", "-c:a", "aac", str(path)],
            check=True,
        )
        return self.load(path)

    def load(self, path):
        clip = media.Clip(path)
        clip.stamp, clip.info = clip.signature(), media.probe(path, noop)
        with media.open_video(path) as src:
            clip.pts = [f.pts for f in src.decode(video=0)]
        clip.manual = {i: [(0.3, 0.3, 0.3, 0.3)] for i in range(len(clip.pts))}
        clip.status = "Ready"
        self.addCleanup(lambda: clip.report.db.close())
        return clip

    def test_choice(self):
        def pick(codec, pixels, static=()):
            return media.gpu_encoder({"codec_name": codec, "pix_fmt": pixels}, static)

        self.assertEqual(pick("hevc", "yuv420p10le"), ("hevc_nvenc", "p010le"))
        self.assertEqual(pick("h264", "yuvj420p"), ("h264_nvenc", "yuv420p"))
        self.assertIsNone(pick("hevc", "yuv420p10le", ["max-cll=1000,400"]))
        self.assertIsNone(pick("h264", "yuv420p10le"))
        self.assertIsNone(pick("vp9", "yuv420p"))
        with patch.object(av, "codecs_available", set()):
            self.assertIsNone(pick("hevc", "yuv420p10le"))

    def test_frames_keep_every_sample(self):
        random = np.random.default_rng(1)
        for pixels, layout, top in (
            ("yuv420p10le", "p010le", 1024),
            ("yuvj420p", "yuv420p", 256),
        ):
            with self.subTest(pixels):
                # A width that needs padded rows.
                frame = av.VideoFrame(322, 242, pixels)
                for plane in media.samples(frame):
                    plane[:] = random.integers(0, top, plane.shape)
                frame.pts, frame.time_base = 7, media.Fraction(1, 600)
                before = [p.copy() for p in media.samples(frame)]
                result = media.gpu_frame(frame, layout)
                self.assertEqual(result.format.name, layout)
                self.assertEqual((result.pts, result.time_base), (7, frame.time_base))
                if layout == "p010le":
                    luma, chroma = result.planes
                    y, c = (
                        np.frombuffer(p, "<u2").reshape(p.height, -1) >> 6
                        for p in (luma, chroma)
                    )
                    after = [y[:, :322], c[:, 0:322:2], c[:, 1:322:2]]
                else:
                    after = list(media.samples(result))
                for a, b in zip(before, after, strict=True):
                    np.testing.assert_array_equal(a, b)

    def test_processor_finishes_when_the_card_fails(self):
        clip = self.clip()
        seen = []

        def progress(_):
            pass

        progress.stage = seen.append
        real, calls = media.gpu_frame, []

        def reset(frame, layout):
            calls.append(frame.pts)
            if len(calls) == 5:
                raise media.GpuFailed("driver reset")
            return real(frame, layout)

        # Without a card the first frame fails. With one, the fifth does.
        with patch.object(media, "gpu_frame", reset):
            media.export(clip, 24, noop, progress)
        self.assertEqual(clip.status, "Exported")
        at = seen.index("Encoding on the graphics card")
        self.assertEqual(seen[at + 1], "Encoding")
        self.assertTrue(clip.diagnostic["gpu"])

    def test_write_error_does_not_restart_on_the_processor(self):
        clip = self.clip()
        calls = []

        def full(*args):
            calls.append(args[-1])
            raise OSError(28, "No space left on device")

        with patch.object(media, "encode_with", full), self.assertRaises(OSError):
            media.encode(clip, self.root / "out.mp4", 24, noop, noop)
        self.assertEqual(len(calls), 1)

    def without_pixel_shape(self):
        """An iPhone-like source. FFmpeg fixtures always write the pixel shape."""
        clip = self.clip()
        path = self.root / "plain.mov"
        with media.open_video(clip.path) as src, av.open(str(path), "w") as dst:
            out = dst.add_stream("libx265", rate=30)
            out.width, out.height, out.pix_fmt = 320, 240, "yuv420p10le"
            out.codec_context.sample_aspect_ratio = 0
            out.options = {"x265-params": "log-level=error:bframes=0"}
            for i, frame in enumerate(src.decode(video=0)):
                fresh = av.VideoFrame(320, 240, "yuv420p10le")
                pairs = zip(media.samples(frame), media.samples(fresh), strict=True)
                for source, target in pairs:
                    target[:] = source
                fresh.pts, fresh.time_base = i, media.Fraction(1, 30)
                dst.mux(out.encode(fresh))
            dst.mux(out.encode())
        return self.load(path)

    def test_square_pixels_with_and_without_a_label(self):
        clip = self.without_pixel_shape()
        self.assertNotIn("sample_aspect_ratio", media.video(clip.info))
        real = media.encode_with

        def labelled(clip, path, *args):
            real(clip, path, *args)
            # NVENC writes 1:1 for square pixels.
            named = path.with_name("named.mp4")
            subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(path), "-c", "copy", "-bsf:v"]
                + ["hevc_metadata=sample_aspect_ratio=1/1", str(named)],
                check=True,
            )
            named.replace(path)

        with patch.object(media, "encode_with", labelled):
            media.export(clip, 24, noop, noop)
        self.assertEqual(clip.status, "Exported")
        copy = media.probe(self.root / "pixelated" / clip.path.name, noop)
        self.assertEqual(media.video(copy)["sample_aspect_ratio"], "1:1")

    def test_trimmed_video_with_hidden_frames(self):
        whole = self.clip("hevc", "yuv420p", "-g", "8")
        path = self.root / "trimmed.mov"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", "0.13", "-i", str(whole.path)]
            + ["-t", "0.21", "-c", "copy", str(path)],
            check=True,
        )
        clip = self.load(path)
        shown = len(clip.pts)
        self.assertGreater(int(media.video(clip.info)["nb_frames"]), shown)
        media.export(clip, 24, noop, noop)
        self.assertEqual(clip.status, "Exported")
        with media.open_video(self.root / "pixelated" / path.name) as copy:
            self.assertEqual([f.pts for f in copy.decode(video=0)], clip.pts)

    def test_processor_repeats_a_card_copy_that_fails_a_check(self):
        clip = self.clip()
        calls = []
        real, check = media.encode_with, media.verify

        def encode(clip, path, block, stop, progress, codec, layout, hdr=()):
            calls.append(codec)
            real(clip, path, block, stop, progress, "libx265", "yuv420p10le", hdr)

        def verify(*args):
            if len(calls) == 1:
                raise media.Notice("Changed color_range", "Changed")
            return check(*args)

        with (
            patch.object(media, "encode_with", encode),
            patch.object(media, "verify", verify),
        ):
            media.export(clip, 24, noop, noop)
        self.assertEqual(calls, ["hevc_nvenc", "libx265"])
        self.assertEqual(clip.status, "Exported")
        self.assertEqual(clip.diagnostic["gpu"], "Changed color_range")

    def test_diagnostic_names_the_changed_setting(self):
        clip = self.clip()
        media.video(clip.info)["color_range"] = "pc"
        with self.assertRaises(media.Notice):
            media.export(clip, 24, noop, noop)
        self.assertEqual(
            clip.diagnostic["changed_setting"], ["color_range", "pc", "tv"]
        )

    @unittest.skipUnless(card(), "Needs an NVIDIA card with a current driver")
    def test_card_exports_every_supported_format(self):
        hlg = ["-color_trc", "arib-std-b67", "-color_primaries", "bt2020"]
        hlg += ["-colorspace", "bt2020nc"]
        for codec, pixels, extra in (
            ("hevc", "yuv420p10le", hlg),
            ("hevc", "yuv420p", []),
            ("hevc", "yuvj420p", ["-color_range", "pc"]),
            ("h264", "yuv420p", []),
            ("h264", "yuvj420p", ["-color_range", "pc"]),
        ):
            with self.subTest(f"{codec} {pixels}"):
                clip = self.clip(codec, pixels, *extra)
                media.export(clip, 24, noop, noop)
                self.assertEqual(clip.status, "Exported")
                self.assertNotIn("gpu", clip.diagnostic)


if __name__ == "__main__":
    unittest.main()
