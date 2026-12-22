"""Put a logo on one photo. Everything else in the file stays: metadata, color profile, HDR and depth data.

JPEG: only the 8x8 blocks under the logo change. PNG: lossless. HEIC: only the tiles under the logo change.
"""
import io
import math
import os
import re
import struct
import tempfile
import threading
import warnings
import zlib
from pathlib import Path

import jpeglib
import numpy
import pillow_heif
from PIL import Image, ImageCms, ImageOps

import heif_edit

warnings.filterwarnings("ignore", module="jpeglib")
pillow_heif.register_heif_opener()

IMAGE_EXT = re.compile(r"\.(jpe?g|png|heic|heif)$", re.IGNORECASE)
LIMITS = {"size": (1, 100), "margin": (0, 25), "opacity": (5, 100), "x": (0, 1), "y": (0, 1)}
DEFAULTS = {"size": 25, "margin": 3, "opacity": 70, "x": 1, "y": 1}
MAX_LOGO = 4096  # px, longest side
T = Image.Transpose
FORWARD = {2: T.FLIP_LEFT_RIGHT, 3: T.ROTATE_180, 4: T.FLIP_TOP_BOTTOM, 5: T.TRANSPOSE, 6: T.ROTATE_270,
           7: T.TRANSVERSE, 8: T.ROTATE_90}
UNDO = {T.ROTATE_90: T.ROTATE_270, T.ROTATE_270: T.ROTATE_90}  # the others undo themselves
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))


# ---------- Logo and position ----------

def check_settings(value):
    """Return the known settings as numbers inside their limits."""
    result = {}
    for key, (low, high) in LIMITS.items():
        number = value[key]
        if isinstance(number, bool) or not isinstance(number, (int, float)) or not low <= number <= high:
            raise ValueError(key)
        result[key] = number
    return result


def read_logo(data):
    """Return the logo as RGBA in sRGB. The page makes a PNG from an SVG file before this step."""
    try:
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError
        with Image.open(io.BytesIO(data), formats=["PNG"]) as im:
            icc = im.info.get("icc_profile")
            im.load()
            if im.mode.startswith("I"):  # 16-bit gray
                im = Image.fromarray((numpy.asarray(im) >> 8).astype("uint8"))
                icc = None
            logo = im.convert("RGBA")
    except Exception as err:  # noqa: BLE001 - damaged file or too many pixels
        raise ValueError("This logo cannot be read. Use a PNG or SVG file.") from err
    if not logo.getchannel("A").getbbox():
        raise ValueError("This logo is empty or fully transparent. Choose a different file.")
    if icc:
        logo = convert_colors(logo, icc, SRGB)
    logo.thumbnail((MAX_LOGO, MAX_LOGO), Image.Resampling.LANCZOS)
    logo.info = {}
    return logo


def convert_colors(image, source, target):
    """Convert RGBA between two color profiles. A profile that does not fit is ignored."""
    try:
        source, target = (p if isinstance(p, ImageCms.ImageCmsProfile) else ImageCms.ImageCmsProfile(io.BytesIO(p))
                          for p in (source, target))
        rgb = ImageCms.profileToProfile(image.convert("RGB"), source, target, outputMode="RGB")
    except (ImageCms.PyCMSError, OSError, TypeError, ValueError):
        return image
    rgb.putalpha(image.getchannel("A"))
    return rgb


def place(width, height, logo_width, logo_height, settings):
    """Return (left, top, width, height) of the logo on an upright photo. The page has the same rule in place().

    Size and margin are a percentage of the shorter side, so portrait and landscape photos get an equal logo.
    x and y go from 0 (left, top) to 1 (right, bottom) of the free space inside the margin.
    """
    def nearest(value):
        return math.floor(value + 0.5)
    short = min(width, height)
    scale = short * settings["size"] / 100 / max(logo_width, logo_height)
    w, h = max(1, nearest(logo_width * scale)), max(1, nearest(logo_height * scale))
    margin = short * settings["margin"] / 100

    def start(full, part, at):
        free = full - part - 2 * margin
        return nearest(margin + free * at if free > 0 else (full - part) / 2)
    return start(width, w, settings["x"]), start(height, h, settings["y"]), w, h


