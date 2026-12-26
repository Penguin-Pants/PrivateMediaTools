"""Repair QuickTime track headers that FFmpeg cannot write when it stream-copies a track.

FFmpeg copies the samples of Apple timed-metadata tracks ("mebx": Live Photo still-image
time, camera data and similar), but it writes an empty sample description, a "url "
media handler and no media header. Readers then see the track as "stts" and cannot decode it.

After the remux, this module copies the original track's sample description (stsd),
media handler (mdia/hdlr) and media header (gmhd, nmhd, ...) back into the copy. Sample
tables, chunk offsets and sample data stay as FFmpeg wrote them. It also restores the tags
and dates. moov must follow mdat
(FFmpeg's default), so a larger moov moves no sample data.
"""

import hashlib
import io
import os
import struct
import tempfile

CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"dinf"}
MEDIA_HEADERS = {b"vmhd", b"smhd", b"gmhd", b"nmhd", b"sthd", b"hmhd"}
TAGS = {b"udta", b"meta", b"uuid"}
XMP = bytes.fromhex("be7acfcb97a942e89c71999491e3afac")
JPEG = b"\xff\xd8\xff"


class MovieError(ValueError):
    """A movie structure that cannot be safely copied."""


class Box:
    __slots__ = ("children", "header", "kind", "size", "start")

    def __init__(self, kind, start, size, header):
        self.kind, self.start, self.size, self.header, self.children = (
            kind,
            start,
            size,
            header,
            [],
        )

    @property
    def end(self):
        return self.start + self.size

    def child(self, kind):
        return next((c for c in self.children if c.kind == kind), None)


def read(file, offset, size):
    file.seek(offset)
    data = file.read(size)
    if len(data) != size:
        raise MovieError("Truncated QuickTime header")
    return data


def scan(file, start, end, stop, depth=0, budget=None):
    if depth > 8:
        raise MovieError("Excessive QuickTime nesting")
    if budget is None:
        budget = [100000]
    boxes = []
    while start < end:
        stop()
        budget[0] -= 1
        if budget[0] < 0 or end - start < 8:
            raise MovieError("Invalid QuickTime box table")
        size, kind = struct.unpack(">I4s", read(file, start, 8))
        header = 8
        if size == 1:
            size = struct.unpack(">Q", read(file, start + 8, 8))[0]
            header = 16
        elif size == 0:
            size = end - start
        if not header <= size <= end - start:
            raise MovieError(f"Damaged box {kind!r} at {start}")
        box = Box(kind, start, size, header)
        if kind in CONTAINERS or kind == b"stsd":
            skip = 8 if kind == b"stsd" else 0
            if size < header + skip:
                raise MovieError("Short sample description")
            box.children = scan(
                file, start + header + skip, box.end, stop, depth + 1, budget
            )
        boxes.append(box)
        start = box.end
    return boxes


def parse(data, start=0, end=None):
    return scan(
        io.BytesIO(data), start, len(data) if end is None else end, lambda: None
    )


def movie(file, stop, editable=False):
    end = file.seek(0, 2)
    top = scan(file, 0, end, stop)
    headers = [b for b in top if b.kind == b"moov"]
    if len(headers) != 1 or (editable and headers[0].end != end):
        raise MovieError("Expected one movie header, trailing for remux output")
    moov = headers[0]
    return moov, [b for b in moov.children if b.kind == b"trak"]


def tracks(data, editable=True):
    return movie(io.BytesIO(data), lambda: None, editable)


def parts(trak):
    """Return (mdia hdlr, minf media header, stsd) boxes of one track, any may be None."""
    mdia = trak.child(b"mdia")
    minf = mdia.child(b"minf") if mdia else None
    stbl = minf.child(b"stbl") if minf else None
    header = (
        next((c for c in minf.children if c.kind in MEDIA_HEADERS), None)
        if minf
        else None
    )
    return (
        mdia.child(b"hdlr") if mdia else None,
        header,
        stbl.child(b"stsd") if stbl else None,
        minf,
    )


def _replace(data, path, start, end, new):
    """Replace data[start:end] with new and grow every box in path (outermost first) to match."""
    delta = len(new) - (end - start)
    out = bytearray(data[:start] + new + data[end:])
    for box in path:
        if box.header != 8:
            raise MovieError("64-bit box inside moov")
        struct.pack_into(">I", out, box.start, box.size + delta)
    return bytes(out)


def kind(desc):
    return desc.children[0].kind if desc and desc.children else None


def chunks(file, start, end, stop):
    while start < end:
        stop()
        data = read(file, start, min(1024**2, end - start))
        yield data
        start += len(data)


