"""Copy file dates from original photos to their pixelated copies.

Bulk Speed Pixelator saves edited photos to a "pixelated" subfolder with the
same file names. A browser cannot set file dates, so each copy gets the
current date. Run this script after you finish:

    python keep_dates.py "C:\\Photos\\Party"

For each file in "C:\\Photos\\Party\\pixelated" it copies Date created,
Date modified and Date accessed from the original with the same name.
The originals are not changed. Standard library only.
Date created is set on Windows only.
"""
import argparse
import os
import sys
from pathlib import Path

OUT_DIR = "pixelated"
EPOCH_AS_FILETIME = 116_444_736_000_000_000  # 1970-01-01 in 100 ns units since 1601-01-01


def created_ns(st):
    ns = getattr(st, "st_birthtime_ns", None)  # Python 3.12+ on Windows, macOS
    if ns is None and os.name == "nt":
        ns = st.st_ctime_ns  # creation time on Windows before Python 3.12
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


def set_other_times(path, created, accessed, modified):
    os.utime(path, ns=(accessed, modified))


def copy_dates(folder, setter=None):
    folder = Path(folder)
    out = folder / OUT_DIR
    if not out.is_dir():
        raise SystemExit(f"No {OUT_DIR} folder in {folder}. Pixelate some photos first.")
    if setter is None:
        setter = set_windows_times if os.name == "nt" else set_other_times
        if os.name != "nt":
            print("Note: this system cannot set the created date. Only the modified date is copied.")
    done, no_original, failed = 0, [], []
    for copy in sorted(out.iterdir()):
        if not copy.is_file():
            continue
        original = folder / copy.name
        if not original.is_file():
            no_original.append(copy.name)
            continue
        st = original.stat()
        try:
            setter(copy, created_ns(st), st.st_atime_ns, st.st_mtime_ns)
            done += 1
        except OSError as err:
            failed.append(f"{copy.name}: {err}")
    print(f"Copied the dates of {done} photos into {out}")
    if no_original:
        print("No original with the same name (skipped): " + ", ".join(no_original))
    if failed:
        print("Failed:\n  " + "\n  ".join(failed))
        raise SystemExit("Some dates were not copied. Close programs that use these files and run the script again.")
    return done


def main(argv=None):
    parser = argparse.ArgumentParser(description="Copy file dates from original photos to their pixelated copies.")
    parser.add_argument("folder", help="the photo folder you opened in the pixelator")
    args = parser.parse_args(argv)
    folder = Path(args.folder)
    if not folder.is_dir():
        raise SystemExit(f"Not a folder: {folder}")
    copy_dates(folder)


if __name__ == "__main__":
    sys.exit(main())
