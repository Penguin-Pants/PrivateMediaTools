"""The photos of a folder or a job, and the run that writes the copies. Originals are never changed."""
import contextlib
import errno
import os
import re
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import dates
import jobfile
import watermark
from jobfile import JobError

OUT = "watermarked"
WORKERS = min(3, os.cpu_count() or 1)  # each photo needs much memory
SYSTEM_FILES = {"thumbs.db", "desktop.ini", ".ds_store"}


def natural(name):
    return [int(p) if p.isdigit() else p.casefold() for p in re.split(r"(\d+)", name)]


def is_full(err):
    return isinstance(err, OSError) and (err.errno == errno.ENOSPC or getattr(err, "winerror", None) in (39, 112))


def reason(err):
    if isinstance(err, (JobError, ValueError)) and str(err).endswith("."):
        return str(err)
    if isinstance(err, FileNotFoundError):
        return "The file was not found. It can be moved, or its drive can be disconnected."
    if isinstance(err, PermissionError):
        return "Access was denied. Another program can have the file open."
    if is_full(err):
        return "The drive is full."
    return "This photo could not be read or saved. No copy was written."


def out_folder(parent):
    """Return the folder for the copies. A link to another folder is refused, because it can lead to originals."""
    out = Path(parent) / OUT
    try:
        out.mkdir(exist_ok=True)
    except FileExistsError as err:
        raise JobError(f"A file has the name {OUT}. Rename it, then try again.") from err
    if os.path.normcase(os.path.realpath(out)) != os.path.normcase(os.path.join(os.path.realpath(parent), OUT)):
        raise JobError(f"The {OUT} folder is a link to another folder. Replace it with a regular folder.")
    return out


class Folder:
    """A folder that the user picked. The id of a photo is its file name."""
    job = False

    def __init__(self, folder):
        self.folder, self.title, self.out = Path(folder), str(folder), Path(folder) / OUT
        if self.folder.name.casefold() == OUT:
            raise JobError("This folder holds watermarked copies. Choose the folder with the photos before the watermark.")
        with os.scandir(folder) as entries:
            files = sorted((e.name for e in entries if e.is_file() and e.name.lower() not in SYSTEM_FILES), key=natural)
        self.paths = {name: self.folder / name for name in files if watermark.IMAGE_EXT.search(name) and not name.startswith("._")}
        self.skipped = [name for name in files if name not in self.paths]
        self.note = None

    def existing(self):
        """Return how many copies a new run replaces."""
        return sum((self.out / name).is_file() for name in self.paths)

    def finish(self, key, temp):
        jobfile.replace(temp, self.out / key)


