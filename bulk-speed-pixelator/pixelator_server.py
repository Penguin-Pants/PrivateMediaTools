"""Bulk Speed Pixelator local server.

Double-click bulk-speed-pixelator.pyw to start. The server binds to 127.0.0.1 only, serves
bulk-speed-pixelator-index.html and writes pixelated copies to the "pixelated" subfolder.
Originals are never written (D-001). See docs/plans/11-python-launcher.md.
"""
import argparse
import base64
import binascii
import datetime
import gzip
import io
import json
import math
import os
import queue
import re
import secrets
import struct
import sys
import tempfile
import threading
import time
import warnings
import webbrowser
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import heic_grid
import jobfile
import people
from jobfile import JobError
from photos import FolderPhotos, JobPhotos, boxes_dir, job_of

warnings.filterwarnings("ignore", module="jpeglib")

try:
    import jpeglib
    import numpy
    import piexif
    import pillow_heif
    from PIL import Image, ImageDraw, ImageOps

    pillow_heif.register_heif_opener()
    IMPORT_ERROR = None
except ImportError as err:  # reported by main()
    IMPORT_ERROR = err
    Image = None

OUT_DIR = "pixelated"
IMAGE_EXT = re.compile(r"\.(jpe?g|png|heic|heif)$", re.IGNORECASE)
APP1_LIMIT = 65533
MAX_BOXES = 200
MIN_BLOCKS, MAX_BLOCKS = 3, 64
PAGE = "bulk-speed-pixelator-index.html"
DESIGN = Path(__file__).resolve().parent / "design"
DESIGN_TYPES = {".css": "text/css; charset=utf-8", ".woff2": "font/woff2"}
DESIGN_FILES = {"/design/" + p.relative_to(DESIGN).as_posix(): p for p in DESIGN.rglob("*") if p.suffix in DESIGN_TYPES}
EPOCH_AS_FILETIME = 116_444_736_000_000_000  # 1970-01-01 in 100 ns units since 1601-01-01
MAX_BODY = 1_000_000
if Image is not None:
    INVERSE = {2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180, 4: Image.Transpose.FLIP_TOP_BOTTOM,
               5: Image.Transpose.TRANSPOSE, 6: Image.Transpose.ROTATE_90, 7: Image.Transpose.TRANSVERSE,
               8: Image.Transpose.ROTATE_270}
    FORWARD = {**INVERSE, 6: Image.Transpose.ROTATE_270, 8: Image.Transpose.ROTATE_90}

XMP_PREFIX = b"http://ns.adobe.com/xap/1.0/\0"
XMP_EXT_PREFIX = b"http://ns.adobe.com/xmp/extension/\0"
THUMBNAILS_NAME = rb"(?:[A-Za-z_][\w.-]*:)?Thumbnails"
THUMBNAILS = rb"<(" + THUMBNAILS_NAME + rb")\b(?:[^>]*[^/>])?>.*?</\1\s*>"
MOVIE_NS = b"https://github.com/Penguin-Pants/PrivateMediaTools/ns/movie/1.0/"  # Frame Extractor writes it
MOVIE_HEADER_LIMIT = 256 * 1024 * 1024
PHOTOSHOP_PREFIX = b"Photoshop 3.0\0"


# ---------- File dates ----------

def created_ns(st):
    ns = getattr(st, "st_birthtime_ns", None)  # Python 3.12+ on Windows, macOS
    if ns is None and os.name == "nt":
        ns = st.st_ctime_ns  # creation time on Windows before Python 3.12
    if ns is None and hasattr(st, "st_birthtime"):
        ns = round(st.st_birthtime * 1_000_000_000)
    return ns


def to_filetime(ns):
    return ns // 100 + EPOCH_AS_FILETIME