class Stamp:
    """One logo with its settings, for many photos."""

    def __init__(self, logo, settings):
        self.logo, self.settings = logo, settings

    def upright(self, photo, icc):
        """Return (photo with logo, mask of the changed pixels)."""
        x, y, w, h = place(*photo.size, *self.logo.size, self.settings)
        logo = self.logo.resize((w, h), Image.Resampling.LANCZOS, reducing_gap=3)
        if icc and photo.mode in ("RGB", "RGBA"):
            logo = convert_colors(logo, SRGB, icc)
        logo.putalpha(logo.getchannel("A").point(lambda a: math.floor(a * self.settings["opacity"] / 100 + 0.5)))
        out, area = photo.copy(), (x, y, x + w, y + h)
        out.paste(Image.alpha_composite(photo.crop(area).convert("RGBA"), logo).convert(photo.mode), area)
        mask = Image.new("L", photo.size, 0)
        mask.paste(logo.getchannel("A").point(lambda a: 255 if a else 0), area)
        return out, mask

    def stored(self, photo, turns, icc):
        """The same for pixels as they are in the file. turns make the photo upright."""
        for turn in turns:
            photo = photo.transpose(turn)
        out, mask = self.upright(photo, icc)
        for turn in reversed(turns):
            out, mask = (im.transpose(UNDO.get(turn, turn)) for im in (out, mask))
        return out, mask


def exif_turns(image):
    turn = FORWARD.get(image.getexif().get(0x0112))
    return [turn] if turn is not None else []


# ---------- EXIF preview ----------

def new_exif(raw, picture):
    """Put the logo in the small EXIF preview too. All other bytes stay. raw starts with Exif, 0, 0."""
    try:
        tiff = raw[6:]
        order = {b"II": "<", b"MM": ">"}[tiff[:2]]

        def directory(at):
            count, = struct.unpack_from(order + "H", tiff, at)
            tags = {}
            for n in range(count):
                entry = at + 2 + 12 * n
                tag, kind = struct.unpack_from(order + "HH", tiff, entry)
                tags[tag] = entry + 8, struct.unpack_from(order + ("H" if kind == 3 else "I"), tiff, entry + 8)[0], kind
            return tags, struct.unpack_from(order + "I", tiff, at + 2 + 12 * count)[0]
        after = directory(struct.unpack_from(order + "I", tiff, 4)[0])[1]
        if not after:
            return raw
        tags = directory(after)[0]
        start, (length_at, length, kind) = tags[0x0201][1], tags[0x0202]
        old = Image.open(io.BytesIO(tiff[start:start + length]), formats=["JPEG"])
        # A preview with black bars has a different shape. Leave it as it is.
        if abs(old.width * picture.height - old.height * picture.width) > 0.02 * old.width * picture.height:
            return raw
        small = picture.convert("RGB").resize(old.size, Image.Resampling.LANCZOS, reducing_gap=3)
        for quality in (90, 80, 70, 55, 40, 25):
            buf = io.BytesIO()
            small.save(buf, "JPEG", quality=quality)
            data = buf.getvalue()
            if len(data) <= length:
                new = bytearray(tiff)
                new[start:start + length] = data.ljust(length, b"\0")
                struct.pack_into(order + ("H" if kind == 3 else "I"), new, length_at, len(data))
                return raw[:6] + bytes(new)
    except (KeyError, IndexError, struct.error, OSError, ValueError, SyntaxError):
        pass  # no readable preview
    return raw


# ---------- JPEG ----------

JPEGLIB = threading.Lock()  # jpeglib damages the memory of the process if two threads use it
DAMAGED = "This JPEG file is damaged. No copy was written."