class Job:
    """The photos of a job. The copy is made from the finished picture. See docs/job-format.md."""
    job = True

    def __init__(self, folder):
        job = jobfile.open_ready(folder)
        self.folder, self.title, self.out = Path(folder), f"Job: {job.get('name') or Path(folder).name}", Path(folder) / OUT
        self.sources, self.paths, self.skipped = {}, {}, []
        for item in jobfile.items(job, "photo"):
            source = self.source(item)
            path = jobfile.resolve(folder, source)
            stamp = self.approval(item, path)
            if stamp is None:
                self.skipped.append(path.name)
                continue
            self.sources[item["id"]], self.paths[item["id"]] = (source, stamp), path
        self.note = (f"Skipped {len(self.skipped)} photos without current approval. Review them in Final Check."
                     if self.skipped else None)

    @staticmethod
    def approval(item, path):
        check = item.get("check")
        if (item.get("status") != "approved" or not isinstance(check, dict) or check.get("sent")
                or check.get("requested") or check.get("file") != Job.source(item)
                or not isinstance(check.get("faces"), list)):
            return None
        try:
            info = path.stat()
        except OSError:
            return None
        stamp = f"{info.st_size}-{info.st_mtime_ns}-{info.st_ino}"
        return stamp if check.get("stamp") == stamp else None

    @staticmethod
    def source(item):
        return item.get("covered") or item.get("current")

    def existing(self):
        found = 0
        for item in jobfile.items(jobfile.read_job(self.folder), "photo"):
            if item["id"] not in self.paths:
                continue
            with contextlib.suppress(JobError):
                found += bool(item.get(OUT)) and jobfile.resolve(self.folder, item[OUT]).is_file()
        return found

    def finish(self, key, temp):
        """Give the copy its name and write it in job.json, in one locked step."""
        made = kept = None

        def change(job):
            nonlocal made, kept
            item = next((i for i in jobfile.items(job) if i["id"] == key), None)
            if item is None or (self.source(item), self.approval(item, self.paths[key])) != self.sources[key]:
                raise JobError(jobfile.CHANGED)
            others = {i.get(OUT) for i in jobfile.items_all(job) if i is not item}
            name, own = self.paths[key].name, item.get(OUT)
            stem, ext = os.path.splitext(name)
            pattern = re.escape(f"{OUT}/{stem}") + r"( \(\d+\))?" + re.escape(ext)
            if not (isinstance(own, str) and re.fullmatch(pattern, own) and own not in others):
                used = {n.casefold() for n in os.listdir(self.out)} | {str(f).rsplit("/", 1)[-1].casefold() for f in others}
                own = f"{OUT}/{jobfile.free_name(name, used)}"
            target = self.folder / own
            if target.exists():  # keep the earlier copy until job.json is written
                aside = temp.with_name(f".old-{secrets.token_hex(8)}")
                jobfile.replace(target, aside)
                kept = aside
            made = target
            jobfile.replace(temp, target)
            item[OUT] = own

        def undo():
            if kept:
                jobfile.replace(kept, made)
            elif made:
                made.unlink(missing_ok=True)

        def clean(job):
            if kept:
                with contextlib.suppress(OSError):
                    kept.unlink()
        jobfile.update_job(self.folder, change, clean, undo)


def job_of(folder):
    """Return the job folder if folder is a job or one of its subfolders, or None."""
    folder = Path(folder)
    inside = folder.name.lower() in ("originals", "edited", "covered", "share", OUT)
    for path in (folder, folder.parent) if inside else (folder,):
        with contextlib.suppress(FileNotFoundError):
            if jobfile.FORMAT in (path / "job.json").read_text(encoding="utf-8", errors="replace"):
                return path
    return None


def open_photos(path):
    job = job_of(path)
    return Job(job) if job else Folder(path)


class Run:
    """Write the copies in the background. The page reads state()."""

    def __init__(self, photos, stamp):
        self.photos, self.stamp = photos, stamp
        self.stop, self.lock = threading.Event(), threading.Lock()
        self.saved, self.failed, self.full, self.state = 0, [], False, "running"
        self.error = None
        self.thread = threading.Thread(target=self.work, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def status(self):
        with self.lock:
            return {"state": self.state, "saved": self.saved, "failed": list(self.failed), "total": len(self.photos.paths),
                    "error": self.error, "full": self.full}

    def work(self):
        try:
            out_folder(self.photos.folder)
            with ThreadPoolExecutor(WORKERS) as pool:
                list(pool.map(self.one, self.photos.paths))
        except Exception as err:  # noqa: BLE001 - the page must show a result
            self.error = reason(err) if isinstance(err, (JobError, OSError)) else "The copies could not be made."
        with self.lock:
            self.state = "failed" if self.error else "stopped" if self.stop.is_set() or self.full else "done"

    def one(self, key):
        if self.stop.is_set() or self.full:
            return
        try:
            self.save(key)
            with self.lock:
                self.saved += 1
        except Exception as err:  # noqa: BLE001 - one bad photo must not stop the others
            with self.lock:
                self.full = self.full or is_full(err)
                self.failed.append({"name": self.photos.paths[key].name, "reason": reason(err)})

    def save(self, key):
        path = self.photos.paths[key]
        times = dates.for_copy(path)
        data = watermark.mark(path, self.stamp)
        temp = out_folder(self.photos.folder) / f".partial-{secrets.token_hex(8)}"
        try:
            with open(temp, "xb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            dates.set_dates(temp, *times)  # the rename keeps them
            self.photos.finish(key, temp)
        finally:
            temp.unlink(missing_ok=True)
