"""Capture dates, sharpness and burst groups. Reads files only."""
import datetime
import io
import os
import re
import struct
from concurrent.futures import ThreadPoolExecutor

import numpy
import pillow_heif
from PIL import Image, ImageOps

from jobs import natural

pillow_heif.register_heif_opener()

BURST_GAP = 1.0      # seconds: photos this close are one burst
SIMILAR_GAP = 10.0   # seconds: photos this close are one group if the pictures look the same
SIMILAR_SPAN = 30.0  # seconds: the longest group of that second type
SIMILAR = 0.8        # correlation of two small gray pictures, from -1 to 1
WORK_SIZE = 2000     # pixels: the sharpness of all photos is measured at this size
THUMB = 240
WORKERS = max(2, min(6, (os.cpu_count() or 2) - 1))
MP4_EPOCH = 2_082_844_800  # seconds from 1904 to 1970


# ---------- Capture dates, in seconds since 1970 UTC ----------

def parse_exif_date(value, offset, subsec):
    m = re.fullmatch(r"\s*(\d{4}):(\d\d):(\d\d)[ T](\d\d):(\d\d):(\d\d)\s*", value or "")
    if not m:
        return None
    try:
        when = datetime.datetime(*map(int, m.groups()))
        if off := re.fullmatch(r"\s*([+-])(\d\d):(\d\d)\s*", offset or ""):
            delta = datetime.timedelta(hours=int(off[2]), minutes=int(off[3]))
            when = when.replace(tzinfo=datetime.timezone(delta if off[1] == "+" else -delta))
        digits = re.match(r"\d+", (subsec or "").strip())
        return when.timestamp() + (float("0." + digits[0]) if digits else 0)  # no offset: local time
    except (ValueError, OverflowError, OSError):
        return None


def photo_date(path):
    try:
        with Image.open(path) as im:
            ifd = im.getexif().get_ifd(0x8769)
    except Exception:  # noqa: BLE001 - the file date is used
        return None

    def text(tag):
        value = ifd.get(tag)
        value = value.decode("ascii", "replace") if isinstance(value, bytes) else value
        return value.strip("\0 ") if isinstance(value, str) else None
    return parse_exif_date(text(0x9003), text(0x9011), text(0x9291))


def movie_header(path):
    """Return the moov box of an MP4 or MOV file, without the movie data."""
    with open(path, "rb") as file:
        end = os.fstat(file.fileno()).st_size
        start = 0
        while start + 8 <= end:
            file.seek(start)
            size, kind = struct.unpack(">I4s", file.read(8))
            head = 8
            if size == 1:
                size, head = struct.unpack(">Q", file.read(8))[0], 16
            elif size == 0:
                size = end - start
            if size < head:
                break
            if kind == b"moov":
                return file.read(min(size - head, 64 * 1024 * 1024))
            start += size
    return b""


def video_date(path):
    try:
        moov = movie_header(path)
        if b"com.apple.quicktime.creationdate" in moov:
            if m := re.search(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:?\d\d", moov):
                return datetime.datetime.strptime(m[0].decode(), "%Y-%m-%dT%H:%M:%S%z").timestamp()
        at = moov.find(b"mvhd")
        if at >= 0:
            seconds = struct.unpack_from(">Q" if moov[at + 4] == 1 else ">I", moov, at + 8)[0]
            if seconds > MP4_EPOCH:
                return float(seconds - MP4_EPOCH)
    except (OSError, ValueError, OverflowError, struct.error, IndexError):
        pass
    return None


# ---------- Pictures ----------

def upright(path, size=None):
    """Open a photo as upright RGB. size lets the JPEG decoder skip detail that is not necessary."""
    im = Image.open(path)
    heif = im.format == "HEIF"
    if size and im.format in ("JPEG", "MPO"):
        im.draft("RGB", (size, size))
    icc = im.info.get("icc_profile")
    if not heif:  # HEIC is upright on open
        im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        im = im.convert("RGBA")
        im = Image.alpha_composite(Image.new("RGBA", im.size, (0, 0, 0, 255)), im)
    return im.convert("RGB"), icc


def jpeg(im, icc, quality):
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality, icc_profile=icc)
    return buf.getvalue()


