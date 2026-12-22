"""Synthetic test photos for Bulk Speed Pixelator.

Run: python tests/make_fixtures.py <folder>
"""
import io
import struct
import sys
from pathlib import Path

import numpy
import piexif
import pillow_heif
from PIL import Image, ImageCms, ImageDraw
from PIL.PngImagePlugin import PngInfo

pillow_heif.register_heif_opener()

XMP_PACKET = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
              b'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"/></x:xmpmeta>')
XMP_THUMB = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
             b'<rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Rating="5"><xmp:Thumbnails><rdf:Alt>'
             b'<rdf:li>FACE</rdf:li></rdf:Alt></xmp:Thumbnails></rdf:Description></rdf:RDF></x:xmpmeta>')


def _jpeg_bytes(im, **kw):
    buf = io.BytesIO()
    im.save(buf, "JPEG", **kw)
    return buf.getvalue()


TINY_JPEG = _jpeg_bytes(Image.new("RGB", (8, 8), (255, 0, 0)), quality=90)
MAKERNOTE = b"TESTMAKER\0" + b"A" * 20 + TINY_JPEG + b"B" * 10
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def noise(w, h, rng, mode="RGB"):
    bands = {"RGB": 3, "RGBA": 4}[mode]
    arr = rng.integers(60, 220, size=(h, w, bands), dtype=numpy.uint8)
    if mode == "RGBA":
        arr[..., 3] = 128
    return Image.fromarray(arr, mode)


def cartoon():
    """A synthetic portrait for exercising the actual offline detector."""
    im = Image.new("RGB", (320, 260), "#9ac1d1")
    d = ImageDraw.Draw(im)
    d.ellipse((75, 15, 245, 243), "#62403a")
    d.ellipse((84, 35, 236, 240), "#f4bd90")
    for x in (128, 192):
        d.arc((x-20, 86, x+20, 102), 180, 360, "#532c22", 4)
        d.ellipse((x-16, 100, x+16, 116), "white")
        d.ellipse((x-8, 100, x+8, 116), "#392928")
        d.ellipse((x-5, 102, x-1, 106), "white")
    d.line((160, 120, 151, 154, 165, 155), "#b77658", 3)
    d.arc((125, 155, 195, 198), 10, 170, "#812f31", 6)
    return im


def add_face(im, x=0, y=0):
    """A 60x60 black and white checkerboard of 2 px cells."""
    yy, xx = numpy.mgrid[0:60, 0:60]
    cells = (((xx // 2) + (yy // 2)) % 2 * 255).astype(numpy.uint8)
    face = Image.fromarray(numpy.stack([cells] * 3, -1), "RGB")
    if im.mode == "RGBA":
        face = face.convert("RGBA")
        face.putalpha(128)
    im.paste(face, (x, y))
    return im


def phone_exif(makernote=None):
    thumb = _jpeg_bytes(Image.new("RGB", (160, 120), (255, 0, 0)), quality=90)
    exif = {piexif.ExifIFD.DateTimeOriginal: b"2024:05:06 07:08:09",
            piexif.ExifIFD.OffsetTimeOriginal: b"+02:00"}
    if makernote is not None:
        exif[piexif.ExifIFD.MakerNote] = makernote
    return piexif.dump({
        "0th": {piexif.ImageIFD.Make: b"LEAKMAKE", piexif.ImageIFD.Orientation: 6},
        "Exif": exif,
        "GPS": {piexif.GPSIFD.GPSLatitudeRef: b"N", piexif.GPSIFD.GPSLatitude: ((52, 1), (30, 1), (0, 1))},
        "1st": {}, "thumbnail": thumb,
    })


def segment(marker, payload):
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload


def insert_after_soi(data, *segments):
    return data[:2] + b"".join(segments) + data[2:]


def resource(rid, data):
    out = b"8BIM" + rid.to_bytes(2, "big") + b"\0\0" + len(data).to_bytes(4, "big") + data
    return out + (b"\0" if len(data) % 2 else b"")


def jpeg_segments(data):
    """(marker, payload) of each segment from SOI up to SOS, without SOS."""
    out, i = [], 2
    while i + 4 <= len(data) and data[i] == 0xFF and data[i + 1] != 0xDA:
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        out.append((data[i + 1], data[i + 4:i + 2 + length]))
        i += 2 + length
    return out


def png_chunks(data):
    out, i = [], 8
    while i + 8 <= len(data):
        length = struct.unpack(">I", data[i:i + 4])[0]
        out.append((data[i + 4:i + 8], data[i + 8:i + 8 + length]))
        i += 12 + length
    return out


def make_rotated_jpeg(path, makernote=MAKERNOTE, rng=None):
    rng = rng or numpy.random.default_rng(11)
    im = add_face(noise(400, 300, rng))
    data = _jpeg_bytes(im, quality=90, subsampling=2, progressive=True, icc_profile=SRGB,
                       xmp=XMP_THUMB, exif=phone_exif(makernote))
    app13 = b"Photoshop 3.0\0" + resource(0x0404, b"IPTC-TEST") + resource(0x040C, TINY_JPEG)
    Path(path).write_bytes(insert_after_soi(data, segment(0xED, app13), segment(0xFE, b"keep me")))


def make_gain_map_jpeg(path):
    im = noise(320, 240, numpy.random.default_rng(13))
    data = _jpeg_bytes(im, quality=90)
    data = insert_after_soi(data, segment(0xE2, b"MPF\0" + b"\0" * 40),
                            segment(0xE1, b"http://ns.adobe.com/xmp/extension/\0" + b"DEPTH" * 10))
    Path(path).write_bytes(data + TINY_JPEG)


def make_fixtures(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    rng = numpy.random.default_rng(7)
    noise(640, 480, rng).save(folder / "IMG_2.jpg", quality=90, subsampling=0)
    noise(640, 480, rng).save(folder / "IMG_10.JPG", quality=90, exif=piexif.dump(
        {"Exif": {piexif.ExifIFD.DateTimeOriginal: b"2024:05:06 07:08:09"}}))
    add_face(noise(400, 300, rng)).save(folder / "phone.HEIC", quality=90, thumbnails=[96],
                                       exif=phone_exif(), xmp=XMP_PACKET)
    make_rotated_jpeg(folder / "rotated_phone.jpeg", rng=rng)
    info = PngInfo()
    info.add_text("Comment", "keep me")
    noise(500, 400, rng, "RGBA").save(folder / "screenshot.png", pnginfo=info, dpi=(144, 144))
    noise(320, 240, rng).save(folder / "Zebra.PNG")
    (folder / "notes.txt").write_text("not an image")
    (folder / "sub").mkdir(exist_ok=True)
    noise(50, 50, rng).save(folder / "sub" / "inner.jpg")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python tests/make_fixtures.py <folder>")
    make_fixtures(sys.argv[1])
