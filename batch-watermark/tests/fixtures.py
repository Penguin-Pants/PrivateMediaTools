"""Synthetic photos and logos. No personal data."""
import io
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy  # noqa: E402
from PIL import Image, ImageCms, ImageDraw  # noqa: E402
from PIL.PngImagePlugin import PngInfo  # noqa: E402

import heif_edit  # noqa: E402
import watermark  # noqa: E402, F401 - registers HEIC

SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
XMP = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
       b'<rdf:Description xmlns:exif="http://ns.adobe.com/exif/1.0/" exif:DateTimeOriginal="2023-02-03T04:05:06+01:00"/>'
       b'</rdf:RDF></x:xmpmeta>')
SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100"><rect width="200" height="100" rx="20" fill="#e82d87"/>'
       '<circle cx="50" cy="50" r="30" fill="#fff0dd"/></svg>')


def scene(width, height, mode="RGB"):
    """A smooth picture, so that each lossy change is small and a logo is easy to find."""
    yy, xx = numpy.mgrid[0:height, 0:width]
    planes = [60 + 100 * xx / width, 80 + 80 * yy / height, 150 - 60 * xx / width]
    im = Image.fromarray(numpy.stack(planes, -1).astype("uint8"))
    return im if mode == "RGB" else im.convert(mode)


def jpeg(im, **options):
    buf = io.BytesIO()
    im.save(buf, "JPEG", **{"quality": 90, **options})
    return buf.getvalue()


def logo_png(size=(200, 100), color=(255, 0, 0, 255)):
    im = Image.new("RGBA", size)
    ImageDraw.Draw(im).ellipse((0, 0, size[0] - 1, size[1] - 1), fill=color)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def exif(orientation=1, preview=None, date="2024:05:06 07:08:09"):
    """EXIF with a date, a camera note at a fixed position and an optional JPEG preview."""
    note = b"CAMERA-NOTE" + bytes(range(32))
    date, zone = date.encode() + b"\0", b"+02:00\0"
    first, sub = 8, 8 + 2 + 12 * 3 + 4
    values = sub + 2 + 12 * 3 + 4
    at = {"date": values, "zone": values + len(date), "note": values + len(date) + len(zone)}
    end = at["note"] + len(note)
    end += end % 2

    def entry(tag, kind, count, value):
        return struct.pack("<HHI", tag, kind, count) + (struct.pack("<HH", value, 0) if kind == 3 else struct.pack("<I", value))
    out = b"II*\0" + struct.pack("<I", first)
    out += struct.pack("<H", 3) + entry(0x0112, 3, 1, orientation) + entry(0x8769, 4, 1, sub) + entry(0x9C9C, 4, 1, 7)
    out += struct.pack("<I", end if preview else 0)
    out += struct.pack("<H", 3) + entry(0x9003, 2, len(date), at["date"]) + entry(0x9011, 2, len(zone), at["zone"])
    out += entry(0x927C, 7, len(note), at["note"]) + struct.pack("<I", 0)
    out = (out + date + zone + note).ljust(end, b"\0")
    if preview:
        out += struct.pack("<H", 2) + entry(0x0201, 4, 1, end + 30) + entry(0x0202, 4, 1, len(preview)) + struct.pack("<I", 0) + preview
    return b"Exif\0\0" + out


def segment(marker, payload):
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload


