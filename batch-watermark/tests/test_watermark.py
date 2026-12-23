import io
import re
import struct
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import fixtures as fx
import numpy
import pillow_heif
from PIL import Image, ImageOps

import dates
import heif_edit
import watermark

SETTINGS = {**watermark.DEFAULTS, "opacity": 100}


def stamp(logo=None, **settings):
    return watermark.Stamp(watermark.read_logo(logo or fx.logo_png()), {**SETTINGS, **settings})


def pixels(im):
    return numpy.asarray(im.convert("RGB")).astype(int)


class PlaceTests(unittest.TestCase):
    def test_portrait_and_landscape_get_an_equal_logo(self):
        for size in ((4000, 3000), (3000, 4000)):
            x, y, w, h = watermark.place(*size, 200, 100, SETTINGS)
            self.assertEqual((w, h), (750, 375))
            self.assertEqual((size[0] - x - w, size[1] - y - h), (90, 90))

    def test_the_logo_is_always_inside(self):
        for size in ((10, 4000), (4000, 10), (1, 1), (333, 777)):
            for logo in ((1, 900), (900, 1), (50, 50)):
                for amount in (1, 100):
                    for at in (0, 0.37, 1):
                        x, y, w, h = watermark.place(*size, *logo, {**SETTINGS, "size": amount, "margin": 25, "x": at, "y": at})
                        self.assertTrue(0 <= x and x + w <= size[0] and 0 <= y and y + h <= size[1], (size, logo, amount))

    def test_bad_settings_are_refused(self):
        self.assertEqual(watermark.check_settings({**SETTINGS, "other": 1}), SETTINGS)
        for bad in ({"size": 0}, {"size": float("nan")}, {"x": 1.1}, {"opacity": "50"}, {"margin": True}):
            with self.assertRaises(ValueError):
                watermark.check_settings({**SETTINGS, **bad})


class LogoTests(unittest.TestCase):
    def test_bad_logos_have_a_clear_message(self):
        for data in (b"", b"<svg/>", fx.logo_png()[:60], fx.jpeg(fx.scene(9, 9))):
            with self.assertRaisesRegex(ValueError, "PNG or SVG"):
                watermark.read_logo(data)
        with self.assertRaisesRegex(ValueError, "transparent"):
            watermark.read_logo(fx.logo_png(color=(0, 0, 0, 0)))

    def test_large_and_palette_logos(self):
        self.assertEqual(watermark.read_logo(fx.logo_png((9000, 90))).size, (4096, 41))
        self.assertEqual(watermark.read_logo(fx.png(mode="P")).mode, "RGBA")


