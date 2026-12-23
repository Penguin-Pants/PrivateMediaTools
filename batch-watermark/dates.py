"""File dates of a copy: the date taken (EXIF, then XMP), or else the dates of the source file.

The copies in the tools are exact. After a change, run: python3 scripts/sync-design.py
Only the Python standard library at import, because the launcher has no Pillow.
"""
import datetime
import os
import re
import struct
import sys

EPOCH_AS_FILETIME = 116_444_736_000_000_000  # 1970-01-01 in 100 ns units since 1601-01-01


def parse(value, offset=None, fraction=None):
    """Return an EXIF or XMP date in ns since 1970 UTC, or None. Without an offset it is local time."""
    m = re.fullmatch(r"\s*(\d{4})[:-](\d\d)[:-](\d\d)[ T](\d\d):(\d\d)(?::(\d\d)(?:\.(\d+))?)?\s*(Z|[+-]\d\d:\d\d)?\s*", value or "")
    if not m:
        return None
    zone = re.fullmatch(r"\s*(?:Z|([+-])(\d\d):(\d\d))\s*", m[8] or offset or "")
    digits = re.match(r"\d+", (m[7] or fraction or "").strip())
    try:
        when = datetime.datetime(*(int(n or 0) for n in m.groups()[:6]))
        if digits:
            when = when.replace(microsecond=int(digits[0][:6].ljust(6, "0")))
        # EXIF offsets lie between -12:00 and +14:00. An offset out of range counts as missing.
        if zone and int(zone[2] or 0) <= 14 and int(zone[3] or 0) < 60:
            minutes = (int(zone[2] or 0) * 60 + int(zone[3] or 0)) * (-1 if zone[1] == "-" else 1)
            when = when.replace(tzinfo=datetime.timezone(datetime.timedelta(minutes=minutes)))
        return round(when.timestamp() * 1_000_000) * 1000
    except (OverflowError, OSError, ValueError):
        return None


def taken_ns(path):
    """Return the date taken in ns from EXIF, then from XMP, or None. HEIC needs pillow_heif.register_heif_opener()."""
    from PIL import Image

    try:
        with Image.open(path) as im:
            ifd, xmp = im.getexif().get_ifd(0x8769), im.info.get("xmp") or b""
    except Exception:  # noqa: BLE001 - no readable metadata: keep the file dates
        return None

    def text(tag):
        value = ifd.get(tag)
        value = value.decode("ascii", "replace") if isinstance(value, bytes) else value
        return value.strip("\0 ") if isinstance(value, str) else None
    found = parse(text(0x9003), text(0x9011), text(0x9291))
    if found is None:
        xmp = xmp if isinstance(xmp, bytes) else str(xmp).encode()
        for name in (rb"exif:DateTimeOriginal", rb"photoshop:DateCreated"):
            m = re.search(name + rb"""(?:\s*=\s*["']|>)\s*([^"'<]+)""", xmp)
            if m and (found := parse(m[1].decode("ascii", "replace"))) is not None:
                break
    return found


def created_ns(st):
    if hasattr(st, "st_birthtime_ns"):  # Windows from Python 3.12
        return st.st_birthtime_ns
    if hasattr(st, "st_birthtime"):  # macOS
        return round(st.st_birthtime * 1_000_000_000)
    return st.st_ctime_ns if os.name == "nt" else None


def for_copy(path):
    """Return (created, accessed, modified) in ns for the copy of path."""
    taken = taken_ns(path)
    if taken is not None:
        return taken, taken, taken
    st = os.stat(path)
    return created_ns(st), st.st_atime_ns, st.st_mtime_ns


def set_dates(path, created, accessed, modified):
    """Set the file dates in ns. Linux has no way to set the creation date."""
    os.utime(path, ns=(accessed, modified))
    if created is None:
        return
    if os.name == "nt":
        set_created_windows(path, created)
    elif sys.platform == "darwin":
        set_created_macos(path, created)


def set_created_windows(path, created):
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    stamp = ctypes.POINTER(wintypes.FILETIME)
    kernel32.SetFileTime.argtypes = [wintypes.HANDLE, stamp, stamp, stamp]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    # FILE_WRITE_ATTRIBUTES, share all, OPEN_EXISTING
    handle = kernel32.CreateFileW(str(path), 0x100, 0x7, None, 3, 0, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        ticks = created // 100 + EPOCH_AS_FILETIME
        value = wintypes.FILETIME(ticks & 0xFFFFFFFF, ticks >> 32)
        if not kernel32.SetFileTime(handle, ctypes.byref(value), None, None):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(handle)


def set_created_macos(path, created):
    import ctypes

    attrs = struct.pack("=HH5I", 5, 0, 0x200, 0, 0, 0, 0)  # setattrlist(2), ATTR_CMN_CRTIME
    stamp = struct.pack("=qq", *divmod(created, 1_000_000_000))
    setter = ctypes.CDLL(None, use_errno=True).setattrlist
    setter.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong]
    if setter(os.fsencode(path), attrs, stamp, len(stamp), 0):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(path))