def set_windows_times(path, created, accessed, modified):
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    ptr = ctypes.POINTER(wintypes.FILETIME)
    kernel32.SetFileTime.restype = wintypes.BOOL
    kernel32.SetFileTime.argtypes = [wintypes.HANDLE, ptr, ptr, ptr]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    def filetime(ns):
        if ns is None:
            return None
        value = to_filetime(ns)
        return ctypes.byref(wintypes.FILETIME(value & 0xFFFFFFFF, value >> 32))

    FILE_WRITE_ATTRIBUTES = 0x100
    SHARE_ALL = 0x7
    OPEN_EXISTING = 3
    handle = kernel32.CreateFileW(str(path), FILE_WRITE_ATTRIBUTES, SHARE_ALL, None, OPEN_EXISTING, 0, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not kernel32.SetFileTime(handle, filetime(created), filetime(accessed), filetime(modified)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(handle)


def parse_date_taken(value, offset, subsec):
    """Return EXIF Date taken as ns since 1970 UTC, or None if it is missing or not valid."""
    m = re.fullmatch(r"\s*(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})\s*", value or "")
    if not m:
        return None
    try:
        when = datetime.datetime(*map(int, m.groups()))
    except ValueError:
        return None
    digits = re.match(r"\d+", (subsec or "").strip())
    if digits:
        when = when.replace(microsecond=int(digits.group()[:6].ljust(6, "0")))
    off = re.fullmatch(r"\s*([+-])(\d{2}):(\d{2})\s*", offset or "")
    # EXIF offsets lie between -12:00 and +14:00; an offset out of range counts as missing.
    if off and int(off.group(2)) <= 14 and int(off.group(3)) < 60:
        minutes = int(off.group(2)) * 60 + int(off.group(3))
        sign = 1 if off.group(1) == "+" else -1
        when = when.replace(tzinfo=datetime.timezone(datetime.timedelta(minutes=sign * minutes)))
    try:
        seconds = when.timestamp()  # no offset: this computer's local time (D-020)
    except (OverflowError, OSError, ValueError):
        return None
    return int(round(seconds * 1_000_000)) * 1000


def date_taken_ns(path):
    """Return the photo's EXIF Date taken (DateTimeOriginal) in ns, or None."""
    try:
        with Image.open(path) as im:
            ifd = im.getexif().get_ifd(0x8769)
    except Exception:  # noqa: BLE001 - no readable EXIF: keep the file dates
        return None

    def text(tag):
        value = ifd.get(tag)
        if isinstance(value, bytes):
            value = value.decode("ascii", "replace")
        return value.strip("\0 ") if isinstance(value, str) else None
    try:
        return parse_date_taken(text(0x9003), text(0x9011), text(0x9291))
    except (ValueError, OverflowError, OSError):  # not a usable date: keep the file dates
        return None


def set_other_times(path, created, accessed, modified):
    os.utime(path, ns=(accessed, modified))


def set_macos_times(path, created, accessed, modified):
    import ctypes

    # Darwin setattrlist(2), ATTR_CMN_CRTIME. Set birth time after utime
    # because moving mtime backwards can also move birth time on macOS.
    set_other_times(path, created, accessed, modified)
    if created is None:
        return
    attrs = struct.pack("=HH5I", 5, 0, 0x200, 0, 0, 0, 0)
    stamp = struct.pack("=qq", *divmod(created, 1_000_000_000))
    setter = ctypes.CDLL(None, use_errno=True).setattrlist
    setter.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong]
    if setter(os.fsencode(path), attrs, stamp, len(stamp), 0):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), path)


def default_setter():
    if sys.platform == "darwin":
        return set_macos_times
    return set_windows_times if os.name == "nt" else set_other_times


# ---------- Folder listing and display ----------

def image_type(name):
    lower = name.lower()
    if lower.endswith(".png"):
        return "png"
    if lower.endswith((".heic", ".heif")):
        return "heif"
    return "jpeg"


def list_images(folder):
    with os.scandir(folder) as it:
        return [{"name": e.name, "type": image_type(e.name)} for e in it
                if e.is_file() and IMAGE_EXT.search(e.name)]


def saved_names(folder):
    out = Path(folder) / OUT_DIR
    if not out.is_dir():
        return []
    return sorted(e.name for e in os.scandir(out) if e.is_file() and not e.name.startswith("."))


def upright(path):
    """Open a photo as the page shows it: upright, with a mode that PNG can store. Returns (image, ICC profile)."""
    im = Image.open(path)
    if image_type(str(path)) != "heif":
        im = ImageOps.exif_transpose(im)  # HEIC is upright on open (E1)
    icc = im.info.get("icc_profile")
    if im.mode == "P":
        im = im.convert("RGBA" if "transparency" in im.info else "RGB")
    elif im.mode == "LA":
        im = im.convert("RGBA")
    elif im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGB")
    return im, icc


def display_png(path, suggestions=None):
    im, icc = upright(path)
    if suggestions is not None:
        try:
            from face_detection import detect
            suggestions["faces"] = detect(im, MAX_BOXES)
        except Exception:  # Keep manual editing available if the model or runtime fails.
            suggestions["faces"] = None
    buf = io.BytesIO()
    im.save(buf, "PNG", compress_level=1, icc_profile=icc)  # explicit (E8): correct preview colors
    return buf.getvalue()


