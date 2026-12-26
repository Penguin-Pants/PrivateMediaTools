"""Verified copying shared with Sorter via scripts/sync-design.py."""
import errno
import hashlib
import os
import re
import secrets

import dates
from jobfile import JobError

FOLDERS = ("originals", "edited", "covered", "share")
KINDS = {".jpg": "photo", ".jpeg": "photo", ".png": "photo", ".heic": "photo", ".heif": "photo",
         ".mp4": "video", ".mov": "video"}
CHUNK = 4 * 1024 * 1024


def reason_for(err):
    if isinstance(err, JobError):
        return str(err)
    if isinstance(err, PermissionError):
        return "Access was denied. Another program can have the file open."
    if isinstance(err, FileNotFoundError):
        return "The file was not found. It can be moved, or its drive can be disconnected."
    if is_full(err):
        return "The drive is full."
    return "The file could not be read or copied."


def is_full(err):
    return isinstance(err, OSError) and (err.errno == errno.ENOSPC or getattr(err, "winerror", None) in (39, 112))


def natural(path):
    return [int(p) if p.isdigit() else p.casefold() for p in re.split(r"(\d+)", str(path))]


def set_times(path, st):
    """Copy the file dates. Windows also gets the creation date."""
    dates.set_dates(path, dates.created_ns(st), st.st_atime_ns, st.st_mtime_ns)


def copy_verified(source, target, step=lambda count: None):
    """Copy source, read the copy again and compare. Returns (size, sha256). Never replaces target."""
    temp = target.with_name(f".partial-{secrets.token_hex(8)}")
    try:
        with open(source, "rb") as src, open(temp, "xb") as dst:
            before = os.fstat(src.fileno())
            digest = hashlib.sha256()
            while chunk := src.read(CHUNK):
                dst.write(chunk)
                digest.update(chunk)
                step(len(chunk))
            dst.flush()
            os.fsync(dst.fileno())
        after = os.stat(source)
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise JobError("The file changed during the copy. Try again.")
        copied = hashlib.sha256()
        with open(temp, "rb") as file:
            while chunk := file.read(CHUNK):
                copied.update(chunk)
                step(len(chunk))
        if copied.digest() != digest.digest():
            raise JobError("The copy is not equal to the source. Check the drive.")
        set_times(temp, before)
        if os.path.lexists(target):
            raise FileExistsError(errno.EEXIST, "exists", str(target))
        os.rename(temp, target)
        return before.st_size, digest.hexdigest()
    finally:
        temp.unlink(missing_ok=True)
