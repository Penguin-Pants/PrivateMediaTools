"""Private per-user snapshots. No file names, frames, sound or file metadata."""

import gzip
import hashlib
import json
import os
import tempfile
import zlib
from pathlib import Path

from pydantic import BaseModel, Field

import quicktime
from tracking import fingerprint

Box = tuple[float, float, float, float]


class Issue(BaseModel):
    track: int
    start: int
    end: int
    reason: str


def check_box(i, box, count):
    x, y, w, h = box
    if not (0 <= i < count and 0 <= x < x + w <= 1.00001 and 0 <= y < y + h <= 1.00001):
        raise ValueError("Invalid saved box")


class Tracks(BaseModel):
    tracks: list[dict[int, Box]]
    issues: list[Issue]
    possible: set[int] = set()  # Absent in edits from older versions.

    def validate_tracks(self, count):
        for t in self.tracks:
            if not t:
                raise ValueError("Empty saved track")
            for i, b in t.items():
                check_box(i, b, count)
        for r in self.issues:
            if not (0 <= r.track < len(self.tracks) and 0 <= r.start <= r.end < count):
                raise ValueError("Invalid saved issue")
        if not self.possible.issubset(range(len(self.tracks))):
            raise ValueError("Invalid saved possible face")


class Scan(Tracks):
    """The result of a scan before any edit."""

    detector: str
    pts: list[int] = Field(min_length=1)


class Snapshot(Tracks):
    manual: dict[int, list[Box]]
    disabled: set[int]
    corrections: list[tuple[int, Box | None]]
    frame: int = Field(ge=0)
    block: int = Field(ge=4, le=128)
    count: int

    def validate_bounds(self, count):
        if (
            self.count != count
            or self.frame >= count
            or len(self.corrections) > len(self.tracks)
            or not self.disabled.issubset(range(len(self.tracks)))
        ):
            raise ValueError("Invalid saved timeline")
        self.validate_tracks(count)
        for i, boxes in self.manual.items():
            for b in boxes:
                check_box(i, b, count)
        for i, b in self.corrections:
            if b:
                check_box(i, b, count)
            elif not 0 <= i < len(self.tracks):
                raise ValueError("Invalid saved split")


def identify(c, stop):
    """Find the saved files of this video by its content."""
    root = (
        Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
        / "Pixelator"
        / "Projects"
    )
    c.stamp = c.signature()
    h = hashlib.sha256()
    with c.path.open("rb") as f:
        while chunk := f.read(1024**2):
            stop()
            h.update(chunk)
    if c.signature() != c.stamp:
        raise ValueError("Original changed during scan")
    c.project = root / (h.hexdigest() + ".json")


def load_scan(c, stop):
    """Use the kept scan of this video. Returns False if a new scan is necessary."""
    try:
        data = gzip.decompress(c.project.with_suffix(".scan").read_bytes())
        saved = Scan.model_validate_json(data)
        saved.validate_tracks(len(saved.pts))
    except (OSError, EOFError, zlib.error, ValueError):
        return False  # No scan, or a damaged one. The next scan replaces it.
    if saved.detector != fingerprint():
        return False
    c.inspect(stop)
    c.timeline = quicktime.timeline(c.path, stop)
    c.pts, c.tracks = saved.pts, saved.tracks
    c.issues = [r.model_dump() for r in saved.issues]
    c.possible, c.disabled = saved.possible, set(saved.possible)
    c.changed()
    c.scanned = True
    c.status = "Ready"
    return True


def save_scan(c):
    data = Scan(
        detector=fingerprint(),
        pts=c.pts,
        tracks=c.tracks,
        issues=c.issues,
        possible=c.possible,
    )
    data.validate_tracks(len(c.pts))
    atomic(
        c.project.with_suffix(".scan"),
        gzip.compress(data.model_dump_json().encode(), 1),
    )
    c.scanned = True


def load(c):
    """Restore the saved edits."""
    try:
        if not c.project.exists():
            return
        saved = Snapshot.model_validate_json(c.project.read_bytes())
        saved.validate_bounds(len(c.pts))
        for key, value in saved.model_dump(exclude={"count"}).items():
            setattr(c, key, value)
        c.saved = True
        cursor = c.project.with_suffix(".position")
        if cursor.exists():
            frame, block = json.loads(cursor.read_bytes())
            if (
                type(frame) is int
                and type(block) is int
                and 0 <= frame < len(c.pts)
                and 4 <= block <= 128
            ):
                c.frame, c.block = frame, block
    except (OSError, ValueError, TypeError):
        c.save_error = (
            "Could not read all saved edits. Check the preview before exporting."
        )


def atomic(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.close()
            name.replace(path)
        finally:
            name.unlink(missing_ok=True)


def save(c, frame, block, position_only=False):
    if not c.project:
        return
    c.frame, c.block = frame, block
    try:
        if not position_only:
            data = Snapshot(
                count=len(c.pts),
                **{k: getattr(c, k) for k in Snapshot.model_fields if k != "count"},
            )
            data.validate_bounds(len(c.pts))
            atomic(c.project, data.model_dump_json().encode())
            c.saved = True
            c.save_error = ""
        if c.saved:
            atomic(
                c.project.with_suffix(".position"), json.dumps([frame, block]).encode()
            )
    except (ValueError, OSError, TypeError):
        c.save_error = "Could not save your latest changes. Keep this window open and check available space."


def delete(c):
    if c.project:
        c.project.with_suffix(".position").unlink(missing_ok=True)
        c.project.with_suffix(".scan").unlink(missing_ok=True)
        c.project.unlink(missing_ok=True)
        c.saved = c.scanned = False
        c.save_error = ""
