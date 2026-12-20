"""Repair QuickTime track headers that FFmpeg cannot write when it stream-copies a track.

FFmpeg copies the samples of Apple timed-metadata tracks ("mebx": Live Photo still-image
time, camera data and similar), but it writes an empty sample description, a "url "
media handler and no media header. Readers then see the track as "stts" and cannot decode it.

After the remux, this module copies the original track's sample description (stsd),
media handler (mdia/hdlr) and media header (gmhd, nmhd, ...) back into the copy. Sample
tables, chunk offsets and sample data stay as FFmpeg wrote them. moov must follow mdat
(FFmpeg's default), so a larger moov moves no sample data.
"""
import os
import struct

CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"dinf"}
MEDIA_HEADERS = {b"vmhd", b"smhd", b"gmhd", b"nmhd", b"sthd", b"hmhd"}


class Box:
    __slots__ = ("kind", "start", "size", "header", "children")

    def __init__(self, kind, start, size, header):
        self.kind, self.start, self.size, self.header, self.children = kind, start, size, header, []

    @property
    def end(self):
        return self.start + self.size

    def child(self, kind):
        return next((c for c in self.children if c.kind == kind), None)


def parse(data, start=0, end=None):
    end = len(data) if end is None else end
    boxes, i = [], start
    while i + 8 <= end:
        size, kind = struct.unpack_from(">I4s", data, i)
        header = 8
        if size == 1:
            size, header = struct.unpack_from(">Q", data, i + 8)[0], 16
        elif size == 0:
            size = end - i
        if size < header or i + size > end:
            raise ValueError(f"damaged box {kind!r} at {i}")
        box = Box(kind, i, size, header)
        if kind in CONTAINERS:
            box.children = parse(data, i + header, i + size)
        elif kind == b"stsd":
            box.children = parse(data, i + header + 8, i + size)  # skip version, flags, entry count
        boxes.append(box)
        i += size
    return boxes


def tracks(data, editable=True):
    """Return (moov, trak boxes). An editable file must have moov after its sample data."""
    top = parse(data)
    moov = next(b for b in top if b.kind == b"moov")
    if editable and any(b.kind == b"mdat" and b.start > moov.start for b in top):
        raise ValueError("moov comes before mdat")
    return moov, [b for b in moov.children if b.kind == b"trak"]


def parts(trak):
    """Return (mdia hdlr, minf media header, stsd) boxes of one track, any may be None."""
    mdia = trak.child(b"mdia")
    minf = mdia.child(b"minf") if mdia else None
    stbl = minf.child(b"stbl") if minf else None
    header = next((c for c in minf.children if c.kind in MEDIA_HEADERS), None) if minf else None
    return (mdia.child(b"hdlr") if mdia else None, header, stbl.child(b"stsd") if stbl else None, minf)


def _replace(data, path, start, end, new):
    """Replace data[start:end] with new and grow every box in path (outermost first) to match."""
    delta = len(new) - (end - start)
    out = bytearray(data[:start] + new + data[end:])
    for box in path:
        if box.header != 8:
            raise ValueError("64-bit box inside moov")
        struct.pack_into(">I", out, box.start, box.size + delta)
    return bytes(out)


def _entry_kind(data, stsd):
    if stsd is None or not stsd.children:
        return None
    return stsd.children[0].kind


def _handler(data, hdlr):
    return bytes(data[hdlr.start + hdlr.header + 8: hdlr.start + hdlr.header + 12]) if hdlr else None


def repair(src_path, dst_path):
    """Copy lost track headers from src into dst in place. Returns repaired track numbers (1-based)."""
    with open(src_path, "rb") as f:
        src = f.read()
    with open(dst_path, "rb") as f:
        dst = f.read()
    _, src_traks = tracks(src, editable=False)
    _, dst_traks = tracks(dst)
    if len(src_traks) != len(dst_traks):
        return []
    repaired = []
    for n in range(len(src_traks)):
        s_hdlr, s_head, s_stsd, _ = parts(src_traks[n])
        if _handler(src, s_hdlr) == b"vide":
            continue  # the re-encoded video track is FFmpeg's own
        changed = False
        # Each step re-parses the copy, because a replacement moves everything after it.
        moov, traks = tracks(dst)
        d_hdlr, d_head, d_stsd, d_minf = parts(traks[n])
        if s_stsd is not None and d_stsd is not None and _entry_kind(src, s_stsd) != _entry_kind(dst, d_stsd):
            path = [moov, traks[n], traks[n].child(b"mdia"), d_minf, d_minf.child(b"stbl")]
            dst = _replace(dst, path, d_stsd.start, d_stsd.end, src[s_stsd.start:s_stsd.end])
            changed = True
        moov, traks = tracks(dst)
        d_hdlr, d_head, d_stsd, d_minf = parts(traks[n])
        if s_hdlr is not None and d_hdlr is not None and _handler(src, s_hdlr) != _handler(dst, d_hdlr):
            dst = _replace(dst, [moov, traks[n], traks[n].child(b"mdia")], d_hdlr.start, d_hdlr.end,
                           src[s_hdlr.start:s_hdlr.end])
            changed = True
        moov, traks = tracks(dst)
        d_hdlr, d_head, d_stsd, d_minf = parts(traks[n])
        if s_head is not None and d_minf is not None and (d_head is None or d_head.kind != s_head.kind):
            path = [moov, traks[n], traks[n].child(b"mdia"), d_minf]
            new = src[s_head.start:s_head.end]
            if d_head is None:
                at = d_minf.start + d_minf.header
                dst = _replace(dst, path, at, at, new)
            else:
                dst = _replace(dst, path, d_head.start, d_head.end, new)
            changed = True
        if changed:
            repaired.append(n + 1)
    if repaired:
        tmp = f"{dst_path}.repair"
        with open(tmp, "wb") as f:
            f.write(dst)
        os.replace(tmp, dst_path)
    return repaired