class PhotoCase(unittest.TestCase):
    def check_picture(self, before, after, tolerance, settings=SETTINGS):
        """The logo is at its place and the rest of the picture is the same."""
        self.assertEqual(before.size, after.size)
        x, y, w, h = watermark.place(*before.size, 200, 100, settings)
        old, new = pixels(before), pixels(after)
        middle = new[y + h // 2 - 5:y + h // 2 + 5, x + w // 2 - 5:x + w // 2 + 5].mean(axis=(0, 1))
        self.assertLess(abs(middle - (255, 0, 0)).max(), 12, middle)
        difference = abs(old - new).max(axis=2)
        difference[max(0, y - 16):y + h + 16, max(0, x - 16):x + w + 16] = 0
        self.assertLessEqual(difference.max(), tolerance)


class JpegTests(PhotoCase):
    def test_every_orientation(self):
        for orientation in range(1, 9):
            for subsampling in (0, 2):
                source = fx.jpeg(fx.scene(603, 401), exif=fx.exif(orientation), subsampling=subsampling)
                out = watermark.mark_jpeg(source, stamp(x=0, y=1))
                images = [ImageOps.exif_transpose(Image.open(io.BytesIO(d))) for d in (source, out)]
                self.check_picture(*images, 0, {**SETTINGS, "x": 0})

    def test_all_metadata_and_the_second_picture_stay(self):
        source, gain = fx.hdr_jpeg()
        self.assertEqual(fx.second_picture(source), gain)
        out = watermark.mark_jpeg(source, stamp())
        self.assertEqual(fx.second_picture(out), gain)
        old, new = (watermark.jpeg_parts(d)[0] for d in (source, out))
        meta = [[(m, p) for m, p, _ in segs if watermark.is_meta(m)] for segs in (old, new)]
        self.assertEqual([m for m, _ in meta[0]], [m for m, _ in meta[1]])
        for (_, a), (_, b) in zip(*meta):
            if not a.startswith((b"Exif", b"MPF")):
                self.assertEqual(a, b)

    def test_only_the_exif_preview_changes(self):
        source, _ = fx.hdr_jpeg()
        raw, new = (Image.open(io.BytesIO(d)).info["exif"] for d in (source, watermark.mark_jpeg(source, stamp())))
        start = raw.index(b"\xff\xd8\xff")
        self.assertEqual(len(raw), len(new))
        self.assertEqual(raw[:start - 8], new[:start - 8])  # the 8 bytes hold the length of the preview
        small = Image.open(io.BytesIO(new[start:]))
        self.assertEqual(small.size, (160, 120))
        # The logo is at the bottom right of the upright photo, which is the top right in the file.
        x, y, w, h = watermark.place(120, 160, 200, 100, SETTINGS)
        upright = small.transpose(Image.Transpose.ROTATE_270)
        self.assertGreater(pixels(upright)[y + h // 2, x + w // 2][0], 220)

    def test_blocks_outside_the_logo_are_identical(self):
        source = fx.jpeg(fx.scene(640, 480), subsampling=2)
        out = watermark.mark_jpeg(source, stamp())
        self.check_picture(Image.open(io.BytesIO(source)), Image.open(io.BytesIO(out)), 0)

    def test_jpeglib_never_works_on_two_photos(self):
        # Two threads in jpeglib damage the memory of the process. That does not show in each run, so count the threads.
        source, active, most = fx.jpeg(fx.scene(200, 100)), [], []
        real = watermark.jpeglib.read_spatial

        def slow(path):
            active.append(path)
            most.append(len(active))
            time.sleep(0.05)
            active.pop()
            return real(path)
        with mock.patch.object(watermark.jpeglib, "read_spatial", slow), ThreadPoolExecutor(3) as pool:
            made = list(pool.map(lambda _: watermark.mark_jpeg(source, stamp()), range(6)))
        self.assertEqual((max(most), len(set(made))), (1, 1))

    def test_gray_photo(self):
        source = fx.jpeg(fx.scene(640, 480, "L"))
        out = Image.open(io.BytesIO(watermark.mark_jpeg(source, stamp())))
        self.assertEqual(out.mode, "L")
        x, y, w, h = watermark.place(640, 480, 200, 100, SETTINGS)
        self.assertLess(abs(int(out.getpixel((x + w // 2, y + h // 2))) - 76), 4)

    def test_unsupported_and_damaged_files_are_refused(self):
        cmyk = fx.jpeg(Image.new("CMYK", (64, 64)))
        good = fx.jpeg(fx.scene(64, 64))
        with self.assertRaisesRegex(ValueError, "CMYK"):
            watermark.mark_jpeg(cmyk, stamp())
        for bad in (b"", good[:200], good[:-2], b"GIF89a"):
            with self.assertRaisesRegex(ValueError, "No copy was written"):
                watermark.mark_jpeg(bad, stamp())

    def test_colors_follow_the_profile_of_the_photo(self):
        # A profile with red and blue exchanged makes a wrong conversion easy to see.
        profile = bytearray(fx.SRGB)
        at = {profile[132 + 12 * n:136 + 12 * n].decode(): 132 + 12 * n for n in range(struct.unpack_from(">I", profile, 128)[0])}
        r, b = at["rXYZ"], at["bXYZ"]
        profile[r + 4:r + 12], profile[b + 4:b + 12] = profile[b + 4:b + 12], profile[r + 4:r + 12]
        source = fx.jpeg(fx.scene(640, 480), icc_profile=bytes(profile), subsampling=0)
        out = Image.open(io.BytesIO(watermark.mark_jpeg(source, stamp())))
        x, y, w, h = watermark.place(640, 480, 200, 100, SETTINGS)
        red, _, blue = out.getpixel((x + w // 2, y + h // 2))
        self.assertGreater(blue, 230)
        self.assertLess(red, 30)


class PngTests(PhotoCase):
    def test_lossless_with_all_chunks(self):
        source = fx.png(mode="RGB")
        out = watermark.mark_png(source, stamp())
        self.check_picture(Image.open(io.BytesIO(source)), Image.open(io.BytesIO(out)), 0)
        keep = [[c for c in watermark.png_chunks(d) if c[0] not in (b"IDAT", b"IHDR")] for d in (source, out)]
        self.assertEqual(*keep)

    def test_the_logo_shows_on_transparent_pixels(self):
        out = Image.open(io.BytesIO(watermark.mark_png(fx.png(), stamp())))
        x, y, w, h = watermark.place(500, 400, 200, 100, SETTINGS)
        self.assertEqual(out.getpixel((x + w // 2, y + h // 2)), (255, 0, 0, 255))
        self.assertEqual(out.getpixel((5, 5))[3], 128)

    def test_a_transparent_color_does_not_hide_the_logo(self):
        logo = fx.logo_png(color=(0, 0, 0, 255))
        for mode, key in (("RGB", (0, 0, 0)), ("L", 0), ("1", 0)):
            buf = io.BytesIO()
            Image.new(mode, (400, 300), key).save(buf, "PNG", transparency=key)
            out = Image.open(io.BytesIO(watermark.mark_png(buf.getvalue(), stamp(logo)))).convert("RGBA")
            x, y, w, h = watermark.place(400, 300, 200, 100, SETTINGS)
            self.assertEqual(out.getpixel((x + w // 2, y + h // 2)), (0, 0, 0, 255), mode)
            self.assertEqual(out.getpixel((5, 5))[3], 0, mode)

    def test_palette_and_gray(self):
        for mode in ("P", "L", "1", "LA"):
            source = fx.png(mode=mode)
            out = Image.open(io.BytesIO(watermark.mark_png(source, stamp())))
            self.assertEqual(out.text["Comment"], "keep me")
            self.assertEqual(pixels(out)[0, 0].tolist(), pixels(Image.open(io.BytesIO(source)))[0, 0].tolist())

    def test_unsupported_files_are_refused(self):
        buf = io.BytesIO()
        Image.fromarray(numpy.zeros((20, 20), "uint16")).save(buf, "PNG")
        with self.assertRaisesRegex(ValueError, "16 bits"):
            watermark.mark_png(buf.getvalue(), stamp())
        buf = io.BytesIO()
        fx.scene(20, 20).save(buf, "PNG", save_all=True, append_images=[fx.scene(20, 20).rotate(90)])
        with self.assertRaisesRegex(ValueError, "Animated"):
            watermark.mark_png(buf.getvalue(), stamp())


class HeicTests(PhotoCase):
    def upright(self, data):
        return Image.open(io.BytesIO(data)).convert("RGB")

    def test_tiles_turns_and_mirrors(self):
        for options in ({}, {"turn": 1}, {"turn": 2}, {"turn": 3}, {"mirror": 1}, {"mirror": 4}, {"turn": 1, "mirror": 1}, {"tile": 0}):
            with self.subTest(options):
                source = fx.heic(**options)
                out = watermark.mark_heif(source, stamp())
                # A changed tile is compressed again, so its other pixels can change a little.
                self.check_picture(self.upright(source), self.upright(out), 12)

    def test_everything_else_in_the_file_stays(self):
        source = fx.heic(turn=3)
        old, new = heif_edit.Heif(source), heif_edit.Heif(watermark.mark_heif(source, stamp()))
        changed = {k for k in old.items if old.items[k] != new.items[k]}
        tiles = new.tiles()[2]
        self.assertTrue(changed & set(tiles))
        self.assertLess(len(changed & set(tiles)), len(tiles))
        self.assertEqual(changed - set(tiles), set(new.thumbnails()))
        self.assertEqual(old.refs, new.refs)
        for item in old.items:
            if item not in changed:
                self.assertEqual(old.properties(item), new.properties(item))
        infos = [Image.open(io.BytesIO(d)).info for d in (source, new.write())]
        for key in ("exif", "xmp", "icc_profile"):
            self.assertTrue(infos[0][key])
            self.assertEqual(infos[0][key], infos[1][key], key)
        self.assertEqual(*(list(i["aux"]) for i in infos))
        self.assertIn("hdrgainmap", str(infos[1]["aux"]))

    def test_the_preview_gets_the_logo(self):
        data = watermark.mark_heif(fx.heic(), stamp())
        file = heif_edit.Heif(data)
        file.meta = [(k, struct.pack(">IH", 0, file.thumbnails()[0]) if k == b"pitm" else b) for k, b in file.meta]
        small = self.upright(file.write())
        x, y, w, h = watermark.place(*small.size, 200, 100, SETTINGS)
        self.assertGreater(pixels(small)[y + h // 2, x + w // 2][0], 220)

    def test_unsupported_files_are_refused(self):
        buf = io.BytesIO()
        pillow_heif.from_bytes("RGB;16", (64, 64), bytes(64 * 64 * 6)).save(buf, quality=50, bit_depth=10)
        clear = io.BytesIO()
        Image.new("RGBA", (64, 64), (0, 0, 0, 0)).save(clear, "HEIF")
        source = fx.heic(extra=False)
        for bad in (buf.getvalue(), clear.getvalue(), source + heif_edit.box(b"moov", b"")):
            with self.assertRaisesRegex(ValueError, "not supported"):
                watermark.mark_heif(bad, stamp())


class PreviewTests(unittest.TestCase):
    def test_size_is_that_of_the_upright_photo(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a"
            for data, size in ((fx.hdr_jpeg(6)[0], (600, 800)), (fx.hdr_jpeg(1)[0], (800, 600)),
                               (fx.heic(turn=1), (700, 1100)), (fx.png(), (500, 400))):
                path.write_bytes(data)
                kind, body, width, height = watermark.preview(path, 300)
                self.assertEqual((width, height), size)
                im = Image.open(io.BytesIO(body))
                self.assertEqual(max(im.size), 300)
                self.assertEqual(im.width > im.height, width > height)


class DateTests(unittest.TestCase):
    def test_parse(self):
        base = 1714972089 * 10 ** 9
        self.assertEqual(dates.parse("2024:05:06 07:08:09", "+02:00"), base)
        self.assertEqual(dates.parse("2024-05-06T05:08:09.250Z"), base + 250_000_000)
        self.assertEqual(dates.parse("2024:05:06 07:08:09", "+02:00", "25"), base + 250_000_000)
        self.assertIsNotNone(dates.parse("2024:05:06 07:08:09"))
        for bad in (None, "", "0000:00:00 00:00:00", "2024:13:01 00:00:00", re.sub("0", "x", "2020")):
            self.assertIsNone(dates.parse(bad))


if __name__ == "__main__":
    unittest.main()
