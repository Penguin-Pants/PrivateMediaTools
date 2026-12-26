"""Tests for pixelator_server.py (plan 11).

Run: .venv/bin/python -m unittest tests.test_pixelator_server -v
"""
import base64
import datetime
import gzip
import hashlib
import http.client
import importlib.util
import io
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import warnings
from pathlib import Path
from unittest import mock

warnings.filterwarnings("ignore")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import jpeglib  # noqa: E402
import numpy  # noqa: E402
import piexif  # noqa: E402
import pillow_heif  # noqa: E402
from PIL import Image, ImageDraw, ImageOps  # noqa: E402
from PIL.PngImagePlugin import PngInfo  # noqa: E402

import dates
import face_detection
import heic_grid
import jobfile
import make_fixtures as fx  # noqa: E402
import pixelator_server as ps  # noqa: E402

pillow_heif.register_heif_opener()

FACE_BOX = {"x": 230, "y": 0, "w": 70, "h": 70, "n": 12, "shape": "rect"}
INVERSE = {6: Image.Transpose.ROTATE_90, 8: Image.Transpose.ROTATE_270, 3: Image.Transpose.ROTATE_180}


def stored_mask(box, orientation, stored_size):
    w, h = stored_size
    up = (h, w) if orientation in (5, 6, 7, 8) else (w, h)
    m = Image.new("L", up, 0)
    ImageDraw.Draw(m).rectangle((box["x"], box["y"], box["x"] + box["w"] - 1, box["y"] + box["h"] - 1), fill=255)
    if orientation in INVERSE:
        m = m.transpose(INVERSE[orientation])
    return numpy.asarray(m) > 0


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fake_setter(calls):
    return lambda *args: calls.append(args)


def luminance_std(im, box):
    return float(numpy.asarray(im.convert("L").crop(box), dtype=float).std())


def footprint_has(mask, by, bx, fh, fw):
    return bool(mask[by * fh:(by + 1) * fh, bx * fw:(bx + 1) * fw].any())


