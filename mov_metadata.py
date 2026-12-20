"""Preserve Apple's timed metadata descriptions when the MOV muxer omits them."""

import struct
from dataclasses import dataclass


@dataclass(frozen=True)
class Atom:
    kind: bytes
    start: int
    end: int
    header: int

    def read(self, file):
        file.seek(self.start)
        data = file.read(self.end - self.start)
        if len(data) != self.end - self.start:
            raise ValueError("Incomplete QuickTime atom")
        return data


def children(file, parent):
    offset = parent.start + parent.header
    while offset < parent.end:
        file.seek(offset)
        if parent.end - offset < 8:
            raise ValueError("Truncated QuickTime atom header")
        size, kind = struct.unpack(">I4s", file.read(8))
        header = 8
        if size == 1:
            header = 16
            size = int.from_bytes(file.read(8), "big")
        elif size == 0:
            size = parent.end - offset
        if size < header or size > parent.end - offset:
            raise ValueError("Invalid QuickTime atom length")
        yield Atom(kind, offset, offset + size, header)
        offset += size


def child(file, parent, kind):
    found = [a for a in children(file, parent) if a.kind == kind]
    if len(found) != 1:
        raise ValueError(f"Expected one QuickTime {kind!r} atom")
    return found[0]


def movie(file):
    return child(file, Atom(b"root", 0, file.seek(0, 2), 0), b"moov")


def metadata_tracks(file, moov, streams):
    tracks = [a for a in children(file, moov) if a.kind == b"trak"]
    for stream in streams:
        if stream.get("codec_tag_string") != "mebx":
            continue
        index = stream["index"]
        if index >= len(tracks):
            raise ValueError("Timed metadata track missing")
        track = tracks[index]
        media = child(file, track, b"mdia")
        info = child(file, media, b"minf")
        table = child(file, info, b"stbl")
        description = child(file, table, b"stsd")
        handler = child(file, media, b"hdlr")
        yield (track, media, info, table), description, handler


def descriptions(path, streams):
    with path.open("rb") as file:
        result = []
        for _, desc, handler in metadata_tracks(file, movie(file), streams):
            if (
                desc.end - desc.start > 16 * 1024 * 1024
                or handler.end - handler.start > 1024 * 1024
            ):
                raise ValueError("Oversized timed metadata description")
            raw = desc.read(file)
            if raw[desc.header + 12 : desc.header + 16] != b"mebx":
                raise ValueError("Missing or misplaced mebx sample description")
            result.append((raw, handler.read(file)))
        return result


def restore_mebx(target, streams, originals):
    """Edit only the trailing moov of our temporary FFmpeg output.

    The affected muxer writes a one-entry stsd with no entry. The next
    sibling (stts) is the timing table and must remain in place unchanged.
    Keep all output chunk offsets by leaving the preceding mdat untouched.
    """
    with target.open("r+b") as file:
        moov = movie(file)
        if moov.end != file.seek(0, 2):
            raise ValueError("Expected a trailing movie header after remux")
        edits = []
        growth = {}
        for (parents, desc, handler), (original, original_handler) in zip(
            metadata_tracks(file, moov, streams), originals, strict=True
        ):
            raw = desc.read(file)
            if (
                raw != original
                and raw[desc.header :] != struct.pack(">II", 0, 1)
                and raw[desc.header + 12 : desc.header + 16] != b"mebx"
            ):
                raise ValueError("Unexpected timed metadata sample description")
            for atom, replacement, ancestors in (
                (desc, original, parents),
                (handler, original_handler, parents[:2]),
            ):
                edits.append((atom.start, atom.end, replacement))
                for parent in (moov, *ancestors):
                    growth[parent] = (
                        growth.get(parent, 0)
                        + len(replacement)
                        - (atom.end - atom.start)
                    )
        for atom, delta in growth.items():
            size = atom.end - atom.start + delta
            if atom.header == 16:
                edits.append((atom.start + 8, atom.start + 16, struct.pack(">Q", size)))
            else:
                edits.append((atom.start, atom.start + 4, struct.pack(">I", size)))
        data = bytearray(moov.read(file))
        for start, end, value in sorted(edits, reverse=True):
            data[start - moov.start : end - moov.start] = value
        file.seek(moov.start)
        file.write(data)
        file.truncate()