def jpeg_parts(data):
    """Return (segments before the first scan, start of the scan, end of the picture).

    A segment is (marker, payload, start). Phones put more pictures, such as the HDR data, after the end.
    """
    if data[:2] != b"\xff\xd8":
        raise ValueError("This file is not a JPEG. No copy was written.")
    segments, scan, i = [], None, 2
    while i + 4 <= len(data) or data[i:i + 2] == b"\xff\xd9":
        marker = data[i + 1]
        if data[i] != 0xFF:
            break
        if marker == 0xFF:
            i += 1
        elif marker == 0xD9:
            if scan is None:
                break
            return segments, scan, i + 2
        else:
            length, = struct.unpack_from(">H", data, i + 2)
            if marker == 0xDA:
                scan = i if scan is None else scan
            elif scan is None or is_meta(marker):
                segments.append((marker, data[i + 4:i + 2 + length], i))
            i += 2 + length
            if marker == 0xDA:  # skip the compressed data: 0xFF is a marker unless 0 or a restart number follows
                while True:
                    i = data.find(b"\xff", i)
                    if i < 0 or i + 1 >= len(data):
                        raise ValueError(DAMAGED)
                    if data[i + 1] != 0 and not 0xD0 <= data[i + 1] <= 0xD7:
                        break
                    i += 2
    raise ValueError(DAMAGED)


def is_meta(marker):
    return 0xE0 <= marker <= 0xEF or marker == 0xFE


def segment(marker, payload):
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload


def move_pictures(payload, size, shift):
    """Correct the MPF index: the size of the main picture and the start of each picture after it."""
    tiff = bytearray(payload[4:])
    order = {b"II": "<", b"MM": ">"}[bytes(tiff[:2])]
    at, = struct.unpack_from(order + "I", tiff, 4)
    for n in range(struct.unpack_from(order + "H", tiff, at)[0]):
        tag, _, length, start = struct.unpack_from(order + "HHII", tiff, at + 2 + 12 * n)
        if tag == 0xB002:
            for entry in range(start, start + length, 16):
                offset, = struct.unpack_from(order + "I", tiff, entry + 8)
                if offset:
                    struct.pack_into(order + "I", tiff, entry + 8, offset + shift)
                else:
                    struct.pack_into(order + "I", tiff, entry + 4, size)
    return payload[:4] + bytes(tiff)


def join_jpeg(source, made, picture):
    """Return source with the picture data of made. Keep each other segment and the data after the picture."""
    segments, _, end = jpeg_parts(source)
    new_segments, new_scan, new_end = jpeg_parts(made)
    body = made[next((start for marker, _, start in new_segments if not is_meta(marker)), new_scan):new_end - 2]
    kept, index_at = [b"\xff\xd8"], None
    for marker, payload, start in segments:
        if is_meta(marker):
            if marker == 0xE1 and payload.startswith(b"Exif\0\0"):
                payload = new_exif(payload, picture)
            elif marker == 0xE2 and payload.startswith(b"MPF\0"):
                index_at = len(kept), payload, sum(map(len, kept)) - start
            kept.append(segment(marker, payload))
    size = sum(map(len, kept)) + len(body) + 2
    if index_at:
        at, payload, moved = index_at  # positions count from this segment, which can also move
        try:
            kept[at] = segment(0xE2, move_pictures(payload, size, size - end - moved))
        except (KeyError, struct.error):
            pass  # damaged index: keep it as it is
    return b"".join(kept) + body + b"\xff\xd9" + source[end:]