def face_box(value):
    """A box for face matching: four finite numbers, a positive size."""
    def number(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    if not (isinstance(value, dict) and all(number(value.get(k)) for k in ("x", "y", "w", "h"))
            and value["w"] > 0 and value["h"] > 0):
        raise ValueError("bad box")
    return {k: value[k] for k in ("x", "y", "w", "h")}


# ---------- Pixelation ----------

def validate_boxes(value, least=1):
    def number(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)

    if not isinstance(value, list) or not least <= len(value) <= MAX_BOXES:
        raise ValueError("bad boxes")
    for box in value:
        if not (isinstance(box, dict) and all(number(box.get(k)) for k in ("x", "y", "w", "h"))
                and box["w"] > 0 and box["h"] > 0
                and isinstance(box.get("n"), int) and not isinstance(box.get("n"), bool)
                and MIN_BLOCKS <= box["n"] <= MAX_BLOCKS and box.get("shape") in ("rect", "ellipse")):
            raise ValueError("bad boxes")
    return [{key: box[key] for key in ("x", "y", "w", "h", "n", "shape")} for box in value]


def pixelate(src_img, boxes):
    """Return (pixelated copy, L mask of changed areas). Boxes use src_img coordinates."""
    # D-015: same rule as blockSize() and pixelate() in the page.
    out = src_img.copy()
    mask = Image.new("L", src_img.size, 0)
    for box in boxes:
        x, y, w, h, n = box["x"], box["y"], box["w"], box["h"], box["n"]
        b = max(2, math.floor(max(w, h) / n + 0.5))
        sw, sh = max(1, math.ceil(w / b)), max(1, math.ceil(h / b))
        x0, y0 = max(0, math.floor(x)), max(0, math.floor(y))
        x1, y1 = min(src_img.width, math.ceil(x + w)), min(src_img.height, math.ceil(y + h))
        if x1 <= x0 or y1 <= y0:
            continue
        small = src_img.crop((x0, y0, x1, y1)).resize((sw, sh), Image.Resampling.BOX)
        big = small.resize((x1 - x0, y1 - y0), Image.Resampling.NEAREST)
        box_mask = Image.new("L", big.size, 255 if box["shape"] == "rect" else 0)
        if box["shape"] == "ellipse":
            ImageDraw.Draw(box_mask).ellipse((0, 0, big.width - 1, big.height - 1), fill=255)
        out.paste(big, (x0, y0), box_mask)  # replaces every band, alpha included
        mask.paste(255, (x0, y0), box_mask)  # union; never clear earlier boxes
    return out, mask


def pixelate_oriented(img, boxes, orientation):
    """Boxes are upright; img is stored. Return the stored result and mask."""
    if orientation not in FORWARD:
        return pixelate(img, boxes)
    up, mask = pixelate(img.transpose(FORWARD[orientation]), boxes)
    return up.transpose(INVERSE[orientation]), mask.transpose(INVERSE[orientation])


# ---------- Embedded previews (D-019) ----------

def blank_jpegs(data):
    # D-019: embedded previews can show the unpixelated face.
    buf = bytearray(data)
    pos = 0
    while (start := buf.find(b"\xff\xd8\xff", pos)) != -1:
        end = buf.find(b"\xff\xd9", start + 3)
        end = len(buf) if end == -1 else end + 2
        buf[start:end] = bytes(end - start)
        pos = end
    return bytes(buf)


def blank_movie_pictures(xmp):
    # D-029: frames from an earlier Frame Extractor have the header of the movie, sometimes with a thumbnail.
    if MOVIE_NS not in xmp:
        return xmp

    def clean(data):
        data = blank_jpegs(data)
        while (start := data.find(b"\x89PNG\r\n\x1a\n")) != -1:
            end = data.find(b"IEND", start)
            end = len(data) if end == -1 else end + 4
            data = data[:start] + bytes(end - start) + data[end:]
        # An XMP packet in the header can have thumbnails too.
        return re.sub(THUMBNAILS, lambda hit: b" " * len(hit[0]), data, flags=re.S)

    def tag(hit):
        try:
            data = base64.b64decode(hit[2], validate=True)
        except binascii.Error:
            return hit[1]
        new = clean(data)
        return hit[0] if new == data else hit[1] + base64.b64encode(new)

    def header(hit):
        try:
            unpack = zlib.decompressobj(31)  # gzip
            data = unpack.decompress(base64.b64decode(hit[2], validate=True), MOVIE_HEADER_LIMIT)
            if not unpack.eof:
                return hit[1]  # damaged or too large to examine: leave it out
        except (binascii.Error, zlib.error):
            return hit[1]
        new = clean(data)
        return hit[0] if new == data else hit[1] + base64.b64encode(gzip.compress(new, mtime=0))

    xmp = re.sub(rb"(\bbase64:)([A-Za-z0-9+/=]+)", tag, xmp)
    # An element, or an attribute if another program wrote the XMP again.
    return re.sub(rb"(:Header(?:\s*=\s*[\"']|(?:\s[^<>]*)?>))([^<\"']+)", header, xmp)


def strip_xmp_thumbnails(xmp):
    # D-019: embedded previews can show the unpixelated face.
    # Remove every element whose local name is Thumbnails, with any prefix or a default namespace.
    # This can also remove a Thumbnails element of another namespace; for privacy that is acceptable.
    name = THUMBNAILS_NAME
    xmp = blank_movie_pictures(xmp)
    xmp = re.sub(rb"<(" + name + rb")\b[^>]*/>", b"", xmp, flags=re.S)
    while True:
        new = re.sub(THUMBNAILS, b"", xmp, flags=re.S)
        if new == xmp:
            return xmp
        xmp = new


def strip_app13_thumbnails(payload):
    # D-019: embedded previews can show the unpixelated face.
    if not payload.startswith(PHOTOSHOP_PREFIX):
        return None
    out, i = [PHOTOSHOP_PREFIX], len(PHOTOSHOP_PREFIX)
    try:
        while i < len(payload):
            if payload[i:i + 4] != b"8BIM":
                if payload[i:].strip(b"\0"):
                    return None
                out.append(payload[i:])
                break
            start = i
            rid = struct.unpack(">H", payload[i + 4:i + 6])[0]
            name_len = payload[i + 6]
            i += 6 + 1 + name_len
            if (1 + name_len) % 2:
                i += 1
            size = struct.unpack(">I", payload[i:i + 4])[0]
            i += 4 + size + (size % 2)
            if i > len(payload) + 1:
                return None
            if rid not in (0x0409, 0x040C):
                out.append(payload[start:i])
    except (struct.error, IndexError):
        return None
    return b"".join(out)


# ---------- EXIF ----------

def new_exif(raw, out_img_stored, fmt):
    """Return the EXIF payload for the copy (starts with Exif\\0\\0), or None if there is none."""
    if not raw:
        return None
    try:
        d = piexif.load(raw)
        changed = False
        if fmt == "heif":  # rotation is applied to the pixels (E1)
            for tag, value in ((piexif.ExifIFD.PixelXDimension, out_img_stored.width),
                               (piexif.ExifIFD.PixelYDimension, out_img_stored.height)):
                if tag in d["Exif"] and d["Exif"][tag] != value:
                    d["Exif"][tag] = value
                    changed = True
        note = d["Exif"].get(piexif.ExifIFD.MakerNote)
        if note:
            blanked = blank_jpegs(note)
            if blanked != note:
                d["Exif"][piexif.ExifIFD.MakerNote] = blanked
                changed = True
        if not d["thumbnail"] and not changed:
            return raw  # byte-identical (D-012)
        if d["thumbnail"]:
            # D-008: a face in the old thumbnail must not survive.
            size = Image.open(io.BytesIO(d["thumbnail"])).size
            thumb = out_img_stored.convert("RGB").resize(size, Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            thumb.save(buf, "JPEG", quality=90)
            d["thumbnail"] = buf.getvalue()
        b = piexif.dump(d)
        if fmt == "jpeg" and len(b) > APP1_LIMIT:
            d["thumbnail"] = None
            d["1st"] = {}
            b = piexif.dump(d)
            if len(b) > APP1_LIMIT:
                raise ValueError("EXIF is too large for a JPEG file")
        return b
    except ValueError as err:
        if str(err) == "EXIF is too large for a JPEG file":
            raise
    except Exception:  # noqa: BLE001 - any piexif failure takes the fallback
        pass
    # piexif failed; Pillow keeps EXIF but drops the thumbnail (D-008).
    ex = Image.Exif()
    ex.load(raw[6:] if raw.startswith(b"Exif\0\0") else raw)
    b = ex.tobytes()
    if not b.startswith(b"Exif\0\0"):
        b = b"Exif\0\0" + b
    return blank_jpegs(b)  # D-019: same length, so offsets stay valid


# ---------- JPEG ----------

def jpeg_segments(data):
    """Return (marker, payload, start, end) for each segment before SOS, and the SOS offset."""
    if data[:2] != b"\xff\xd8":
        raise ValueError("This file is not a JPEG. No copy was written.")
    segs, i = [], 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            raise ValueError("This JPEG file is damaged. No copy was written.")
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker == 0xDA:
            return segs, i
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        segs.append((marker, data[i + 4:i + 2 + length], i, i + 2 + length))
        i += 2 + length
    raise ValueError("This JPEG file is damaged. No copy was written.")


def _segment(marker, payload):
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload


def is_meta(marker):
    return 0xE0 <= marker <= 0xEF or marker == 0xFE


def late_segments(data, sos):
    """Return (marker, payload) for each APP and COM segment after the first SOS, up to EOI."""
    segs, i = [], sos
    while i + 1 < len(data):
        marker = data[i + 1]
        if marker == 0xD9:
            return segs
        if marker == 0xFF or marker == 0x01 or 0xD0 <= marker <= 0xD7:
            i += 1 if marker == 0xFF else 2
        else:
            if i + 4 > len(data):
                return segs
            length = struct.unpack(">H", data[i + 2:i + 4])[0]
            if is_meta(marker):
                segs.append((marker, data[i + 4:i + 2 + length]))
            i += 2 + length
        # Skip entropy-coded data: stop at 0xFF that is not a stuffed 0x00 or a restart marker.
        while True:
            i = data.find(b"\xff", i)
            if i < 0 or i + 1 >= len(data):
                return segs  # truncated file without EOI: keep what was found
            nxt = data[i + 1]
            if nxt != 0x00 and not 0xD0 <= nxt <= 0xD7:
                break
            i += 2
    return segs


def keep_segment(marker, payload, fix_exif):
    """Return the payload to write for one APP or COM segment, or None to drop it."""
    # D-018: gain maps and depth maps show faces; drop them.
    if marker == 0xE2 and payload.startswith(b"MPF\0"):
        return None
    if marker == 0xE1 and payload.startswith(XMP_EXT_PREFIX):
        return None
    # D-019: APP0 thumbnails can show the face. Drop JFXX; keep JFIF fields without the thumbnail.
    if marker == 0xE0 and payload.startswith(b"JFXX\0"):
        return None
    if marker == 0xE0 and payload.startswith(b"JFIF\0") and len(payload) > 14:
        return payload[:12] + b"\0\0"
    if marker == 0xE1 and payload.startswith(b"Exif\0\0"):
        # D-008, D-019: every EXIF segment, also one after the first scan, gets a new thumbnail.
        new = fix_exif(payload)
        return payload if new is None else new
    if marker == 0xE1 and payload.startswith(XMP_PREFIX):
        return XMP_PREFIX + strip_xmp_thumbnails(payload[len(XMP_PREFIX):])
    if marker == 0xED:
        return strip_app13_thumbnails(payload)
    return payload


def splice_jpeg(src, enc, fix_exif):
    # D-012: keep every original APP and COM segment in order, also those after the first scan.
    src_segs, src_sos = jpeg_segments(src)
    early = [(m, p) for m, p, _, _ in src_segs if is_meta(m)]

    def write(segs):
        out = []
        for marker, payload in segs:
            payload = keep_segment(marker, payload, fix_exif)
            if payload is not None:
                out.append(_segment(marker, payload))
        return b"".join(out)
    segs, sos = jpeg_segments(enc)
    body_start = next((start for marker, _, start, _ in segs if not is_meta(marker)), sos)
    end = enc.rfind(b"\xff\xd9")
    # Segments that followed the first scan go just before EOI: the new scans differ from the old ones.
    return (b"\xff\xd8" + write(early) + enc[body_start:end]
            + write(late_segments(src, src_sos)) + b"\xff\xd9")


def save_jpeg(src_bytes, boxes):
    # D-013: re-encode only the blocks a box touches; all other blocks stay bit-identical.
    tmpdir = tempfile.mkdtemp(prefix="pixelator-")
    paths = [os.path.join(tmpdir, n) for n in ("src.jpg", "enc.jpg", "out.jpg")]
    try:
        Path(paths[0]).write_bytes(src_bytes)
        dct = jpeglib.read_dct(paths[0])
        if dct.num_components not in (1, 3):
            raise ValueError("This JPEG type is not supported (CMYK). No copy was written.")
        spatial = jpeglib.read_spatial(paths[0]).spatial
        gray = spatial.ndim == 3 and spatial.shape[2] == 1
        stored = Image.fromarray(spatial[..., 0] if gray else spatial)
        pil = Image.open(io.BytesIO(src_bytes))
        orientation = pil.getexif().get(0x0112, 1)
        out, mask = pixelate_oriented(stored, boxes, orientation)
        new = numpy.asarray(out)
        if gray:
            new = new[..., None]
        changed = numpy.asarray(mask) > 0
        o = jpeglib.from_spatial(new, jpeglib.JCS_GRAYSCALE) if gray else jpeglib.from_spatial(new)
        o.samp_factor = dct.samp_factor
        o.write_spatial(paths[1], qt=dct.qt)
        enc = jpeglib.read_dct(paths[1])
        same_tables = (enc.samp_factor.tolist() == dct.samp_factor.tolist() and all(
            numpy.array_equal(enc.get_component_qt(c), dct.get_component_qt(c)) for c in range(dct.num_components)))
        if not same_tables:
            raise ValueError("This JPEG type is not supported (quantization tables). No copy was written.")
        vmax, hmax = int(dct.samp_factor[:, 0].max()), int(dct.samp_factor[:, 1].max())
        names = ("Y", "Cb", "Cr")[:dct.num_components]
        for c, name in enumerate(names):
            fh = 8 * vmax // int(dct.samp_factor[c][0])
            fw = 8 * hmax // int(dct.samp_factor[c][1])
            dst, srcb = getattr(dct, name), getattr(enc, name)
            rows, cols = dst.shape[:2]
            m = numpy.zeros((rows * fh, cols * fw), bool)
            hh, ww = min(changed.shape[0], m.shape[0]), min(changed.shape[1], m.shape[1])
            m[:hh, :ww] = changed[:hh, :ww]
            touched = m.reshape(rows, fh, cols, fw).any(axis=(1, 3))
            dst[touched] = srcb[touched]
        dct.write_dct(paths[2])
        return splice_jpeg(src_bytes, Path(paths[2]).read_bytes(), lambda raw: new_exif(raw, out, "jpeg"))
    finally:
        for p in paths:
            if os.path.exists(p):
                os.remove(p)
        os.rmdir(tmpdir)


# ---------- PNG ----------

def png_chunks(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("This file is not a PNG. No copy was written.")
    out, i = [], 8
    while i + 8 <= len(data):
        length = struct.unpack(">I", data[i:i + 4])[0]
        out.append((data[i + 4:i + 8], data[i + 8:i + 8 + length]))
        i += 12 + length
    return out


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def _strip_itxt_xmp(data):
    keyword, _, rest = data.partition(b"\0")
    if keyword != b"XML:com.adobe.xmp" or len(rest) < 2:
        return data
    flag, method, rest = rest[0], rest[1], rest[2:]
    lang, _, rest = rest.partition(b"\0")
    translated, _, text = rest.partition(b"\0")
    text = zlib.decompress(text) if flag == 1 else text
    text = strip_xmp_thumbnails(text)
    text = zlib.compress(text) if flag == 1 else text
    return keyword + b"\0" + bytes([flag, method]) + lang + b"\0" + translated + b"\0" + text


def save_png(src_bytes, boxes):
    # D-012: keep every chunk; only IDAT (and eXIf thumbnail) changes.
    unsupported = "This PNG type is not supported (palette or 16-bit). No copy was written."
    chunks = png_chunks(src_bytes)
    ihdr = chunks[0][1]
    if chunks[0][0] != b"IHDR" or ihdr[8] != 8 or ihdr[9] not in (0, 2, 4, 6):
        raise ValueError(unsupported)
    if any(kind == b"acTL" for kind, _ in chunks):
        raise ValueError("Animated PNG files are not supported. No copy was written.")
    im = Image.open(io.BytesIO(src_bytes))
    im.load()
    if im.mode not in ("L", "LA", "RGB", "RGBA"):
        raise ValueError(unsupported)
    orientation = im.getexif().get(0x0112, 1)
    plain = im.copy()
    plain.info = {}
    out, _ = pixelate_oriented(plain, boxes, orientation)
    buf = io.BytesIO()
    out.save(buf, "PNG", compress_level=9)
    new_chunks = png_chunks(buf.getvalue())
    new_ihdr = new_chunks[0][1]
    if new_ihdr[:10] != ihdr[:10]:
        raise ValueError(unsupported)
    new_idat = [data for kind, data in new_chunks if kind == b"IDAT"]
    parts, idat_done = [src_bytes[:8]], False
    for kind, data in chunks:
        if kind == b"IHDR":
            data = new_ihdr
        elif kind == b"IDAT":
            if not idat_done:
                parts.extend(_chunk(b"IDAT", d) for d in new_idat)
                idat_done = True
            continue
        elif kind == b"eXIf":
            exif = new_exif(b"Exif\0\0" + data, out, "png")
            data = exif[6:] if exif else data
        elif kind == b"iTXt":
            data = _strip_itxt_xmp(data)
        parts.append(_chunk(kind, data))
    return b"".join(parts)


# ---------- HEIC ----------

def save_heif(src_path, boxes):
    hf = pillow_heif.open_heif(src_path)
    if hf.info.get("bit_depth", 8) > 8:
        raise ValueError("HEIC files with more than 8 bits are not supported. No copy was written.")
    with Image.open(src_path) as im:  # upright (E1)
        im.load()
        info = dict(im.info)
        plain = im.convert("RGBA" if im.mode in ("RGBA", "LA") else "RGB")
    plain.info = {}
    out, mask = pixelate(plain, boxes)
    out.info = {}
    xmp = info.get("xmp")
    kwargs = {
        "chroma": info.get("chroma") or 420,
        "exif": new_exif(info.get("exif"), out, "heif"),
        "xmp": strip_xmp_thumbnails(xmp) if xmp else None,
    }
    for key in ("icc_profile", "thumbnails"):
        if info.get(key):
            kwargs[key] = info[key]
    nclx = info.get("nclx_profile")
    if nclx:
        for key in ("color_primaries", "transfer_characteristics", "matrix_coefficients", "full_range_flag"):
            kwargs[key] = nclx[key]
    if info.get("tiling"):
        source = Path(src_path).read_bytes()
        try:
            return heic_grid.edit(source, out, mask, kwargs)
        except (heic_grid.UnsupportedGrid, KeyError, IndexError, struct.error):
            # Unsupported item layouts use the same size target as untiled photos.
            pass
    return encode_heif_near_size(out, kwargs, Path(src_path).stat().st_size)


def encode_heif_near_size(image, options, target):
    """Bound the number of full-image encodes and keep the closest result."""
    low, high, quality = 1, 100, 60
    best = None
    for _ in range(5):
        buf = io.BytesIO()
        image.save(buf, "HEIF", quality=quality, **options)
        data = buf.getvalue()
        if best is None or abs(len(data) - target) < abs(len(best) - target):
            best = data
        if abs(len(data) - target) <= target * 0.05:
            break
        if len(data) > target:
            high = quality - 1
        else:
            low = quality + 1
        if low > high:
            break
        quality = (low + high) // 2
    return best


def encode_copy(src, fmt, boxes):
    if fmt == "jpeg":
        return save_jpeg(Path(src).read_bytes(), boxes)
    if fmt == "png":
        return save_png(Path(src).read_bytes(), boxes)
    return save_heif(src, boxes)


def write_copy(src, out, boxes, place, setter=None):
    """Write the covered copy of src in the folder out. place(partial) gives it its name."""
    boxes = validate_boxes(boxes)
    # D-020: read the dates first, so a date problem cannot leave a half-finished save.
    taken = date_taken_ns(src)
    data = encode_copy(src, image_type(src.name), boxes)
    out.mkdir(exist_ok=True)
    # D-001: never write originals, even through a link.
    if (out.is_symlink() or not out.is_dir()
            or os.path.realpath(out) != os.path.join(os.path.realpath(out.parent), out.name)
            or os.path.samefile(out, src.parent)):
        raise ValueError(f"The {out.name} folder must be a normal subfolder.")
    tmp = out / f".partial-{secrets.token_hex(8)}"  # short: a long photo name must still fit
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o644)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        # D-020: the copy's file dates are the photo's Date taken; without one, the original's file dates.
        if taken is not None:
            times = (taken, taken, taken)
        else:
            st = src.stat()
            times = (created_ns(st), st.st_atime_ns, st.st_mtime_ns)
        (setter or default_setter())(tmp, *times)  # the rename keeps them
        place(tmp)
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)


def save_copy(folder, name, boxes, setter=None):
    folder = Path(folder)
    if "/" in name or "\\" in name or name not in {i["name"] for i in list_images(folder)}:
        raise ValueError("unknown photo")
    out = folder / OUT_DIR
    write_copy(folder / name, out, boxes, lambda tmp: os.replace(tmp, out / name), setter)


def open_photos(path, boxes_folder):
    """Return the photos of a job or of a plain folder, with their saved boxes."""
    folder = Path(path)

    def check(boxes):
        return validate_boxes(boxes, 0)
    if job := job_of(folder):
        photos = JobPhotos(job, check, write_copy)
        photos.people = people.People(job / "people.json")  # face data goes with the job (D-027)
    else:
        photos = FolderPhotos(folder, [i["name"] for i in list_images(folder)], saved_names(folder),
                              check, save_copy, boxes_folder)
        photos.people = people.People()  # for a plain folder it stays in memory only
    photos.warning = photos.warning or photos.people.warning
    return photos


# ---------- HTTP server ----------

class Handler(BaseHTTPRequestHandler):
    server_version = "BulkSpeedPixelator"

    def log_message(self, *args):
        pass

    def send_json(self, status, obj=None):
        body = b"" if obj is None else json.dumps(obj).encode()
        self.send_response(status)
        if obj is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def checked(self):
        srv = self.server
        if self.headers.get("Host") != f"127.0.0.1:{srv.server_address[1]}":
            self.send_json(403, {"error": "forbidden"})
            return None
        url = urlparse(self.path)
        if url.path.startswith("/api/"):
            if not secrets.compare_digest(self.headers.get("X-Pixelator-Token", "").encode("utf-8", "replace"), srv.token.encode()):
                self.send_json(401, {"error": "missing or wrong token"})
                return None
            srv.last_ping = time.monotonic()
        return url

    def photo_path(self, url):
        """Return (photos, photo id) for this request's session, or None after an error reply."""
        query = parse_qs(url.query)
        photo = query.get("id", [""])[0]
        # Read the state once: opening a folder replaces it in one step, so photos and session always match.
        session, photos = self.server.state
        # A tab that opened an earlier folder must not read or write the current one.
        if session is None or query.get("session", [""])[0] != session:
            self.send_json(409, {"error": "another folder was opened in a different tab. Reload this tab"})
            return None
        if photo not in photos.paths:
            self.send_json(404, {"error": "unknown photo"})
            return None
        return photos, photo

    def open_photos(self, path):
        """Open a folder for this tab. Returns the reply for the page."""
        srv = self.server
        photos = open_photos(path, srv.boxes_dir)
        session = secrets.token_hex(8)
        files = [{**file, "type": image_type(file["name"])} for file in photos.listing()]
        srv.state = (session, photos)
        return {"job": isinstance(photos, JobPhotos), "folder": photos.title, "out": photos.out.name, "files": files, "session": session,
                "warning": photos.warning, "people": photos.people.summary(), "recognition": people.available()}

    def session_photos(self, url):
        """Return the open photos if this request belongs to the current session, else reply 409 and return None."""
        session, photos = self.server.state
        if session is None or parse_qs(url.query).get("session", [""])[0] != session:
            self.send_json(409, {"error": "another folder was opened in a different tab. Reload this tab"})
            return None
        return photos

    def people_request(self, url, body):
        """Handle /api/people/*. Face data never goes in a reply, only names and counts."""
        action = url.path.rsplit("/", 1)[1]
        photo = self.photo_path(url) if action in ("mark", "matches") else None
        photos = photo[0] if photo else self.session_photos(url) if action in ("remove", "delete") else None
        if photos is None:
            if action not in ("mark", "matches", "remove", "delete"):
                self.send_json(404, {"error": "not found"})
            return
        try:
            value = json.loads(body or b"{}")
            if action == "matches":
                boxes = value["boxes"]
                if not isinstance(boxes, list) or len(boxes) > MAX_BOXES:
                    raise ValueError
                boxes = [face_box(b) for b in boxes]
            elif action == "mark":
                box, person = face_box(value["box"]), value.get("person")
                if person is not None and not isinstance(person, str):
                    raise ValueError
            elif action == "remove":
                person = value["person"]
                if not isinstance(person, str):
                    raise ValueError
        except (ValueError, KeyError, TypeError):
            self.send_json(400, {"error": "bad request"})
            return
        marked = photos.people
        try:
            if action == "remove":
                marked.remove(person)
            elif action == "delete":
                marked.delete()
            elif action == "matches":
                found = [None] * len(boxes)
                if boxes and marked.summary() and people.available():
                    with self.server.preview_lock:
                        image = upright(photo[0].paths[photo[1]])[0].convert("RGB")
                    for i, box in enumerate(boxes):
                        try:
                            found[i] = marked.match(people.embed(image, box))
                        except people.NoFace:
                            pass  # no suggestion
                self.send_json(200, {"matches": found, "people": marked.summary()})
                return
            else:
                if not people.available():
                    raise people.NoFace("Face matching is not available. Install the packages in requirements.txt.")
                with self.server.preview_lock:
                    image = upright(photo[0].paths[photo[1]])[0].convert("RGB")
                reply = {"person": marked.mark(people.embed(image, box), person)}
                self.send_json(200, {**reply, "people": marked.summary()})
                return
        except people.NoFace as err:
            self.send_json(422, {"error": str(err)})
            return
        except KeyError:
            self.send_json(422, {"error": "This person is not marked. Mark the face again."})
            return
        except (OSError, JobError) as err:
            self.send_json(500, {"error": f"The face data could not be saved: {err}"})
            return
        except Exception as err:  # noqa: BLE001 - reported to the page
            self.send_json(500, {"error": str(err)})
            return
        self.send_json(200, {"people": marked.summary()})

    def do_GET(self):
        url = self.checked()
        if url is None:
            return
        srv = self.server
        if url.path in ("/", "/" + PAGE) or url.path in DESIGN_FILES:
            file = DESIGN_FILES.get(url.path) or Path(__file__).resolve().parent / PAGE
            body = file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", DESIGN_TYPES.get(file.suffix, "text/html; charset=utf-8"))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        elif url.path == "/api/image":
            photo = self.photo_path(url)
            if photo is None:
                return
            try:
                suggestions = {} if parse_qs(url.query).get("faces") == ["1"] else None
                with srv.preview_lock:
                    body = display_png(photo[0].paths[photo[1]], suggestions)
            except Exception as err:  # noqa: BLE001 - reported to the page
                self.send_json(500, {"error": str(err)})
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            if suggestions is not None:
                self.send_header("X-Face-Boxes", json.dumps(suggestions["faces"], separators=(",", ":")))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        url = self.checked()
        if url is None:
            return
        srv = self.server
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self.send_json(413, {"error": "request too large"})
            return
        body = self.rfile.read(length) if length else b""
        if url.path == "/api/ping":
            self.send_json(204)
        elif url.path == "/api/pick":
            path = srv.pick_path or srv.ask_folder()
            if not path:
                self.send_json(200, {"cancelled": True})
                return
            try:
                self.send_json(200, self.open_photos(path))
            except (OSError, JobError) as err:
                self.send_json(500, {"error": str(err)})
        elif url.path == "/api/start":
            reply = {"boxes": str(srv.boxes_dir)}
            if srv.job:
                try:
                    reply["opened"] = self.open_photos(srv.job)
                except (OSError, JobError) as err:
                    reply["error"] = f"The job could not be opened. {err}"
            self.send_json(200, reply)
        elif url.path == "/api/boxes":
            photo = self.photo_path(url)
            if photo is None:
                return
            try:
                value = json.loads(body)
                boxes, checked = validate_boxes(value["boxes"], 0), value.get("checked") is True
            except (ValueError, KeyError, TypeError):
                self.send_json(400, {"error": "bad boxes"})
                return
            try:
                photo[0].set_boxes(photo[1], boxes, checked and not boxes)
            except (OSError, JobError) as err:
                self.send_json(500, {"error": str(err)})
                return
            self.send_json(200, {"ok": True})
        elif url.path == "/api/save":
            photo = self.photo_path(url)
            if photo is None:
                return
            try:
                boxes = validate_boxes(json.loads(body)["boxes"])
            except (ValueError, KeyError, TypeError):
                self.send_json(400, {"error": "bad boxes"})
                return
            try:
                with srv.save_lock:
                    time.sleep(srv.save_delay)
                    warning = photo[0].save(photo[1], boxes)
            except Exception as err:  # noqa: BLE001 - reported to the page
                self.send_json(500, {"error": str(err)})
                return
            self.send_json(200, {"ok": True, "warning": warning})
        elif url.path.startswith("/api/people/"):
            self.people_request(url, body)
        elif url.path == "/api/open-output":
            photos = srv.state[1]
            if os.name == "nt" and photos is not None and photos.out.is_dir():
                os.startfile(photos.out)  # noqa: S606 - opens Explorer on the output folder
            self.send_json(204)
        else:
            self.send_json(404, {"error": "not found"})


def make_server(pick=None, port=0, idle_exit=300, save_delay=0.0, boxes=None):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    srv.token = secrets.token_hex(16)
    srv.state = (None, None)  # (session, photos), replaced as one value
    srv.boxes_dir = Path(boxes) if boxes else boxes_dir()
    srv.save_lock = threading.Lock()
    srv.preview_lock = threading.Lock()
    srv.last_ping = time.monotonic()
    srv.pick_path = pick
    srv.job = jobfile.from_environment()
    srv.idle_exit = idle_exit
    srv.save_delay = save_delay
    srv.pick_requests = queue.Queue()

    def ask_folder():
        reply = queue.Queue()
        srv.pick_requests.put(reply)
        return reply.get()

    srv.ask_folder = ask_folder
    return srv


def say(msg):
    try:
        if sys.stdout:  # pythonw has no console
            print(msg, flush=True)
    except OSError:  # a console-less parent can give a closed output handle
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="Bulk Speed Pixelator local server.")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--pick", metavar="PATH")
    parser.add_argument("--idle-exit", metavar="SECONDS", type=int, default=300)
    parser.add_argument("--save-delay", metavar="SECONDS", type=float, default=0.0, help="testing only")
    parser.add_argument("--boxes-dir", metavar="PATH", help="testing only")
    args = parser.parse_args(argv)
    if sys.version_info < (3, 10):
        sys.exit("Bulk Speed Pixelator needs Python 3.10 or newer.")
    if IMPORT_ERROR is not None:
        msg = "Missing packages. Open a terminal in the bulk-speed-pixelator folder and run: python -m pip install -r requirements.txt"
        try:
            import tkinter
            from tkinter import messagebox
            root = tkinter.Tk()
            root.withdraw()
            messagebox.showerror("Bulk Speed Pixelator", msg)
        except Exception:  # noqa: BLE001 - no GUI available
            pass
        sys.exit(f"{IMPORT_ERROR}\n{msg}")  # the launcher shows the last line

    srv = make_server(args.pick, args.port, args.idle_exit, args.save_delay, args.boxes_dir)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/{jobfile.launcher_query()}#t={srv.token}"
    say(f"Bulk Speed Pixelator: {url}")
    if not args.no_browser:
        webbrowser.open(url)

    def idle():
        # D-016: stop after idle_exit seconds without the page, never during a save.
        return time.monotonic() - srv.last_ping > srv.idle_exit and not srv.save_lock.locked()

    if args.pick:
        while not idle():
            time.sleep(0.1)
    else:
        import tkinter
        from tkinter import filedialog

        root = tkinter.Tk()
        root.withdraw()

        def poll():
            try:
                while True:
                    reply = srv.pick_requests.get_nowait()
                    root.attributes("-topmost", True)
                    reply.put(filedialog.askdirectory(title="Choose a photo folder", mustexist=True, parent=root))
            except queue.Empty:
                pass
            if idle():
                root.destroy()
                return
            root.after(100, poll)

        root.after(100, poll)
        root.mainloop()
    srv.shutdown()
    srv.server_close()


if __name__ == "__main__":
    main()