def digest(file, box, stop):
    if not box:
        return None
    h = hashlib.sha256()
    for data in chunks(file, box.start, box.end, stop):
        h.update(data)
    return h.digest()


def descriptions(path, stop):
    with open(path, "rb") as file:
        result = {}
        for i, track in enumerate(movie(file, stop)[1]):
            handler, header, desc, _ = parts(track)
            if kind(desc) == b"mebx":
                result[i] = tuple(
                    digest(file, b, stop) for b in (handler, header, desc)
                )
        return result


def repair(src_path, dst_path, stop=lambda: None):
    """Only modify the job's temporary trailing moov. Never buffer mdat."""
    with open(src_path, "rb") as src, open(dst_path, "r+b") as dst:
        _, original = movie(src, stop)
        moov, output = movie(dst, stop, True)
        if len(original) != len(output):
            if any(kind(parts(t)[2]) == b"mebx" for t in original):
                raise MovieError("Ambiguous timed metadata track mapping")
            return []
        edits = []
        growth = {}
        repaired = []
        for i, (before, after) in enumerate(zip(original, output), 1):
            sh, shead, sd, _ = parts(before)
            if kind(sd) != b"mebx":
                continue
            dh, dhead, dd, info = parts(after)
            if not sh or not dh or not dd or kind(dd) not in (None, b"mebx"):
                raise MovieError(f"Unexpected metadata track {i}")
            if not dd.children and read(dst, dd.start + dd.header, 8) != struct.pack(
                ">II", 0, 1
            ):
                raise MovieError("Unexpected empty sample table")
            path = [moov, after, after.child(b"mdia")]
            for old, new, parents in [
                (dh, sh, path),
                (dhead, shead, path + [info]),
                (dd, sd, path + [info, info.child(b"stbl")]),
            ]:
                if not new or digest(src, new, stop) == digest(dst, old, stop):
                    continue
                start = old.start if old else info.start + info.header
                edits.append((start, old.end if old else start, new))
                for parent in parents:
                    growth[parent] = (
                        growth.get(parent, 0) + new.size - (old.size if old else 0)
                    )
                if i not in repaired:
                    repaired.append(i)
        if not edits:
            return []
        rewrite(src, dst, dst_path, moov, edits, growth, stop)
        return repaired


def rewrite(src, dst, dst_path, moov, edits, growth, stop):
    for parent, delta in growth.items():
        size = parent.size + delta
        if parent.header == 16:
            edits.append((parent.start + 8, parent.start + 16, struct.pack(">Q", size)))
        elif size <= 0xFFFFFFFF:
            edits.append((parent.start, parent.start + 4, struct.pack(">I", size)))
        else:
            raise MovieError("Movie header exceeds 32-bit box capacity")
    with tempfile.TemporaryFile(dir=os.path.dirname(dst_path)) as tmp:
        pos = moov.start
        for start, end, value in sorted(edits, key=lambda edit: edit[:2]):
            if start < pos:
                raise MovieError("Overlapping metadata edits")
            tmp.writelines(chunks(dst, pos, start, stop))
            if isinstance(value, bytes):
                tmp.write(value)
            else:
                tmp.writelines(chunks(src, value.start, value.end, stop))
            pos = end
        tmp.writelines(chunks(dst, pos, moov.end, stop))
        if tmp.tell() != moov.size + growth.get(moov, 0):
            raise MovieError("Invalid repaired header length")
        dst.seek(moov.start)
        dst.writelines(chunks(tmp, 0, tmp.tell(), stop))
        dst.truncate()


def body(file, box, offset, fmt):
    size = struct.calcsize(fmt)
    start = box.start + box.header + offset
    if start + size > box.end:
        raise MovieError("Short timing field")
    return struct.unpack(fmt, read(file, start, size))


def clock_fields(file, box):
    (version,) = body(file, box, 0, ">B")
    if version not in (0, 1):
        raise MovieError("Unknown timing header version")
    offset = 20 if version else 12
    (value,) = body(file, box, offset, ">I")
    position = offset + (8 if box.kind == b"tkhd" else 4)
    fmt = ">Q" if version else ">I"
    (duration,) = body(file, box, position, fmt)
    if not value:
        raise MovieError("Invalid clock or track ID")
    return value, duration, position, fmt


def entries(file, box, stop):
    version, count = body(file, box, 0, ">B3xI")
    width = (20 if version else 12) if box.kind == b"elst" else 8
    if version > 1 or box.size != box.header + 8 + count * width:
        raise MovieError("Invalid timing table size")
    if box.kind == b"elst":
        return count
    total = 0
    for data in chunks(file, box.start + box.header + 8, box.end, stop):
        total += sum(n for n, _ in struct.iter_unpack(">II", data))
    return total


