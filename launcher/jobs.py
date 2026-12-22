"""Job folders: format, safe changes and the verified import. See docs/job-format.md."""
import contextlib
import datetime
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path

FORMAT = "private-media-tools-job"
VERSION = 1
FOLDERS = ("originals", "edited", "covered", "share")
KINDS = {".jpg": "photo", ".jpeg": "photo", ".png": "photo", ".heic": "photo", ".heif": "photo",
         ".mp4": "video", ".mov": "video"}
SYSTEM_FILES = {"thumbs.db", "desktop.ini", ".ds_store"}
MOVIE_ATOMS = {b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip"}
CHUNK = 4 * 1024 * 1024
SPARE_SPACE = 200 * 1024 * 1024
LOCK_STALE, LOCK_WAIT = 30, 40
EPOCH_AS_FILETIME = 116_444_736_000_000_000  # 1970-01-01 in 100 ns units since 1601-01-01


class JobError(Exception):
    """A problem with a message for the user."""


class Cancelled(Exception):
    pass


# ---------- job.json ----------

def replace(source, target):
    """Rename over target. On Windows this fails while another program reads target."""
    deadline = time.monotonic() + 2
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def write_json(path, value, check=lambda: None):
    temp = path.with_name(f".{path.name}-{secrets.token_hex(6)}")
    try:
        with open(temp, "x", encoding="utf-8", newline="\n") as file:
            json.dump(value, file, indent=1)
            file.flush()
            os.fsync(file.fileno())
        check()
        replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def read_job(folder):
    try:
        job = json.loads((Path(folder) / "job.json").read_text(encoding="utf-8"))
        if job["format"] != FORMAT:
            raise ValueError
        version, items = job["version"], job["items"]
        if not isinstance(version, int) or not isinstance(items, list):
            raise ValueError
    except OSError as err:
        raise JobError("The job file could not be read.") from err
    except (ValueError, KeyError, TypeError) as err:
        raise JobError("The job file is damaged.") from err
    if version > VERSION:
        raise JobError("A newer version of Private Media Tools made this job. Update the tools.")
    return job


@contextlib.contextmanager
def locked(folder):
    """Hold job.lock. Yields a function that fails if another program took the lock."""
    path = Path(folder) / "job.lock"
    owner = secrets.token_hex(16)
    deadline = time.monotonic() + LOCK_WAIT
    while True:
        try:
            with open(path, "x", encoding="ascii") as file:
                file.write(owner)
            break
        except (FileExistsError, PermissionError) as err:  # Windows: PermissionError during a delete
            if time.monotonic() > deadline:
                raise JobError("Another tool is changing this job. Try again.") from err
            with contextlib.suppress(OSError):
                if time.time() - path.stat().st_mtime > LOCK_STALE:
                    path.unlink()
                    continue
            time.sleep(0.05)

    def owned():
        try:
            return path.read_text(encoding="ascii") == owner
        except OSError:
            return False

    def check():
        if not owned():
            raise JobError("Another tool changed this job. Try again.")

    try:
        yield check
    finally:
        if owned():
            with contextlib.suppress(OSError):
                path.unlink()


def update_job(folder, change):
    """Read job.json, call change(job) and write the result, safe against other tools."""
    with locked(folder) as check:
        job = read_job(folder)
        change(job)
        write_json(Path(folder) / "job.json", job, check)
        return job


def new_item(kind, current, original=None, made_from=None):
    return {"id": secrets.token_hex(6), "kind": kind, "original": original, "made_from": made_from,
            "current": current, "covered": None, "selected": True, "status": "new", "boxes": None}


# ---------- Names and sources ----------

def job_name(value):
    """Return a name that is safe as a Windows folder name."""
    name = str(value).strip()
    if not name:
        raise JobError("Enter a name for the job.")
    if len(name) > 80:
        raise JobError("Use a job name of 80 characters or fewer.")
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.startswith(".") or name.endswith("."):
        raise JobError('Do not start or end the job name with a dot, and do not use < > : " / \\ | ? *')
    if re.match(r"(con|prn|aux|nul|com\d|lpt\d)(\.|$)", name, re.IGNORECASE):
        raise JobError("Windows reserves this name. Use a different job name.")
    return name


def free_name(name, used):
    """Return name, or name with a number if it is in use. Windows ignores case."""
    stem, ext = os.path.splitext(name)
    number, result = 1, name
    while result.casefold() in used:
        number += 1
        result = f"{stem} ({number}){ext}"
    used.add(result.casefold())
    return result


def content_error(path, ext):
    """Return why the content does not fit the file type, or None."""
    with open(path, "rb") as file:
        head = file.read(12)
    if not head:
        return "The file is empty."
    if ext in (".jpg", ".jpeg"):
        good = head.startswith(b"\xff\xd8")
    elif ext == ".png":
        good = head.startswith(b"\x89PNG\r\n\x1a\n")
    elif KINDS[ext] == "photo":
        good = head[4:8] == b"ftyp"
    else:
        good = head[4:8] in MOVIE_ATOMS
    return None if good else f"The content does not match the file type {ext}."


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


def problem(path, size, kind, reason):
    return {"source": str(path), "size": size, "kind": kind, "reason": reason}


def natural(path):
    return [int(p) if p.isdigit() else p.casefold() for p in re.split(r"(\d+)", str(path))]


def scan(sources, root):
    """List the files in sources. Returns (files, problems). Subfolders are included."""
    root = os.path.realpath(root)
    paths, problems, seen, files = [], [], set(), []

    def unreadable(err):
        problems.append(problem(err.filename, 0, "failed", "The folder could not be read."))

    for source in map(Path, sources):
        if os.path.realpath(source) == root:
            problems.append(problem(source, 0, "unsupported", "This is the jobs folder. Choose a different folder."))
            continue
        if not source.is_dir():
            paths.append(source)
            continue
        for folder, names, entries in os.walk(source, onerror=unreadable):
            # Never import other jobs.
            names[:] = [n for n in names if os.path.realpath(os.path.join(folder, n)) != root]
            paths.extend(Path(folder, n) for n in entries)
    for path in sorted(paths, key=natural):
        key = os.path.normcase(os.path.realpath(path))
        if path.name.lower() in SYSTEM_FILES or key in seen:
            continue
        seen.add(key)
        ext, size = path.suffix.lower(), 0
        try:
            size = path.stat().st_size
            reason = "This file type is not supported." if ext not in KINDS else content_error(path, ext)
        except OSError as err:
            problems.append(problem(path, size, "failed", reason_for(err)))
            continue
        if reason:
            problems.append(problem(path, size, "unsupported", reason))
        else:
            files.append({"path": path, "size": size, "kind": KINDS[ext]})
    return files, problems


# ---------- Verified copy ----------

def set_times(path, st):
    """Copy the file dates. Windows also gets the creation date."""
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    created = getattr(st, "st_birthtime_ns", st.st_ctime_ns) // 100 + EPOCH_AS_FILETIME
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
        value = wintypes.FILETIME(created & 0xFFFFFFFF, created >> 32)
        if not kernel32.SetFileTime(handle, ctypes.byref(value), None, None):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(handle)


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


def create_job(root, name, files, problems, progress=None, cancelled=lambda: False):
    """Make a job folder and copy files into it. Returns (folder, job)."""
    name = job_name(name)
    if not files:
        raise JobError("Add at least one supported photo or video.")
    root = Path(root)
    progress = {} if progress is None else progress
    total = sum(f["size"] for f in files)
    folder = root / name
    try:
        root.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(root).free < total + SPARE_SPACE:
            raise JobError("The drive for the jobs folder does not have enough free space.")
        folder.mkdir()
    except FileExistsError as err:
        raise JobError("This name is in use. Use a different job name.") from err
    except OSError as err:
        raise JobError("The job folder could not be made. Check the jobs folder.") from err

    # Each byte counts twice: once for the copy and once for the check.
    progress.update(done=0, total=2 * total, file="", index=0, count=len(files))

    def step(count):
        progress["done"] += count
        if cancelled():
            raise Cancelled

    try:
        for sub in FOLDERS:
            (folder / sub).mkdir()
        job = {"format": FORMAT, "version": VERSION, "name": name,
               "created": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "state": "importing", "items": [], "problems": list(problems)}
        write_json(folder / "job.json", job)
        used, full, expected = set(), None, 0
        for index, entry in enumerate(files, 1):
            path = entry["path"]
            progress.update(file=path.name, index=index)
            try:
                step(0)
                if full:
                    raise full
                target = free_name(path.name, used)
                size, sha = copy_verified(path, folder / "originals" / target, step)
                file = f"originals/{target}"
                job["items"].append(new_item(entry["kind"], file, {
                    "file": file, "source": str(path), "size": size, "sha256": sha}))
            except (OSError, JobError) as err:
                if is_full(err):
                    full = err  # do not try the other files
                job["problems"].append(problem(path, entry["size"], "failed", reason_for(err)))
            expected += 2 * entry["size"]
            progress["done"] = expected
        job["state"] = "ready"
        write_json(folder / "job.json", job)
        return folder, job
    except Cancelled:
        shutil.rmtree(folder, ignore_errors=True)  # this call made the folder, so it holds copies only
        if folder.exists():
            raise JobError(f"Cancelled, but some copies were not deleted. Another program can have them open. Delete this folder: {folder}")
        raise


def list_jobs(root):
    """Return a summary of each job in root, newest first."""
    found = []
    try:
        folders = [p for p in Path(root).iterdir() if (p / "job.json").is_file()]
    except OSError:
        return []
    for folder in folders:
        try:
            job = read_job(folder)
            items = [i for i in job["items"] if i.get("selected", True)]
            found.append({
                "folder": folder.name, "created": str(job.get("created", "")), "state": job.get("state"),
                "photos": sum(i.get("kind") == "photo" for i in items),
                "videos": sum(i.get("kind") == "video" for i in items),
                "checked": sum(i.get("status", "new") != "new" for i in items),
                "problems": job.get("problems", [])})
        except JobError as err:
            found.append({"folder": folder.name, "created": "", "error": str(err)})
        except (AttributeError, TypeError):
            found.append({"folder": folder.name, "created": "", "error": "The job file is damaged."})
    return sorted(found, key=lambda j: (j["created"], j["folder"]), reverse=True)