def mark_jpeg(source, stamp):
    end = jpeg_parts(source)[2]
    with JPEGLIB, tempfile.TemporaryDirectory(prefix="watermark-") as folder:
        paths = [os.path.join(folder, name) for name in ("source.jpg", "new.jpg", "out.jpg")]
        Path(paths[0]).write_bytes(source[:end])
        dct = jpeglib.read_dct(paths[0])
        if dct.num_components not in (1, 3):
            raise ValueError("This JPEG type is not supported (CMYK). No copy was written.")
        pixels = jpeglib.read_spatial(paths[0]).spatial
        gray = pixels.shape[2] == 1
        with Image.open(io.BytesIO(source)) as im:
            turns, icc = exif_turns(im), im.info.get("icc_profile")
            if not gray and im.info.get("adobe_transform") == 0:
                raise ValueError("This JPEG type is not supported (RGB). No copy was written.")
        out, mask = stamp.stored(Image.fromarray(pixels[..., 0] if gray else pixels), turns, icc)
        new = numpy.asarray(out)
        made = jpeglib.from_spatial(new[..., None], jpeglib.JCS_GRAYSCALE) if gray else jpeglib.from_spatial(new)
        made.samp_factor = dct.samp_factor
        made.write_spatial(paths[1], qt=dct.qt)
        made = jpeglib.read_dct(paths[1])
        if made.samp_factor.tolist() != dct.samp_factor.tolist() or not all(
                numpy.array_equal(made.get_component_qt(c), dct.get_component_qt(c)) for c in range(dct.num_components)):
            raise ValueError("This JPEG type is not supported (quantization tables). No copy was written.")
        changed = numpy.asarray(mask) > 0
        down, across = (int(dct.samp_factor[:, n].max()) for n in (0, 1))
        for c, name in enumerate(("Y", "Cb", "Cr")[:dct.num_components]):
            block_h, block_w = 8 * down // int(dct.samp_factor[c][0]), 8 * across // int(dct.samp_factor[c][1])
            target, blocks = getattr(dct, name), getattr(made, name)
            rows, cols = target.shape[:2]
            full = numpy.zeros((rows * block_h, cols * block_w), bool)
            part = changed[:full.shape[0], :full.shape[1]]
            full[:part.shape[0], :part.shape[1]] = part
            touched = full.reshape(rows, block_h, cols, block_w).any(axis=(1, 3))
            target[touched] = blocks[touched]
        dct.write_dct(paths[2])
        return join_jpeg(source, Path(paths[2]).read_bytes(), out)


# ---------- PNG ----------