def sharpness(gray):
    """Return the edge strength of the sharpest areas, so that a soft background does not count against a photo."""
    g = numpy.asarray(gray, dtype=numpy.float32)
    if min(g.shape) < 24:
        return 0.0
    edges = 4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    tiles = [tile.var() for row in numpy.array_split(edges, 8) for tile in numpy.array_split(row, 8, axis=1)]
    return float(numpy.percentile(tiles, 90))


def look(path):
    """Return the small picture for the page, the sharpness and a tiny gray picture for the comparison."""
    im, icc = upright(path, WORK_SIZE)
    im.thumbnail((WORK_SIZE, WORK_SIZE), Image.Resampling.BOX)
    gray = im.convert("L")
    tiny = numpy.asarray(gray.resize((16, 16), Image.Resampling.BOX), dtype=numpy.float32)
    score = sharpness(gray)
    im.thumbnail((THUMB, THUMB))
    return {"thumb": jpeg(im, icc, 80), "score": score, "tiny": tiny}


def similar(a, b):
    x, y = a - a.mean(), b - b.mean()
    size = float(numpy.sqrt((x * x).sum() * (y * y).sum()))
    if size < 1:  # one picture has a single color
        return abs(float(a.mean() - b.mean())) < 8 and float(abs(x).max() + abs(y).max()) < 8
    return float((x * y).sum()) / size >= SIMILAR


# ---------- Groups ----------

def chains(files):
    """Split files into lists that can hold a burst, in date order. Only photos from the same source can be together."""
    found, last = [], {}
    for file in sorted(files, key=lambda f: (f["date"], natural(f["name"]))):
        key = (file["made_from"], file["dated"])
        chain = last.get(key)
        if file["kind"] == "photo" and not file["error"]:
            if chain and file["date"] - chain[-1]["date"] <= SIMILAR_GAP:
                chain.append(file)
                continue
            last[key] = chain = [file]
        else:
            chain = [file]
        found.append(chain)
    return found


def split(chain):
    """Yield the groups of one chain, each as soon as it is complete. The sharpest photo is first."""
    group = []
    for file in chain:
        if group:
            before = group[-1]
            gap = file["date"] - before["date"]
            same = "look" in file and "look" in before and similar(before["look"]["tiny"], file["look"]["tiny"])
            # A file date can be the date of a download, so it is not a sign of a burst.
            if (file["dated"] and gap <= BURST_GAP) or (same and file["date"] - group[0]["date"] <= SIMILAR_SPAN):
                group.append(file)
                continue
            yield sharpest_first(group)
        group = [file]
    yield sharpest_first(group)


def sharpest_first(group):
    return sorted(group, key=lambda f: -f["look"]["score"] if "look" in f else 1)


def dated(file):
    """Add the capture date, or the file date if there is no capture date."""
    file.update(date=0.0, dated=False)
    if not file["error"]:
        try:
            found = (photo_date if file["kind"] == "photo" else video_date)(file["path"])
            file.update(date=found or file["path"].stat().st_mtime, dated=found is not None)
        except OSError:
            file["error"] = "The file could not be read."


def analyze(files, add, stopped=lambda: False):
    """Call add(group) for each group in date order. A group never changes after that."""
    def study(file):
        if file["kind"] == "photo" and not file["error"] and not stopped():
            try:
                file["look"] = look(file["path"])
            except Exception:  # noqa: BLE001 - the page shows the file as not readable
                file["error"] = "The photo could not be read."

    def ready(chain, work):
        for file, job in zip(chain, work):
            job.result()
            yield file

    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(dated, files))
        order = chains(files)
        work = [[pool.submit(study, file) for file in chain] for chain in order]
        for chain, jobs_of_chain in zip(order, work):
            for group in split(ready(chain, jobs_of_chain)):
                if stopped():
                    return
                add(group)