def timeline(path, stop):
    """Fingerprint timing tables without retaining a movie-sized packet list."""
    with open(path, "rb") as file:
        header, tracks = movie(file, stop)
        scale = clock_fields(file, header.child(b"mvhd"))[0]
        inventory = []
        for track in tracks:
            ident, duration, *_ = clock_fields(file, track.child(b"tkhd"))
            mdia = track.child(b"mdia")
            rate, length, *_ = clock_fields(file, mdia.child(b"mdhd"))
            table = mdia.child(b"minf").child(b"stbl")
            edits = track.child(b"edts")
            item = {
                "id": ident,
                "scale": rate,
                "duration": duration,
                "length": length,
                "samples": 0,
                "edits": 0,
            }
            for box in (
                table.child(b"stts"),
                table.child(b"ctts"),
                edits and edits.child(b"elst"),
            ):
                if box is None:
                    continue
                count = entries(file, box, stop)
                if box.kind == b"stts":
                    item["samples"] = count
                elif box.kind == b"ctts" and count != item["samples"]:
                    raise MovieError("Inconsistent composition table")
                elif box.kind == b"elst":
                    item["edits"] = count
                item[box.kind.decode()] = digest(file, box, stop)
            inventory.append(item)
        return scale, inventory


def matching_sizes(src, sb, dst, db, stop):
    """Compare sample boundaries, allowing fixed and explicit stsz entries."""
    tables = []
    for file, table in ((src, sb), (dst, db)):
        box = table.child(b"stsz")
        times = table.child(b"stts")
        if not box or not times:
            return False
        flags, fixed, count = body(file, box, 0, ">III")
        if (
            flags
            or box.size != box.header + 12 + (0 if fixed else 4 * count)
            or count != entries(file, times, stop)
        ):
            raise MovieError("Invalid sample sizes")
        tables.append((file, box, fixed, count))
    (_, left, a, n), (_, right, b, m) = tables
    if n != m:
        return False
    if a and b:
        return a == b
    if not a and not b:
        return digest(src, left, stop) == digest(dst, right, stop)
    file, box = (dst, right) if a else (src, left)
    expected = struct.pack(">I", a or b)
    return all(
        data == expected * (len(data) // 4)
        for data in chunks(file, box.start + box.header + 12, box.end, stop)
    )


def restore_timing(source, target, indices, stop):
    """Call only for verified matching samples. Never replace offsets or media."""
    with open(source, "rb") as src, open(target, "r+b") as dst:
        _, original = movie(src, stop)
        moov, output = movie(dst, stop, True)
        edits = []
        growth = {}
        restored = set()
        for i in indices:
            before, after = original[i], output[i]
            sm, dm = before.child(b"mdia"), after.child(b"mdia")
            si, di = sm.child(b"minf"), dm.child(b"minf")
            sb, db = si.child(b"stbl"), di.child(b"stbl")
            sd, dd = sb.child(b"stsd"), db.child(b"stsd")
            if (
                not matching_sizes(src, sb, dst, db, stop)
                or not sd
                or not dd
                or len(sd.children) != 1
                or len(dd.children) != 1
                or kind(sd) != kind(dd)
                or not db.child(b"stts")
                or not sb.child(b"stts")
            ):
                continue
            restored.add(i)
            path = [moov, after]
            for a, b in [
                (before.child(b"tkhd"), after.child(b"tkhd")),
                (sm.child(b"mdhd"), dm.child(b"mdhd")),
            ]:
                duration = clock_fields(src, a)[1]
                _, _, offset, fmt = clock_fields(dst, b)
                start = b.start + b.header + offset
                edits.append(
                    (start, start + struct.calcsize(fmt), struct.pack(fmt, duration))
                )
            table = path + [dm, di, db]
            for tag, parents, left, right, anchor in [
                (b"edts", path, before, after, dm.start),
                (b"stts", table, sb, db, 0),
                (b"ctts", table, sb, db, db.child(b"stts").end),
            ]:
                new, old = left.child(tag), right.child(tag)
                if digest(src, new, stop) == digest(dst, old, stop):
                    continue
                if (
                    tag == b"edts"
                    and new
                    and (len(new.children) != 1 or not new.child(b"elst"))
                ):
                    raise MovieError("Unsupported edit list")
                start = old.start if old else anchor
                end = old.end if old else start
                edits.append((start, end, new or b""))
                for parent in parents:
                    growth[parent] = (
                        growth.get(parent, 0) + (new.size if new else 0) - (end - start)
                    )
        if edits:
            rewrite(src, dst, target, moov, edits, growth, stop)
        return restored


def remove_art(data, kind, header):
    """Remove iTunes artwork without changing neighbouring tags or their offsets."""
    if b"covr" not in data or kind not in (b"udta", b"meta", b"ilst"):
        return data
    # ISO meta has four flag bytes. QuickTime also permits an unversioned meta.
    start = header
    if kind == b"meta" and data[start:start + 4] == bytes(4):
        start += 4
    result = bytearray(data)
    for child in parse(data, start):
        if child.kind == b"covr":
            result[child.start:child.end] = struct.pack(">I4s", child.size, b"free") + bytes(child.size - 8)
        elif (kind, child.kind) in ((b"udta", b"meta"), (b"meta", b"ilst")):
            result[child.start:child.end] = remove_art(data[child.start:child.end], child.kind, child.header)
    return bytes(result)


def clear_copy_artwork(target, stop):
    """Clear cover tags in a temporary copy without shifting any media offsets."""
    with target.open("r+b") as output:
        header, tracks = movie(output, stop)
        for parent in (header, *tracks):
            for box in parent.children:
                if box.kind not in (b"udta", b"meta"):
                    continue
                stop()
                if box.size > 64 * 1024**2:
                    raise MovieError("Oversized tag box")
                data = read(output, box.start, box.size)
                clean = remove_art(data, box.kind, box.header)
                if clean != data:
                    output.seek(box.start)
                    output.write(clean)


def tags_of(file, parent, stop):
    """Return the tag boxes of a movie or track. Only previews of the unedited picture are left out."""
    result = b""
    for box in parent.children:
        if box.kind not in TAGS:
            continue
        if box.size > 64 * 1024**2:
            raise MovieError("Oversized tag box")
        stop()
        data = read(file, box.start, box.size)
        data = remove_art(data, box.kind, box.header)
        if box.kind != b"meta" and JPEG in data:
            data = without_previews(data, box)
        result += data
    return result


def without_previews(data, box):
    if box.kind != b"udta":
        return b""
    try:
        kept = b"".join(
            data[child.start : child.end]
            for child in parse(data, box.header)
            # Artwork was cleared before this preview pass.
            if child.kind == b"meta" or JPEG not in data[child.start : child.end]
        )
    except MovieError:
        return b""
    return struct.pack(">I4s", 8 + len(kept), b"udta") + kept


def restore_tags(src_path, dst_path, stop=lambda: None):
    """Replace the tags and dates that FFmpeg wrote with the exact bytes of the source.

    Tags with unknown names survive, and tags that only FFmpeg wrote go away.
    Call this last. It can add an XMP box after the trailing moov.
    """
    with open(src_path, "rb") as src, open(dst_path, "r+b") as dst:
        header, original = movie(src, stop)
        moov, output = movie(dst, stop, True)
        edits = []
        growth = {moov: 0}

        def replace(before, after, parents):
            new = tags_of(src, before, stop)
            old = [box for box in after.children if box.kind in TAGS]
            edits.extend((box.start, box.end, b"") for box in old)
            edits.append((after.end, after.end, new))
            for parent in parents:
                growth[parent] = (
                    growth.get(parent, 0) + len(new) - sum(box.size for box in old)
                )

        def copy_dates(a, b):
            if not a or not b:
                return
            formats = [
                ">QQ" if body(file, box, 0, ">B")[0] else ">II"
                for file, box in ((src, a), (dst, b))
            ]
            values = body(src, a, 4, formats[0])
            if max(values) >= 1 << (8 * struct.calcsize(formats[1]) // 2):
                raise MovieError("Date does not fit in the copy")
            start = b.start + b.header + 4
            edits.append(
                (
                    start,
                    start + struct.calcsize(formats[1]),
                    struct.pack(formats[1], *values),
                )
            )

        copy_dates(header.child(b"mvhd"), moov.child(b"mvhd"))
        if len(original) == len(output):
            for before, after in zip(original, output):
                copy_dates(before.child(b"tkhd"), after.child(b"tkhd"))
                copy_dates(
                    before.child(b"mdia").child(b"mdhd"),
                    after.child(b"mdia").child(b"mdhd"),
                )
                replace(before, after, [moov, after])
        # Tracks come first, because the last track can end where the movie ends.
        replace(header, moov, [moov])
        rewrite(src, dst, dst_path, moov, edits, growth, stop)
        for box in scan(src, 0, src.seek(0, 2), stop):
            if box.kind == b"uuid" and box.size >= box.header + 16:
                if read(src, box.start + box.header, 16) == XMP:
                    dst.seek(0, 2)
                    dst.writelines(chunks(src, box.start, box.end, stop))