def png_chunks(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("This file is not a PNG. No copy was written.")
    found, i = [], 8
    while i + 8 <= len(data):
        length, = struct.unpack_from(">I", data, i)
        found.append((data[i + 4:i + 8], data[i + 8:i + 8 + length]))
        i += 12 + length
    return found


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def mark_png(source, stamp):
    chunks = png_chunks(source)
    if chunks[0][0] != b"IHDR" or chunks[0][1][8] > 8:
        raise ValueError("PNG files with 16 bits per color are not supported. No copy was written.")
    if any(kind == b"acTL" for kind, _ in chunks):
        raise ValueError("Animated PNG files are not supported. No copy was written.")
    with Image.open(io.BytesIO(source)) as im:
        im.load()
        turns, icc = exif_turns(im), im.info.get("icc_profile")
        # A palette has no room for the colors of the logo. One transparent color can hide parts of the logo.
        mode = {"P": "RGB", "1": "L"}.get(im.mode, im.mode)
        if "transparency" in im.info:
            mode = {"RGB": "RGBA", "L": "LA"}.get(mode, mode)
        plain = im.convert(mode) if mode != im.mode else im.copy()
    plain.info = {}
    out, _ = stamp.stored(plain, turns, icc)
    buf = io.BytesIO()
    out.save(buf, "PNG", compress_level=6)
    made = png_chunks(buf.getvalue())
    drop = set()
    if made[0][1][8:10] != chunks[0][1][8:10]:  # these depend on the old color type
        drop = {b"PLTE", b"tRNS", b"bKGD", b"sBIT", b"hIST"}
    parts, written = [source[:8]], False
    for kind, data in chunks:
        if kind == b"IHDR":
            data = made[0][1]
        elif kind == b"IDAT":
            if not written:
                parts += [chunk(kind, new) for name, new in made if name == b"IDAT"]
            written = True
            continue
        elif kind == b"eXIf":
            data = new_exif(b"Exif\0\0" + data, out)[6:]
        if kind not in drop:
            parts.append(chunk(kind, data))
    return b"".join(parts)


# ---------- HEIC ----------

def heif_turns(props):
    """Return the turns that a reader of the file does, in their order."""
    turns = []
    for kind, body in props:
        heif_edit.require(kind != b"clap")
        if kind == b"irot" and body[0] & 3:
            turns.append((T.ROTATE_90, T.ROTATE_180, T.ROTATE_270)[(body[0] & 3) - 1])
        elif kind == b"imir":
            turns.append(T.FLIP_LEFT_RIGHT if body[0] & 1 else T.FLIP_TOP_BOTTOM)
    return turns


def mark_heif(source, stamp):
    if pillow_heif.open_heif(source).info.get("bit_depth", 8) > 8:
        raise ValueError("HEIC files with more than 8 bits are not supported. No copy was written.")
    file = heif_edit.Heif(source)
    cols, rows, tiles = file.tiles()
    turns = heif_turns(file.properties(file.primary))
    with Image.open(io.BytesIO(source)) as im:  # upright
        if im.mode not in ("RGB", "L"):  # the transparency is a separate picture and would hide the logo
            raise ValueError("HEIC files with transparent parts are not supported. No copy was written.")
        info, photo = dict(im.info), im.convert("RGB")
    out, mask = stamp.upright(photo, info.get("icc_profile"))
    for turn in reversed(turns):
        out, mask = (im.transpose(UNDO.get(turn, turn)) for im in (out, mask))
    heif_edit.require(out.size == file.size(file.primary))
    width, height = file.size(tiles[0])
    heif_edit.require((-(-out.width // width), -(-out.height // height)) == (cols, rows))
    options = {"chroma": info.get("chroma") or 420}
    options |= {k: v for k, v in (info.get("nclx_profile") or {}).items()
                if k in ("color_primaries", "transfer_characteristics", "matrix_coefficients", "full_range_flag")}
    if info.get("icc_profile"):
        options["icc_profile"] = info["icc_profile"]
    for n, item in enumerate(tiles):
        heif_edit.require(file.size(item) == (width, height))
        left, top = n % cols * width, n // cols * height
        area = left, top, left + width, top + height
        if mask.crop(area).getbbox():
            tile = out.crop((left, top, min(area[2], out.width), min(area[3], out.height)))
            if tile.size != (width, height):  # repeat the edge: black there would blur into the picture
                tile = Image.fromarray(numpy.pad(numpy.asarray(tile), (
                    (0, height - tile.height), (0, width - tile.width), (0, 0)), "edge"))
            file.replace(item, *encode_near(tile, len(file.items[item][1]), options))
    for item in file.thumbnails():
        small = out.resize(file.size(item), Image.Resampling.LANCZOS, reducing_gap=3)
        file.replace(item, *heif_edit.encode(small, 65, options))
    return file.write()


def encode_near(image, target, options):
    """Use a quality that gives at least the size of the old data, so the picture does not get worse."""
    best = None
    for quality in (70, 80, 88, 94):
        best = heif_edit.encode(image, quality, options)
        if len(best[0]) >= target:
            break
    return best


# ---------- Any photo ----------

def mark(path, stamp):
    """Return the bytes of the photo with the logo, in the same format. The content counts, not the extension."""
    source = Path(path).read_bytes()
    if source.startswith(b"\x89PNG"):
        return mark_png(source, stamp)
    return (mark_heif if source[4:8] == b"ftyp" else mark_jpeg)(source, stamp)


def preview(path, longest):
    """Return (content type, bytes, width, height) of a small upright picture. The size is that of the full photo."""
    with Image.open(path) as im:
        icc, (width, height) = im.info.get("icc_profile"), im.size
        if im.format != "HEIF":  # HEIC is upright when it opens
            if im.getexif().get(0x0112) in (5, 6, 7, 8):
                width, height = height, width
            im.draft("RGB", (longest, longest))  # JPEG only: decode at a smaller size
            im = ImageOps.exif_transpose(im)
        im.thumbnail((longest, longest), Image.Resampling.LANCZOS)
        clear = im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info
        im = im.convert("RGBA" if clear else "RGB")
    buf = io.BytesIO()
    if clear:
        im.save(buf, "PNG", compress_level=1, icc_profile=icc)
    else:
        im.save(buf, "JPEG", quality=88, icc_profile=icc)
    return "image/png" if clear else "image/jpeg", buf.getvalue(), width, height
