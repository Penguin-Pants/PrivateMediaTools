"""Save and restore the file dates of photos that Bulk Speed Pixelator overwrites.

The browser saves through a temporary file that replaces the original, so
Windows shows a new "Date created" and "Date modified". Run this script
around the pixelation session:

    python keep_dates.py "C:\\Photos\\Party"

It saves the dates, waits while you pixelate in the browser, then restores
them when you press Enter. Separate steps are also available:

    python keep_dates.py save "C:\\Photos\\Party"
    python keep_dates.py restore "C:\\Photos\\Party"

Standard library only. "Date created" is restored on Windows only.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

STORE = ".pixelator-dates.json"
IMAGE = re.compile(r"\.(jpe?g|png)$", re.IGNORECASE)
EPOCH_AS_FILETIME = 116_444_736_000_000_000  # 1970-01-01 in 100 ns units since 1601-01-01


def created_ns(st):
    ns = getattr(st, "st_birthtime_ns", None)  # Python 3.12+ on Windows, macOS
    if ns is None and os.name == "nt":
        ns = st.st_ctime_ns  # creation time on Windows before Python 3.12
    return ns


def save(folder, force=False):
    folder = Path(folder)
    store = folder / STORE
    if store.exists() and not force:
        raise SystemExit(f"Saved dates already exist in {store}.\n"
                         "Run restore first, or add --force to replace them with the current dates.")
    dates = {}
    for path in sorted(folder.iterdir()):
        if path.is_file() and IMAGE.search(path.name):
            st = path.stat()
            dates[path.name] = {"created_ns": created_ns(st), "accessed_ns": st.st_atime_ns,
                                "modified_ns": st.st_mtime_ns}
    store.write_text(json.dumps(dates, indent=1), encoding="utf-8")
    print(f"Saved the dates of {len(dates)} photos to {store}")
    return dates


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


def restore(folder, setter=None):
    folder = Path(folder)
    store = folder / STORE
    if not store.exists():
        raise SystemExit(f"No saved dates in {folder}. Run save before you pixelate.")
    dates = json.loads(store.read_text(encoding="utf-8"))
    if setter is None:
        setter = set_windows_times if os.name == "nt" else set_other_times
        if os.name != "nt":
            print("Note: this system cannot set the created date. Only the modified date is restored.")
    restored, missing, failed = 0, [], []
    for name, d in dates.items():
        path = folder / name
        if not path.is_file():
            missing.append(name)
            continue
        try:
            setter(path, d["created_ns"], d["accessed_ns"], d["modified_ns"])
            restored += 1
        except OSError as err:
            failed.append(f"{name}: {err}")
    print(f"Restored the dates of {restored} photos.")
    if missing:
        print("Not found (renamed or deleted): " + ", ".join(missing))
    if failed:
        print("Failed:\n  " + "\n  ".join(failed))
        raise SystemExit(f"Some dates were not restored. {store} is kept. Close other programs and run restore again.")
    store.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Keep photo file dates while Bulk Speed Pixelator overwrites files.")
    parser.add_argument("command", nargs="?", choices=["save", "restore"],
                        help="omit to save now, wait for Enter, then restore")
    parser.add_argument("folder", help="the photo folder you open in the pixelator")
    parser.add_argument("--force", action="store_true", help="replace dates saved earlier")
    args = parser.parse_args(argv)
    folder = Path(args.folder)
    if not folder.is_dir():
        raise SystemExit(f"Not a folder: {folder}")
    if args.command == "save":
        save(folder, args.force)
    elif args.command == "restore":
        restore(folder)
    else:
        if (folder / STORE).exists() and not args.force:
            print(f"Using the dates saved earlier in {folder / STORE}")
        else:
            save(folder, args.force)
        input("Pixelate the photos in the browser. Then press Enter here to restore the dates... ")
        restore(folder)


if __name__ == "__main__":
    sys.exit(main())