def hdr_jpeg(orientation=6, size=(800, 600)):
    """A phone JPEG: turned, with EXIF preview, IPTC, comment and a second picture that the MPF index names."""
    picture = scene(*size)
    small = jpeg(picture.resize((160, 120)), quality=92)
    data = jpeg(picture, subsampling=2, progressive=True, icc_profile=SRGB, exif=exif(orientation, small), xmp=XMP)
    gain = jpeg(scene(200, 150, "L"))
    extra = segment(0xED, b"Photoshop 3.0\0" + b"IPTC-TEST") + segment(0xFE, b"keep me")

    def index(first, offset):
        entries = struct.pack(">IIIHH", 0x030000, first, 0, 0, 0) + struct.pack(">IIIHH", 0, len(gain), offset, 0, 0)
        return (b"MPF\0MM\0*" + struct.pack(">I", 8) + struct.pack(">H", 3)
                + struct.pack(">HHI4s", 0xB000, 7, 4, b"0100") + struct.pack(">HHII", 0xB001, 4, 1, 2)
                + struct.pack(">HHII", 0xB002, 7, 32, 50) + struct.pack(">I", 0) + entries)
    # After EXIF, so that the position of the index does not depend on it.
    total = len(data) + len(extra) + len(segment(0xE2, index(0, 0)))
    head = extra + segment(0xE2, index(total, total - (2 + len(extra) + 8)))
    return data[:2] + head + data[2:] + gain, gain


def second_picture(data):
    """Return the picture that the MPF index names."""
    base = data.index(b"MPF\0") + 4
    at = base + 50
    size, = struct.unpack_from(">I", data, at + 4)
    length, offset = struct.unpack_from(">II", data, at + 16 + 4)
    assert data[size - 2:size] == b"\xff\xd9", "the index has the wrong size for the main picture"
    return data[base + offset:base + offset + length]


def heic(size=(1100, 700), tile=512, turn=0, mirror=None, extra=True, **options):
    """A HEIC with tiles, EXIF, XMP, a preview, and an auxiliary picture as a phone has for HDR."""
    buf = io.BytesIO()
    options = {"quality": 85, "exif": exif(), "xmp": XMP, "icc_profile": SRGB, "thumbnails": [160], **options}
    scene(*size).save(buf, "HEIF", tile_size=tile, **options)
    file = heif_edit.Heif(buf.getvalue())
    for kind, value in ((b"irot", turn), (b"imir", mirror)):
        if value:
            file.props.append((kind, bytes([value & 3])))
            file.links[file.primary].append((True, len(file.props)))
    if extra:
        data, props = heif_edit.encode(scene(320, 200), 60, {})
        item = max(file.items) + 1
        file.items[item], file.links[item] = (False, data), []
        for prop in props:
            file.props.append(prop)
            file.links[item].append((prop[0] == b"hvcC", len(file.props)))
        file.props.append((b"auxC", b"\0\0\0\0urn:com:apple:photo:2020:aux:hdrgainmap\0"))
        file.links[item].append((True, len(file.props)))
        file.refs.append((b"auxl", item, [file.primary]))
        meta = []
        for kind, body in file.meta:
            if kind == b"iinf":
                count, = struct.unpack_from(">H", body, 4)
                body = body[:4] + struct.pack(">H", count + 1) + body[6:] + heif_edit.box(
                    b"infe", struct.pack(">IHH", 2 << 24, item, 0), b"hvc1\0")
            elif kind == b"iref":
                body += heif_edit.box(b"auxl", struct.pack(">HHH", item, 1, file.primary))
            meta.append((kind, body))
        file.meta = meta
    return file.write()


def png(size=(500, 400), mode="RGBA"):
    im = scene(*size, "RGB")
    if mode == "RGBA":
        im.putalpha(128)
    elif mode != "RGB":
        im = im.quantize(16) if mode == "P" else im.convert(mode)
    info = PngInfo()
    info.add_text("Comment", "keep me")
    buf = io.BytesIO()
    im.save(buf, "PNG", pnginfo=info, dpi=(144, 144))
    return buf.getvalue()


def make_folder(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    files = {"IMG_2.jpg": jpeg(scene(1200, 800), exif=exif()), "IMG_10.JPG": hdr_jpeg(6, (1200, 900))[0],
             "phone.HEIC": heic(), "screenshot.png": png(), "notes.txt": b"not an image"}
    for name, data in files.items():
        (folder / name).write_bytes(data)


if __name__ == "__main__":
    make_folder(sys.argv[1])