class DetectionTest(unittest.TestCase):
    def test_multiple_faces_and_letterbox(self):
        image = Image.new("RGB", (640, 260))
        for x in (0, 320):
            image.paste(fx.cartoon(), (x, 0))
        with mock.patch("socket.socket.connect", side_effect=AssertionError("network")):
            boxes = sorted(face_detection.detect(image, 200))
        self.assertEqual(len(boxes), 2)
        for (x, y, w, h), center in zip(boxes, (160, 480)):
            self.assertTrue(0 <= x < center < x+w <= 640)
            self.assertTrue(0 <= y < 130 < y+h <= 260)
        self.assertEqual(len(face_detection.detect(image, 1)), 1)
        self.assertEqual(face_detection.detect(Image.new("RGB", (320, 260)), 200), [])

    def test_small_faces_in_a_phone_photo(self):
        # Faces about 80 to 600 px wide in a 12 MP photo, both orientations.
        for size in ((4032, 3024), (3024, 4032)):
            image = Image.new("RGB", size, (120, 130, 140))
            placed = []
            x = 40
            for width in (160, 240, 400):
                for y in (60, 1010, size[1] - 420):  # the middle row is near tile edges
                    face = fx.cartoon().resize((width, width * 260 // 320))
                    image.paste(face, (x, y))
                    placed.append((x + width // 2, y + face.height // 2))
                x += width + 330
            big = fx.cartoon().resize((1200, 975))
            image.paste(big, (size[0] - 1240, 1500))
            placed.append((size[0] - 640, 1987))
            boxes = face_detection.detect(image, 200)
            for cx, cy in placed:
                hits = [b for b in boxes if b[0] < cx < b[0] + b[2] and b[1] < cy < b[1] + b[3]]
                self.assertTrue(hits, (size, cx, cy))
            self.assertLessEqual(len(boxes), len(placed) + 2)  # a few extra boxes are accepted (D-023)

    def test_upright_preview_and_manual_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            photo = Path(folder) / "turned.jpg"
            fx.cartoon().transpose(Image.Transpose.ROTATE_90).save(photo, exif=fx.phone_exif())
            result = {}
            ps.display_png(photo, result)
            self.assertEqual(len(result["faces"]), 1)
            with mock.patch("face_detection.detect", side_effect=ImportError) as detect:
                ps.display_png(photo)
                detect.assert_not_called()
                preview = ps.display_png(photo, result)
                self.assertIsNone(result["faces"])
                self.assertEqual(Image.open(io.BytesIO(preview)).size, (320, 260))


class ServerCoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        fx.make_fixtures(self.folder)
        self.calls = []
        self.out = self.folder / "pixelated"

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, name, boxes):
        ps.save_copy(self.folder, name, boxes, setter=fake_setter(self.calls))
        return self.out / name

    def test_list_images(self):
        items = {i["name"]: i["type"] for i in ps.list_images(self.folder)}
        self.assertEqual(items, {"IMG_10.JPG": "jpeg", "IMG_2.jpg": "jpeg", "Zebra.PNG": "png",
                                 "phone.HEIC": "heif", "rotated_phone.jpeg": "jpeg", "screenshot.png": "png"})

    def test_display_png_is_upright(self):
        for name in ("rotated_phone.jpeg", "phone.HEIC"):
            im = Image.open(io.BytesIO(ps.display_png(self.folder / name)))
            self.assertEqual(im.format, "PNG")
            self.assertEqual(im.size, (300, 400), name)
        im = Image.open(io.BytesIO(ps.display_png(self.folder / "rotated_phone.jpeg")))
        self.assertEqual(im.info.get("icc_profile"), fx.SRGB)
        pal = Image.new("P", (10, 10), 1)
        pal.putpalette([255, 0, 0, 0, 255, 0] + [0] * 762)
        pal.putpixel((0, 0), 0)
        pal.save(self.folder / "pal.png", transparency=0)
        im = Image.open(io.BytesIO(ps.display_png(self.folder / "pal.png")))
        self.assertEqual(im.mode, "RGBA")
        self.assertEqual(im.getpixel((0, 0))[3], 0)
        self.assertEqual(im.getpixel((5, 5))[3], 255)

    def test_validate_boxes(self):
        bad = [
            [dict(FACE_BOX, shape="star")], [dict(FACE_BOX, n=2)], [dict(FACE_BOX, n=65)],
            [dict(FACE_BOX, w=0)], [dict(FACE_BOX, x=float("nan"))], "x", [FACE_BOX] * 201,
        ]
        for value in bad:
            with self.assertRaises(ValueError) as ctx:
                ps.validate_boxes(value)
            self.assertEqual(str(ctx.exception), "bad boxes")
        self.assertEqual(ps.validate_boxes([FACE_BOX]), [FACE_BOX])

    def test_reject_empty_and_mixed_invalid_masks(self):
        image = Image.new("RGB", (20, 20))
        edge = dict(FACE_BOX, x=-5, y=0, w=10, h=10, shape="rect")
        self.assertEqual(ps.pixelate(image, [edge])[1].getbbox(), (0, 0, 5, 10))
        for boxes in ([], [dict(edge, x=20)], [edge, dict(edge, y=-10)]):
            with self.assertRaises(ValueError):
                ps.pixelate(image, boxes)

    def test_pixelation_rule(self):
        src = numpy.asarray(Image.open(self.folder / "Zebra.PNG"))
        out = numpy.asarray(Image.open(self.save("Zebra.PNG", [{"x": 10, "y": 10, "w": 120, "h": 60, "n": 12,
                                                                "shape": "rect"}])))
        for cy in range(6):
            for cx in range(12):
                cell = out[10 + cy * 10:20 + cy * 10, 10 + cx * 10:20 + cx * 10].reshape(-1, 3)
                self.assertEqual(len(numpy.unique(cell, axis=0)), 1, (cx, cy))
        mask = numpy.zeros(src.shape[:2], bool)
        mask[10:70, 10:130] = True
        self.assertTrue((out[~mask] == src[~mask]).all())

    def test_ellipse_corner_untouched(self):
        src = numpy.asarray(Image.open(self.folder / "Zebra.PNG")).astype(int)
        out = numpy.asarray(Image.open(self.save("Zebra.PNG", [{"x": 10, "y": 10, "w": 120, "h": 60, "n": 12,
                                                                "shape": "ellipse"}]))).astype(int)
        self.assertTrue((out[10, 10] == src[10, 10]).all())
        cell = src[40:50, 70:80].reshape(-1, 3).mean(axis=0)
        self.assertTrue((abs(out[40, 70] - cell) <= 2).all(), (out[40, 70], cell))

    def test_jpeg_untouched_blocks_identical(self):
        out = self.save("rotated_phone.jpeg", [FACE_BOX])
        a = jpeglib.read_dct(str(self.folder / "rotated_phone.jpeg"))
        b = jpeglib.read_dct(str(out))
        self.assertTrue((a.qt == b.qt).all())
        self.assertEqual(a.samp_factor.tolist(), b.samp_factor.tolist())
        mask = stored_mask(FACE_BOX, 6, (400, 300))
        mask = numpy.pad(mask, ((0, 16), (0, 16)))
        vmax, hmax = a.samp_factor[:, 0].max(), a.samp_factor[:, 1].max()
        changed_y = False
        for ci, comp in enumerate(("Y", "Cb", "Cr")):
            fh = 8 * vmax // a.samp_factor[ci][0]
            fw = 8 * hmax // a.samp_factor[ci][1]
            ca, cb = getattr(a, comp), getattr(b, comp)
            for by in range(ca.shape[0]):
                for bx in range(ca.shape[1]):
                    same = (ca[by, bx] == cb[by, bx]).all()
                    if not footprint_has(mask, by, bx, fh, fw):
                        self.assertTrue(same, (comp, by, bx))
                    elif comp == "Y" and not same:
                        changed_y = True
        self.assertTrue(changed_y)
        sa = numpy.asarray(Image.open(self.folder / "rotated_phone.jpeg")).astype(int)
        sb = numpy.asarray(Image.open(out)).astype(int)
        m = stored_mask(FACE_BOX, 6, (400, 300))
        far = numpy.ones_like(m)
        ys, xs = numpy.nonzero(m)
        far[max(0, ys.min() - 16):ys.max() + 17, max(0, xs.min() - 16):xs.max() + 17] = False
        self.assertTrue((sa[far] == sb[far]).all())

    def test_jpeg_metadata_unchanged(self):
        out = self.save("rotated_phone.jpeg", [FACE_BOX])
        src_b, out_b = (self.folder / "rotated_phone.jpeg").read_bytes(), out.read_bytes()

        def kept(segs):
            return [(m, p) for m, p in segs if (0xE0 <= m <= 0xEF or m == 0xFE)
                    and not (m == 0xE1 and (p.startswith(b"Exif\0\0") or p.startswith(b"http://ns.adobe.com/xap/1.0/")))
                    and m != 0xED]
        self.assertEqual(kept(fx.jpeg_segments(src_b)), kept(fx.jpeg_segments(out_b)))
        markers = [m for m, _ in fx.jpeg_segments(out_b) if 0xE0 <= m <= 0xEF or m == 0xFE]
        self.assertEqual(markers, [m for m, _ in fx.jpeg_segments(src_b) if 0xE0 <= m <= 0xEF or m == 0xFE])
        self.assertIn((0xFE, b"keep me"), fx.jpeg_segments(out_b))
        ea = piexif.load(Image.open(self.folder / "rotated_phone.jpeg").info["exif"])
        eb = piexif.load(Image.open(out).info["exif"])
        self.assertEqual(ea["0th"], eb["0th"])
        self.assertEqual(eb["0th"][piexif.ImageIFD.Orientation], 6)
        self.assertEqual(ea["GPS"], eb["GPS"])
        ea["Exif"].pop(37500), eb["Exif"].pop(37500)
        self.assertEqual(ea["Exif"], eb["Exif"])
        ta, tb = Image.open(io.BytesIO(ea["thumbnail"])), Image.open(io.BytesIO(eb["thumbnail"]))
        self.assertEqual(ta.size, tb.size)
        self.assertNotEqual(ea["thumbnail"], eb["thumbnail"])

    def test_jpeg_444_kept(self):
        out = self.save("IMG_2.jpg", [{"x": 100, "y": 100, "w": 100, "h": 100, "n": 12, "shape": "rect"}])
        self.assertEqual(jpeglib.read_dct(str(out)).samp_factor.tolist(), [[1, 1], [1, 1], [1, 1]])

    def test_exif_without_thumbnail_byte_identical(self):
        out = self.save("IMG_10.JPG", [{"x": 100, "y": 100, "w": 100, "h": 100, "n": 12, "shape": "rect"}])

        def exif(data):
            return [p for m, p in fx.jpeg_segments(data) if m == 0xE1 and p.startswith(b"Exif\0\0")]
        self.assertEqual(exif((self.folder / "IMG_10.JPG").read_bytes()), exif(out.read_bytes()))
        self.assertEqual(len(exif(out.read_bytes())), 1)

    def test_exif_too_long_drops_thumbnail_first(self):
        big = b"TESTMAKER\0" + b"M" * (64000 - 10)
        fx.make_rotated_jpeg(self.folder / "rotated_phone.jpeg", makernote=big)
        out = self.save("rotated_phone.jpeg", [FACE_BOX])
        d = piexif.load(Image.open(out).info["exif"])
        self.assertFalse(d["thumbnail"])
        self.assertEqual(d["Exif"][37500], big)

    def test_embedded_previews_neutralized(self):
        out = self.save("rotated_phone.jpeg", [FACE_BOX])
        note = piexif.load(Image.open(out).info["exif"])["Exif"][37500]
        self.assertEqual(len(note), len(fx.MAKERNOTE))
        self.assertNotIn(b"\xff\xd8\xff", note)
        self.assertEqual(note[:30], fx.MAKERNOTE[:30])
        self.assertEqual(note[-10:], fx.MAKERNOTE[-10:])
        segs = fx.jpeg_segments(out.read_bytes())
        xmp = [p for m, p in segs if m == 0xE1 and p.startswith(b"http://ns.adobe.com/xap/1.0/")][0]
        self.assertNotIn(b"xmp:Thumbnails", xmp)
        self.assertIn(b'xmp:Rating="5"', xmp)
        app13 = [p for m, p in segs if m == 0xED][0]
        self.assertIn(fx.resource(0x0404, b"IPTC-TEST"), app13)
        self.assertNotIn(b"8BIM\x04\x0c", app13)

    def test_app0_thumbnails_removed(self):
        src = self.folder / "IMG_2.jpg"
        segs = fx.jpeg_segments(src.read_bytes())
        self.assertTrue(segs[0][1].startswith(b"JFIF\0"))
        thumb = bytes(range(256)) * 3  # 16 x 16 RGB thumbnail
        jfif = segs[0][1][:12] + bytes([16, 16]) + thumb
        jfxx = b"JFXX\0\x10" + fx.TINY_JPEG
        data = src.read_bytes()
        first_end = 2 + 4 + len(segs[0][1])  # SOI + marker + length + payload
        data = data[:2] + fx.segment(0xE0, jfif) + fx.segment(0xE0, jfxx) + data[first_end:]
        src.write_bytes(data)
        out = self.save("IMG_2.jpg", [{"x": 100, "y": 100, "w": 100, "h": 100, "n": 12, "shape": "rect"}])
        app0 = [p for m, p in fx.jpeg_segments(out.read_bytes()) if m == 0xE0]
        self.assertEqual(app0, [segs[0][1][:12] + b"\0\0"])
        self.assertEqual(out.read_bytes().count(b"\xff\xd8\xff"), 1)

    def test_metadata_after_first_scan_kept(self):
        src = self.folder / "rotated_phone.jpeg"
        data = src.read_bytes()
        _, sos = ps.jpeg_segments(data)
        cut = data.index(b"\xff\xc4", sos)  # a table between progressive scans
        late = fx.segment(0xE0, b"JFXX\0\x10" + fx.TINY_JPEG) + fx.segment(0xFE, b"between scans")
        end = data.rindex(b"\xff\xd9")
        data = data[:cut] + late + data[cut:end] + fx.segment(0xFE, b"(c) owner") + data[end:]
        src.write_bytes(data)
        Image.open(src).load()
        out = self.save("rotated_phone.jpeg", [FACE_BOX]).read_bytes()
        self.assertIn(fx.segment(0xFE, b"between scans"), out)
        self.assertTrue(out.endswith(fx.segment(0xFE, b"(c) owner") + b"\xff\xd9"))
        self.assertNotIn(b"JFXX", out)
        self.assertNotIn(fx.TINY_JPEG, out)
        Image.open(io.BytesIO(out)).load()

    def test_late_exif_sanitized(self):
        src = self.folder / "rotated_phone.jpeg"
        data = src.read_bytes()
        segs, sos = ps.jpeg_segments(data)
        _, exif, start, end = next(s for s in segs if s[0] == 0xE1 and s[1].startswith(b"Exif\0\0"))
        thumb = piexif.load(exif)["thumbnail"]
        self.assertTrue(thumb)
        data = data[:start] + data[end:]
        cut = data.index(b"\xff\xc4", sos - (end - start))  # a table between progressive scans
        data = data[:cut] + fx.segment(0xE1, exif) + data[cut:]
        src.write_bytes(data)
        out = self.save("rotated_phone.jpeg", [FACE_BOX]).read_bytes()
        self.assertNotIn(thumb, out)
        self.assertNotIn(fx.TINY_JPEG, out)
        self.assertEqual(out.count(b"Exif\0\0"), 1)

    def test_gain_map_dropped(self):
        fx.make_gain_map_jpeg(self.folder / "ultra_hdr.jpg")
        out = self.save("ultra_hdr.jpg", [{"x": 10, "y": 10, "w": 50, "h": 50, "n": 12, "shape": "rect"}])
        data = out.read_bytes()
        segs = fx.jpeg_segments(data)
        self.assertFalse([p for m, p in segs if m == 0xE2 and p.startswith(b"MPF\0")])
        self.assertFalse([p for m, p in segs if m == 0xE1 and p.startswith(b"http://ns.adobe.com/xmp/extension/\0")])
        self.assertTrue(data.endswith(b"\xff\xd9"))
        self.assertEqual(data.count(b"\xff\xd8\xff"), 1)

    def test_untiled_heic_size_and_metadata(self):
        out = self.save("phone.HEIC", [FACE_BOX])
        a, b = Image.open(self.folder / "phone.HEIC"), Image.open(out)
        self.assertEqual(b.format, "HEIF")
        self.assertEqual(b.size, (300, 400))
        ratio = out.stat().st_size / (self.folder / "phone.HEIC").stat().st_size
        self.assertTrue(0.85 < ratio < 1.15, ratio)
        self.assertLess(luminance_std(b, (240, 0, 300, 60)), luminance_std(a, (240, 0, 300, 60)) / 2)
        self.assertEqual(b.info["xmp"], fx.XMP_PACKET)
        d = piexif.load(b.info["exif"])
        self.assertEqual(d["0th"][piexif.ImageIFD.Make], b"LEAKMAKE")
        self.assertEqual(d["0th"][piexif.ImageIFD.Orientation], 1)
        self.assertEqual(d["GPS"][piexif.GPSIFD.GPSLatitudeRef], b"N")
        self.assertEqual(b.info["thumbnails"], [96])
        ha, hb = pillow_heif.open_heif(self.folder / "phone.HEIC"), pillow_heif.open_heif(out)
        ta = numpy.asarray(ha[0].get_thumbnail(0).to_pillow())
        tb = numpy.asarray(hb[0].get_thumbnail(0).to_pillow())
        self.assertFalse(numpy.array_equal(ta, tb))
        self.assertFalse(hb.info.get("depth_images"))
        self.assertFalse(hb.info.get("aux"))

    def test_rotated_heic_grid_preserves_untouched_tiles_and_dates(self):
        src = self.folder / "grid.heic"
        image = fx.add_face(fx.noise(1024, 768, numpy.random.default_rng(42)), 0, 0)
        image.save(src, tile_size=512, quality=55, exif=fx.phone_exif(),
                   xmp=fx.XMP_PACKET, thumbnails=[96])
        original = src.read_bytes()
        # A clockwise rotation puts the top-left checkerboard at the top right.
        out = self.save(src.name, [dict(FACE_BOX, x=698)])
        data = out.read_bytes()
        self.assertEqual(original, src.read_bytes())
        self.assertTrue(0.85 < len(data) / len(original) < 1.15)
        before = heic_grid.grid(original)[4]
        after = heic_grid.grid(data)[4]
        self.assertEqual(len(after), 4)
        self.assertNotIn(bytes(before[0][0]), data)
        for i in (1, 2, 3):
            self.assertEqual(before[i][0], after[i][0])
        with Image.open(src) as a, Image.open(out) as b:
            self.assertEqual(b.size, (768, 1024))
            self.assertEqual(b.info["xmp"], fx.XMP_PACKET)
            self.assertEqual(b.info["thumbnails"], [96])
            old, new = (piexif.load(im.info["exif"]) for im in (a, b))
            for key in ("0th", "Exif", "GPS"):
                self.assertEqual(old[key], new[key])
            self.assertNotEqual(old["thumbnail"], new["thumbnail"])
            area = (708, 0, 768, 60)
            self.assertLess(luminance_std(b, area), luminance_std(a, area) / 2)
            numpy.testing.assert_array_equal(numpy.asarray(a)[512:], numpy.asarray(b)[512:])
        taken = dates.taken_ns(src)
        self.assertIsNotNone(taken)
        self.assertEqual(self.calls[-1][1:], (taken, taken, taken))

    def test_heic_box_crosses_grid_boundary(self):
        src = self.folder / "wide.heic"
        image = fx.add_face(fx.noise(768, 256, numpy.random.default_rng(8)), 226, 0)
        image.save(src, tile_size=256, quality=55)
        out = self.save(src.name, [dict(FACE_BOX, x=221)])
        before = heic_grid.grid(src.read_bytes())[4]
        after = heic_grid.grid(out.read_bytes())[4]
        self.assertEqual([a[0] == b[0] for a, b in zip(before, after)], [False, False, True])
        with Image.open(src) as a, Image.open(out) as b:
            for area in ((226, 0, 256, 60), (256, 0, 286, 60)):
                self.assertLess(luminance_std(b, area), luminance_std(a, area) / 2)

    def test_heic_nclx_kept(self):
        im = fx.add_face(fx.noise(400, 300, numpy.random.default_rng(5)))
        im.save(self.folder / "p3.heic", quality=90, color_primaries=12, transfer_characteristics=13,
                matrix_coefficients=6, full_range_flag=1)
        src = Image.open(self.folder / "p3.heic").info
        self.assertFalse(src.get("icc_profile"))
        self.assertEqual(src["nclx_profile"]["color_primaries"], 12)
        out = self.save("p3.heic", [FACE_BOX])
        nclx = Image.open(out).info["nclx_profile"]
        self.assertEqual((nclx["color_primaries"], nclx["transfer_characteristics"]), (12, 13))
        self.assertEqual((nclx["matrix_coefficients"], nclx["full_range_flag"]), (6, 1))

    def test_png_chunks_kept(self):
        box = {"x": 100, "y": 100, "w": 120, "h": 80, "n": 12, "shape": "rect"}
        out = self.save("screenshot.png", [box])
        ca = fx.png_chunks((self.folder / "screenshot.png").read_bytes())
        cb = fx.png_chunks(out.read_bytes())

        def types(chunks):
            t = []
            for c, _ in chunks:
                if not (c == b"IDAT" and t and t[-1] == b"IDAT"):
                    t.append(c)
            return t
        self.assertEqual(types(ca), types(cb))
        for kind in (b"tEXt", b"pHYs"):
            self.assertEqual([d for c, d in ca if c == kind], [d for c, d in cb if c == kind])
        a, b = Image.open(self.folder / "screenshot.png"), Image.open(out)
        self.assertEqual(b.mode, "RGBA")
        sa, sb = numpy.asarray(a), numpy.asarray(b)
        mask = numpy.zeros(sa.shape[:2], bool)
        mask[100:180, 100:220] = True
        self.assertTrue((sa[~mask] == sb[~mask]).all())
        self.assertTrue((sb[mask][:, 3] == 128).all())

    def test_unsupported_types_refused(self):
        Image.new("P", (20, 20)).save(self.folder / "pal.png")
        Image.new("I;16", (20, 20)).save(self.folder / "deep.png")
        for name in ("pal.png", "deep.png"):
            with self.assertRaises(ValueError) as ctx:
                self.save(name, [{"x": 1, "y": 1, "w": 10, "h": 10, "n": 3, "shape": "rect"}])
            self.assertTrue(str(ctx.exception).startswith("This PNG type is not supported"), str(ctx.exception))
            self.assertFalse((self.out / name).exists())

    def test_original_unchanged(self):
        names = [i["name"] for i in ps.list_images(self.folder)]
        before = {n: sha(self.folder / n) for n in names}
        for n in names:
            self.save(n, [{"x": 5, "y": 5, "w": 40, "h": 40, "n": 12, "shape": "rect"}])
        self.assertEqual(before, {n: sha(self.folder / n) for n in names})

    def test_animated_png_refused(self):
        frames = [Image.new("RGBA", (20, 20), (255, 0, 0, 255)), Image.new("RGBA", (20, 20), (0, 255, 0, 255))]
        frames[0].save(self.folder / "anim.png", save_all=True, append_images=[frames[1]])
        with self.assertRaises(ValueError) as ctx:
            self.save("anim.png", [{"x": 1, "y": 1, "w": 10, "h": 10, "n": 3, "shape": "rect"}])
        self.assertTrue(str(ctx.exception).startswith("Animated PNG files are not supported"))
        self.assertFalse((self.out / "anim.png").exists())

    def test_png_orientation(self):
        im = fx.add_face(fx.noise(400, 300, numpy.random.default_rng(3)))
        ex = Image.Exif()
        ex[0x0112] = 6
        im.save(self.folder / "turned.png", exif=ex.tobytes())
        out = self.save("turned.png", [FACE_BOX])
        sa = numpy.asarray(Image.open(self.folder / "turned.png"))
        sb = numpy.asarray(Image.open(out))
        mask = stored_mask(FACE_BOX, 6, (400, 300))
        self.assertTrue((sa[~mask] == sb[~mask]).all())
        self.assertLess(luminance_std(Image.open(out), (0, 0, 60, 60)),
                        luminance_std(Image.open(self.folder / "turned.png"), (0, 0, 60, 60)) / 2)
        self.assertEqual(Image.open(out).getexif().get(0x0112), 6)

    def test_overlapping_boxes(self):
        boxes = [{"x": 200, "y": 100, "w": 64, "h": 64, "n": 8, "shape": "rect"},
                 {"x": 220, "y": 120, "w": 64, "h": 64, "n": 8, "shape": "ellipse"}]
        out = self.save("rotated_phone.jpeg", boxes)
        a = ImageOps.exif_transpose(Image.open(self.folder / "rotated_phone.jpeg"))
        b = ImageOps.exif_transpose(Image.open(out))
        for xy in ((204, 104), (222, 122)):
            diff = numpy.abs(numpy.array(a.getpixel(xy), int) - numpy.array(b.getpixel(xy), int))
            self.assertGreater(diff.max(), 8, xy)

    def test_xmp_other_prefix(self):
        xmp = fx.XMP_THUMB.replace(b"xmp:", b"xap:").replace(b"xmlns:xmp", b"xmlns:xap")
        out = ps.strip_xmp_thumbnails(xmp)
        self.assertNotIn(b"xap:Thumbnails", out)
        self.assertIn(b'xap:Rating="5"', out)

    def movie_xmp(self, attribute=False):
        """The XMP of a frame that Frame Extractor saved before it left out the pictures of the movie."""
        def box(kind, body):
            return struct.pack(">I", len(body) + 8) + kind + body
        self.header = box(b"moov", box(b"udta", box(b"thmb", fx.TINY_JPEG) + box(b"note", b"keep me")))
        packed = base64.b64encode(gzip.compress(self.header))
        cover, sound = (base64.b64encode(b) for b in (fx.TINY_JPEG, b"\x01\x02keep"))
        ns = b'xmlns:movie="https://github.com/Penguin-Pants/PrivateMediaTools/ns/movie/1.0/"'
        start = b'<rdf:Description ' + ns + (b' movie:Header="' + packed + b'">' if attribute else b'><movie:Header>' + packed + b'</movie:Header>')
        return (start + b'<movie:Tags><rdf:Bag><rdf:li>covr=base64:' + cover + b'</rdf:li><rdf:li>odd=base64:' + sound
                + b'</rdf:li></rdf:Bag></movie:Tags></rdf:Description>')

    def check_movie_xmp(self, xmp):
        header = gzip.decompress(base64.b64decode(re.search(rb'movie:Header(?:="|>)([^"<]+)', xmp)[1]))
        self.assertEqual(len(header), len(self.header))
        self.assertEqual(header, self.header.replace(fx.TINY_JPEG, bytes(len(fx.TINY_JPEG))))
        self.assertNotIn(base64.b64encode(fx.TINY_JPEG), xmp)
        self.assertIn(b"odd=base64:" + base64.b64encode(b"\x01\x02keep"), xmp)

    def test_movie_thumbnail_in_a_frame_removed(self):
        for attribute in (False, True):
            with self.subTest(attribute=attribute):
                self.check_movie_xmp(ps.strip_xmp_thumbnails(self.movie_xmp(attribute)))
        for name in ("frame.jpg", "frame.png"):
            with self.subTest(name=name):
                info = PngInfo()
                xmp = self.movie_xmp()
                info.add_itxt("XML:com.adobe.xmp", xmp.decode())
                options = {"xmp": xmp} if name.endswith("jpg") else {"pnginfo": info}
                Image.effect_noise((200, 200), 50).convert("RGB").save(self.folder / name, **options)
                out = self.save(name, [{"x": 10, "y": 10, "w": 100, "h": 100, "n": 12, "shape": "rect"}])
                self.check_movie_xmp(out.read_bytes())

    def test_movie_header_without_pictures_is_unchanged(self):
        clean = self.movie_xmp().replace(base64.b64encode(gzip.compress(self.header)), base64.b64encode(gzip.compress(b"plain")))
        clean = clean.replace(base64.b64encode(fx.TINY_JPEG), b"AAAA")
        self.assertEqual(ps.strip_xmp_thumbnails(clean), clean)

    def test_unreadable_movie_header_removed(self):
        xmp = self.movie_xmp()
        packed = re.search(rb"<movie:Header>([^<]+)", xmp)[1]
        out = ps.strip_xmp_thumbnails(xmp.replace(packed, packed[:-24]))
        self.assertIn(b"<movie:Header></movie:Header>", out)

    def test_xmp_default_namespace(self):
        xmp = (b'<rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Rating="5">'
               b'<Thumbnails xmlns="http://ns.adobe.com/xap/1.0/"><rdf:Alt><rdf:li>FACE</rdf:li></rdf:Alt></Thumbnails>'
               b'<Thumbnails xmlns="http://ns.adobe.com/xap/1.0/"/></rdf:Description>')
        out = ps.strip_xmp_thumbnails(xmp)
        self.assertNotIn(b"Thumbnails", out)
        self.assertNotIn(b"FACE", out)
        self.assertIn(b'xmp:Rating="5"', out)

    def test_long_file_name(self):
        name = "a" * 246 + ".png"  # 250 bytes: the old ".<name>.partial" was 259
        fx.noise(40, 40, numpy.random.default_rng(5)).save(self.folder / name)
        out = self.save(name, [{"x": 5, "y": 5, "w": 20, "h": 20, "n": 3, "shape": "rect"}])
        self.assertTrue(out.is_file())
        self.assertEqual([p.name for p in self.out.iterdir()], [name])

    @unittest.skipUnless(hasattr(os, "symlink"), "needs symlinks")
    def test_output_link_refused(self):
        before = sha(self.folder / "IMG_2.jpg")
        os.symlink(self.folder, self.out)
        box = [{"x": 5, "y": 5, "w": 40, "h": 40, "n": 12, "shape": "rect"}]
        with self.assertRaises(ValueError) as ctx:
            self.save("IMG_2.jpg", box)
        self.assertEqual(str(ctx.exception), "The pixelated folder must be a normal subfolder.")
        self.assertEqual(sha(self.folder / "IMG_2.jpg"), before)
        os.unlink(self.out)
        self.out.mkdir()
        os.symlink(os.path.join("..", "IMG_2.jpg"), self.out / ".IMG_2.jpg.partial")
        self.save("IMG_2.jpg", box)
        self.assertEqual(sha(self.folder / "IMG_2.jpg"), before)
        self.assertTrue((self.out / "IMG_2.jpg").is_file())

    def test_failed_encode_leaves_no_file(self):
        with mock.patch.object(ps, "encode_copy", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.save("IMG_2.jpg", [FACE_BOX])
        self.assertFalse((self.out / "IMG_2.jpg").exists())
        self.assertFalse(list(self.out.glob(".partial-*")) if self.out.exists() else [])

    def test_dates_copied(self):
        src = self.folder / "IMG_2.jpg"
        old = time.time() - 30 * 86400
        os.utime(src, (old, old))
        box = [{"x": 5, "y": 5, "w": 40, "h": 40, "n": 12, "shape": "rect"}]
        ps.save_copy(self.folder, "IMG_2.jpg", box)
        self.assertEqual((self.out / "IMG_2.jpg").stat().st_mtime_ns, src.stat().st_mtime_ns)
        self.save("IMG_2.jpg", box)
        st = src.stat()
        self.assertEqual(self.calls[-1][1:], (dates.created_ns(st), st.st_atime_ns, st.st_mtime_ns))

    def test_dates_from_date_taken(self):
        box = [{"x": 5, "y": 5, "w": 40, "h": 40, "n": 12, "shape": "rect"}]
        self.save("rotated_phone.jpeg", box)  # 2024:05:06 07:08:09 with offset +02:00
        taken = int(datetime.datetime(2024, 5, 6, 5, 8, 9, tzinfo=datetime.timezone.utc).timestamp()) * 10**9
        self.assertEqual(self.calls[-1][1:], (taken, taken, taken))
        self.save("IMG_10.JPG", box)  # 2024:05:06 07:08:09 without offset: local time
        local = int(datetime.datetime(2024, 5, 6, 7, 8, 9).timestamp()) * 10**9
        self.assertEqual(self.calls[-1][1:], (local, local, local))
        self.save("phone.HEIC", box)
        self.assertEqual(self.calls[-1][1:], (taken, taken, taken))

    def test_heic_filesystem_date_taken(self):
        src = self.folder / "phone.HEIC"
        taken = dates.taken_ns(src)
        ps.save_copy(self.folder, src.name, [FACE_BOX])
        st = (self.out / src.name).stat()
        self.assertEqual(st.st_mtime_ns, taken)
        if os.name == "nt" or sys.platform == "darwin":
            self.assertEqual(dates.created_ns(st), taken)

    def test_dates_from_xmp(self):
        # Another program can write the date in XMP only. All tools read it (D-030).
        src = self.folder / "xmp.jpg"
        fx.noise(80, 80, numpy.random.default_rng(5)).save(
            src, xmp=b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><a exif:DateTimeOriginal="2024-05-06T07:08:09+02:00"/></x:xmpmeta>')
        self.save("xmp.jpg", [{"x": 5, "y": 5, "w": 20, "h": 20, "n": 3, "shape": "rect"}])
        self.assertEqual(self.calls[-1][1:], (1714972089 * 10**9,) * 3)


PRIVATE = {"x": 5, "y": 5, "w": 40, "h": 40, "n": 12, "shape": "rect"}


class ServerTest(unittest.TestCase):
    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def request(self, method, path, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.putrequest(method, path, skip_host=True)
        conn.putheader("Host", host or f"127.0.0.1:{self.port}")
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        data = body.encode() if isinstance(body, str) else body
        conn.putheader("Content-Length", str(len(data or b"")))
        conn.endheaders(data)
        res = conn.getresponse()
        out = (res.status, dict(res.getheaders()), res.read())
        conn.close()
        return out

    def token(self):
        return {"X-Pixelator-Token": self.server.token}

    def open(self):
        """Open the folder as a new start of the tool does. Returns the photos by name."""
        reply = json.loads(self.request("POST", "/api/pick", headers=self.token())[2])
        self.session = reply["session"]
        return {f["name"]: f for f in reply["files"]}

    def post(self, path, photo, value):
        status, _, body = self.request("POST", f"{path}?id={photo}&session={self.session}", body=json.dumps(value),
                                       headers=self.token())
        return status, json.loads(body)


class HttpTest(ServerTest):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        fx.make_fixtures(self.folder)
        self.server = ps.make_server(pick=str(self.folder), port=0, boxes=self.folder / "app-data")
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def test_requires_token(self):
        self.assertEqual(self.request("POST", "/api/pick")[0], 401)

    def test_rejects_foreign_host(self):
        self.assertEqual(self.request("POST", "/api/pick", host="evil.example")[0], 403)

    def test_serves_page(self):
        status, headers, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        self.assertIn(b"Bulk Speed Pixelator", body)
        self.assertEqual(self.request("GET", "/keep_dates.py")[0], 404)
        status, headers, _ = self.request("GET", "/design/theme.css")
        self.assertEqual((status, headers["Content-Type"]), (200, "text/css; charset=utf-8"))
        status, headers, font = self.request("GET", "/design/fonts/inter-latin-wght-normal.woff2")
        self.assertEqual((status, headers["Content-Type"], font[:4]), (200, "font/woff2", b"wOF2"))
        self.assertEqual(self.request("GET", "/design/../pixelator_server.py")[0], 404)

    def test_stale_session_rejected(self):
        first = json.loads(self.request("POST", "/api/pick", headers=self.token())[2])["session"]
        second = json.loads(self.request("POST", "/api/pick", headers=self.token())[2])["session"]
        self.assertNotEqual(first, second)
        box = json.dumps({"boxes": [{"x": 5, "y": 5, "w": 40, "h": 40, "n": 12, "shape": "rect"}]})
        status, _, _ = self.request("POST", f"/api/save?id=IMG_2.jpg&session={first}", body=box,
                                    headers={**self.token(), "Content-Type": "application/json"})
        self.assertEqual(status, 409)
        self.assertFalse((self.folder / "pixelated" / "IMG_2.jpg").exists())
        self.assertEqual(self.request("GET", f"/api/image?id=IMG_2.jpg&session={first}", headers=self.token())[0], 409)
        self.assertEqual(self.request("GET", f"/api/image?id=IMG_2.jpg&session={second}", headers=self.token())[0], 200)

    def test_save_keeps_folder_of_its_session(self):
        other = Path(self.tmp.name) / "other"
        fx.make_fixtures(other)
        first = json.loads(self.request("POST", "/api/pick", headers=self.token())[2])["session"]
        self.server.save_delay = 1.0
        box = json.dumps({"boxes": [{"x": 5, "y": 5, "w": 40, "h": 40, "n": 12, "shape": "rect"}]})
        result = {}

        def save():
            result["status"] = self.request("POST", f"/api/save?id=IMG_2.jpg&session={first}", body=box,
                                            headers={**self.token(), "Content-Type": "application/json"})[0]
        worker = threading.Thread(target=save)
        worker.start()
        time.sleep(0.3)  # the save is validated and waiting
        self.server.pick_path = str(other)
        self.assertEqual(self.request("POST", "/api/pick", headers=self.token())[0], 200)
        worker.join()
        self.assertEqual(result["status"], 200)
        self.assertTrue((self.folder / "pixelated" / "IMG_2.jpg").exists())
        self.assertFalse((other / "pixelated").exists())

    def test_save_rejects_bad_body(self):
        status, _, body = self.request("POST", "/api/pick", headers=self.token())
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)["files"]), 6)
        session = json.loads(body)["session"]
        status, _, body = self.request("POST", f"/api/save?id=IMG_2.jpg&session={session}", body='{"boxes": "x"}',
                                       headers={**self.token(), "Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body), {"error": "bad boxes"})

    def test_two_folder_sessions_merge_different_photos(self):
        stores = [ps.open_photos(self.folder, self.folder / "app-data") for _ in range(2)]
        names = ["IMG_2.jpg", "IMG_10.JPG"]
        threads = [threading.Thread(target=store.set_boxes, args=(name, [PRIVATE], False))
                   for store, name in zip(stores, names)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(set(stores[0].read()), set(names))

    def test_folder_boxes_survive_a_restart(self):
        files = self.open()
        self.assertEqual([(f["boxes"], f["done"]) for f in files.values()], [(None, False)] * 6)
        self.assertEqual(self.post("/api/boxes", "IMG_2.jpg", {"boxes": [PRIVATE]})[0], 200)
        self.assertEqual(self.post("/api/boxes", "IMG_10.JPG", {"boxes": [], "checked": True})[0], 200)
        self.assertEqual(self.post("/api/save", "Zebra.PNG", {"boxes": [PRIVATE]}), (200, {"ok": True, "warning": None}))
        files = self.open()
        state = {n: (f["boxes"], f["done"], f["saved"]) for n, f in files.items()}
        self.assertEqual(state["IMG_2.jpg"], ([PRIVATE], False, False))
        self.assertEqual(state["IMG_10.JPG"], ([], True, False))
        self.assertEqual(state["Zebra.PNG"], ([PRIVATE], True, True))
        # A later change makes the copy out of date.
        self.post("/api/boxes", "Zebra.PNG", {"boxes": [PRIVATE, PRIVATE]})
        self.assertEqual((self.open()["Zebra.PNG"]["done"], self.open()["Zebra.PNG"]["saved"]), (False, True))
        # Nothing about faces goes next to the photos.
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), sorted(
            ["IMG_2.jpg", "IMG_10.JPG", "phone.HEIC", "rotated_phone.jpeg", "screenshot.png", "Zebra.PNG",
             "notes.txt", "sub", "pixelated", "app-data"]))

    def test_folder_boxes_of_another_photo_or_a_damaged_file_are_not_used(self):
        self.open()
        self.post("/api/boxes", "IMG_2.jpg", {"boxes": [PRIVATE]})
        os.utime(self.folder / "IMG_2.jpg", (1, 1))
        self.assertIsNone(self.open()["IMG_2.jpg"]["boxes"])
        self.post("/api/save", "Zebra.PNG", {"boxes": [PRIVATE]})
        os.utime(self.folder / "Zebra.PNG", (1, 1))
        file = self.open()["Zebra.PNG"]
        self.assertEqual((file["boxes"], file["done"], file["saved"]), (None, False, True))
        store = next((self.folder / "app-data").glob("*.json"))
        store.write_text("{")
        self.assertIsNone(self.open()["IMG_2.jpg"]["boxes"])
        self.assertEqual(self.post("/api/boxes", "IMG_2.jpg", {"boxes": [PRIVATE]})[0], 200)

    def test_folder_opens_if_the_boxes_cannot_be_read(self):
        self.open()
        self.post("/api/boxes", "Zebra.PNG", {"boxes": [PRIVATE]})
        store = next((self.folder / "app-data").glob("*.json"))
        store.unlink()
        store.mkdir()
        reply = json.loads(self.request("POST", "/api/pick", headers=self.token())[2])
        self.assertIn("could not be read", reply["warning"])
        self.session = reply["session"]
        status, body = self.post("/api/save", "Zebra.PNG", {"boxes": [PRIVATE]})
        self.assertEqual((status, "its boxes are not" in body["warning"]), (200, True))

    def test_deleted_copy_is_not_finished(self):
        self.open()
        self.post("/api/save", "Zebra.PNG", {"boxes": [PRIVATE]})
        (self.folder / "pixelated" / "Zebra.PNG").unlink()
        self.assertFalse(self.open()["Zebra.PNG"]["done"])

    def test_copy_is_kept_if_the_boxes_cannot_be_saved(self):
        self.open()
        (self.folder / "app-data").write_text("not a folder")
        status, body = self.post("/api/save", "Zebra.PNG", {"boxes": [PRIVATE]})
        self.assertEqual(status, 200)
        self.assertIn("its boxes are not", body["warning"])
        self.assertTrue((self.folder / "pixelated" / "Zebra.PNG").exists())


class JobTest(ServerTest):
    """The same server with a job folder. Items: a.jpg, a.jpg again from a red light tool, one video, one rejected."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "Party"
        for sub in ("originals", "edited", "covered", "share"):
            (self.folder / sub).mkdir(parents=True)
        fx.make_rotated_jpeg(self.folder / "originals" / "a.jpg")
        fx.make_rotated_jpeg(self.folder / "edited" / "a.jpg")
        fx.noise(320, 240, numpy.random.default_rng(1)).save(self.folder / "originals" / "b.png")

        def item(key, current, kind="photo", **more):
            return {**jobfile.new_item(kind, current), "id": key, "later": "keep", **more}
        self.write([item("one", "originals/a.jpg"), item("two", "edited/a.jpg"), item("three", "originals/b.png"),
                    item("movie", "originals/m.mp4", "video"), item("no", "originals/b.png", selected=False)])
        self.before = {p.name: sha(p) for p in (self.folder / "originals").iterdir()}
        with mock.patch.dict(os.environ, {jobfile.VARIABLE: str(self.folder)}):
            self.server = ps.make_server(pick=str(self.folder), boxes=Path(self.tmp.name) / "app-data")
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.assertEqual({p.name: sha(p) for p in (self.folder / "originals").iterdir()}, self.before)
        self.assertFalse((Path(self.tmp.name) / "app-data").exists())
        super().tearDown()

    def write(self, items, **more):
        jobfile.write_json(self.folder / "job.json", {"format": jobfile.FORMAT, "version": 1, "name": "Party",
                                                      "state": "ready", "extra": 1, "items": items, **more})

    def job(self):
        job = jobfile.read_job(self.folder)
        self.assertEqual(job["extra"], 1)
        return {i["id"]: i for i in job["items"]}

    def start(self):
        reply = json.loads(self.request("POST", "/api/start", headers=self.token())[2])
        if "opened" in reply:
            self.session = reply["opened"]["session"]
        return reply

    def test_start_opens_the_job(self):
        opened = self.start()["opened"]
        self.assertEqual((opened["job"], opened["folder"], opened["out"]), (True, "Job: Party", "covered"))
        self.assertEqual([(f["id"], f["name"], f["done"]) for f in opened["files"]],
                         [("one", "a.jpg", False), ("two", "a.jpg", False), ("three", "b.png", False)])

    def test_a_photo_that_final_check_sent_back_has_faces_to_outline(self):
        faces = [{"box": [0.5, 0.5, 0.1, 0.2], "covered": False}, {"box": [0.9, 0.0, 0.1, 0.1], "covered": False},
                 {"box": [0.1, 0.1, 0.1, 0.1], "covered": True}]
        check = {"file": "originals/a.jpg", "width": 300, "height": 400, "faces": faces, "sent": True}

        def listed(**more):
            job = jobfile.read_job(self.folder)
            job["items"][0].update({"status": "new", "boxes": [FACE_BOX], "check": check, **more})
            self.write(job["items"])
            file = self.start()["opened"]["files"][0]
            self.assertEqual(file["boxes"], [FACE_BOX])  # no box is added
            return file["faces"]
        self.assertEqual(listed(), [[145, 180, 40, 120], [265, 0, 35, 50]])
        self.assertEqual(listed(check={**check, "sent": False}), [])
        self.assertEqual(listed(current="edited/a.jpg"), [])  # another picture
        for bad in (None, 5, {"sent": True}, {**check, "width": None}, {**check, "faces": [{"covered": False, "box": [1]}]}):
            self.assertEqual(listed(check=bad), [], bad)

    def test_save_covers_the_item(self):
        self.start()
        self.assertEqual(self.post("/api/save", "one", {"boxes": [FACE_BOX]})[0], 200)
        self.assertEqual(self.post("/api/save", "two", {"boxes": [PRIVATE]})[0], 200)
        items = self.job()
        self.assertEqual([items["one"][k] for k in ("covered", "status", "boxes", "later")],
                         ["covered/a.jpg", "covered", [FACE_BOX], "keep"])
        self.assertEqual(items["two"]["covered"], "covered/a (2).jpg")
        self.assertEqual(items["two"]["current"], "edited/a.jpg")
        self.assertEqual(sorted(p.name for p in (self.folder / "covered").iterdir()), ["a (2).jpg", "a.jpg"])
        copy, original = (self.folder / f / "a.jpg" for f in ("covered", "originals"))
        self.assertNotEqual(sha(copy), sha(original))
        self.assertEqual(copy.stat().st_mtime_ns, dates.taken_ns(original))
        self.assertEqual(Image.open(copy).getexif().get_ifd(0x8825)[1], "N")
        self.assertTrue(self.start()["opened"]["files"][0]["done"])

    def test_change_and_clear(self):
        self.start()
        self.post("/api/save", "one", {"boxes": [FACE_BOX]})
        old = sha(self.folder / "covered" / "a.jpg")
        self.post("/api/boxes", "one", {"boxes": [PRIVATE]})
        item = self.job()["one"]
        self.assertEqual((item["status"], item["covered"], item["boxes"]), ("new", "covered/a.jpg", [PRIVATE]))
        file = self.start()["opened"]["files"][0]
        self.assertEqual((file["done"], file["saved"], file["boxes"]), (False, True, [PRIVATE]))
        self.post("/api/save", "one", {"boxes": [PRIVATE]})
        self.assertEqual(self.job()["one"]["covered"], "covered/a.jpg")  # the same file, not a (2)
        self.assertNotEqual(sha(self.folder / "covered" / "a.jpg"), old)
        self.post("/api/boxes", "one", {"boxes": [], "checked": True})
        item = self.job()["one"]
        self.assertEqual((item["status"], item["covered"], item["boxes"]), ("clear", None, []))
        self.assertEqual(list((self.folder / "covered").iterdir()), [])

    def test_boxes_never_count_as_clear(self):
        self.start()
        self.post("/api/boxes", "one", {"boxes": [PRIVATE], "checked": True})
        self.assertEqual(self.job()["one"]["status"], "new")

    def test_file_changed_by_another_tool(self):
        self.start()
        jobfile.change_item(self.folder, "one", None, lambda job, item, file: item.update(current="originals/b.png"))
        for path in ("/api/save", "/api/boxes"):
            status, body = self.post(path, "one", {"boxes": [FACE_BOX]})
            self.assertEqual((status, "Another tool changed" in body["error"]), (500, True))
        self.assertIsNone(self.job()["one"]["boxes"])
        self.assertEqual(list((self.folder / "covered").iterdir()), [])

    @unittest.skipIf(os.name == "nt", "links need more rights on Windows")
    def test_linked_covered_folder_never_deletes_an_original(self):
        items = list(self.job().values())
        items[0].update(covered="covered/a.jpg", status="covered")
        self.write(items)
        self.start()
        (self.folder / "covered").rmdir()
        (self.folder / "covered").symlink_to("originals")
        self.assertEqual(self.post("/api/boxes", "one", {"boxes": [], "checked": True})[0], 500)
        self.assertEqual(self.post("/api/save", "one", {"boxes": [FACE_BOX]})[0], 500)  # tearDown checks the originals

    def test_unusable_jobs(self):
        self.write([], state="importing")
        self.assertIn("did not finish", self.start()["error"])
        for bad in ("../secret.jpg", "/etc/x.jpg", "C:\\x.jpg", None):
            self.write([{**jobfile.new_item("photo", bad), "id": "x"}])
            self.assertIn("outside the job", self.start()["error"])

    def test_picking_a_job_subfolder_opens_the_job(self):
        self.server.pick_path = str(self.folder / "originals")
        self.assertEqual(self.open()["b.png"]["id"], "three")
        plain = Path(self.tmp.name) / "originals"  # not a job
        plain.mkdir()
        self.server.pick_path = str(plain)
        self.assertEqual(self.open(), {})


class StartTest(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" or os.environ.get("DISPLAY") and importlib.util.find_spec("tkinter"),
                         "needs a desktop and tkinter")
    def test_double_click_opens_the_page_and_stops_without_it(self):
        """Start the .pyw as a double-click does: pythonw on Windows, no console, no --pick."""
        with tempfile.TemporaryDirectory() as tmp:
            script, opened = Path(tmp) / "browser.py", Path(tmp) / "url.txt"
            script.write_text(f"import sys\nopen({str(opened)!r}, 'w').write(sys.argv[1])\n", encoding="utf-8")
            python = Path(sys.executable)
            browser = f'"{python.as_posix()}" "{script.as_posix()}" %s'  # webbrowser starts this in place of a browser
            program = python.with_name("pythonw.exe") if os.name == "nt" else python
            tool = subprocess.Popen([str(program), "bulk-speed-pixelator.pyw", "--idle-exit", "5"], cwd=ROOT,
                                    env={**os.environ, "BROWSER": browser, jobfile.VARIABLE: ""})
            try:
                end = time.monotonic() + 60
                while not (opened.exists() and "#t=" in opened.read_text()):
                    self.assertIsNone(tool.poll(), "the tool stopped before it opened the page")
                    self.assertLess(time.monotonic(), end, "the tool did not open the page")
                    time.sleep(0.1)
                url = opened.read_text()
                self.assertRegex(url, r"^http://127\.0\.0\.1:\d+/#t=[0-9a-f]+$")
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(url, timeout=10) as page:
                    self.assertIn(b"<title>Bulk Speed Pixelator", page.read())
                self.assertEqual(tool.wait(60), 0)
            finally:
                tool.kill()
                tool.wait()


if __name__ == "__main__":
    unittest.main()


class WorkingCopyTests(unittest.TestCase):
    def test_existing_webp(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            (folder / "edited").mkdir()
            source = folder / "edited/frame.webp"
            Image.new("RGBA", (16, 16), (90, 45, 50, 128)).save(source)
            before = source.read_bytes()
            item = ps.jobfile.new_item("photo", "edited/frame.webp")
            job = dict(format=ps.jobfile.FORMAT, version=1, state="ready", items=[item])
            (folder / "job.json").write_text(json.dumps(job))
            photos = ps.JobPhotos(folder, lambda boxes: boxes, ps.write_copy)
            ps.prepare_copy(photos, item["id"])
            original, copy = ps.jobfile.read_job(folder)["items"]
            self.assertFalse(original["selected"])
            self.assertEqual(source.read_bytes(), before)
            self.assertEqual((copy["status"], copy["made_from"]), ("new", item["id"]))
            with Image.open(folder / copy["current"]) as image:
                self.assertEqual((image.format, image.mode), ("PNG", "RGBA"))

    def test_heic_header(self):
        with mock.patch.object(pillow_heif, "open_heif") as read:
            for depth, mode, needed in [(10, "RGB", True), (8, "RGBA", True), (8, "RGB", False)]:
                read.return_value.info = {"bit_depth": depth}
                read.return_value.mode = mode
                self.assertEqual(bool(ps.copy_reason(Path("sample.heic"))), needed)
