"""The files that are open, with the choices of the user. A choice is "keep", "reject" or None."""
import filecmp
import hashlib
import json
import os
import re
from pathlib import Path

import jobfile
import jobs

KEPT = "kept"
CHOICES = ("keep", "reject", None)


def choices_dir():
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else None
    return Path(base or Path.home() / ".local/share") / "PrivateMediaTools" / "sort-choices"


def new_file(key, name, kind, path, choice, made_from=None, error=None):
    return {"id": key, "name": name, "kind": kind, "path": path, "choice": choice, "made_from": made_from, "error": error}


def job_of(folder):
    """Return the job folder if folder is a job or one of its subfolders, or None."""
    for path in (folder, folder.parent) if folder.name.lower() in jobs.FOLDERS else (folder,):
        try:
            if jobfile.FORMAT in (path / "job.json").read_text(encoding="utf-8", errors="replace"):
                return path
        except FileNotFoundError:
            pass
    return None


class JobFiles:
    """The files of a job. Choices go to job.json. No file is changed, moved or deleted."""
    is_job = True

    def __init__(self, folder):
        self.folder = folder
        job = jobfile.open_ready(folder)
        self.title = str(job.get("name") or folder.name)
        self.files = {}
        for item in jobfile.items_all(job):
            if not item.get("id") or item.get("kind") not in ("photo", "video"):
                continue
            path, error = None, None
            try:
                path = jobfile.resolve(folder, item.get("current"))
            except jobfile.JobError as err:
                error = str(err)
            choice = "reject" if not item.get("selected", True) else "keep" if item.get("sorted") is True else None
            self.files[item["id"]] = new_file(item["id"], str(item.get("current")).rsplit("/", 1)[-1], item["kind"], path,
                                              choice, item.get("made_from"), error)

    def choose(self, choices):
        def change(job):
            found = {i.get("id"): i for i in jobfile.items_all(job)}
            if not choices.keys() <= found.keys():
                raise jobfile.JobError("This file is not in the job any more. Open the job again.")
            for key, choice in choices.items():
                found[key].update(selected=choice != "reject", sorted=choice is not None)
        jobfile.update_job(self.folder, change)


class FolderFiles:
    """A folder that is not a job. Choices go to the user's local application data, not next to the files."""
    is_job = False

    def __init__(self, folder, store):
        self.folder, self.title = folder, str(folder)
        key = os.path.normcase(os.path.realpath(folder))
        self.file = store / f"{hashlib.sha256(key.encode('utf-8', 'surrogatepass')).hexdigest()[:32]}.json"
        saved, self.files, self.stamps = self.read(), {}, {}
        for path in sorted(folder.iterdir(), key=jobs.natural):
            kind = jobs.KINDS.get(path.suffix.lower())
            if not kind or path.name.startswith(".") or not path.is_file():
                continue
            st, entry = path.stat(), saved.get(path.name)
            self.stamps[path.name] = [st.st_size, st.st_mtime_ns]
            # A choice belongs to the file that the user saw, not to a new file with the same name.
            good = isinstance(entry, dict) and entry.get("file") == self.stamps[path.name] and entry.get("choice") in CHOICES
            self.files[path.name] = new_file(path.name, path.name, kind, path, entry["choice"] if good else None)

    def read(self):
        try:
            files = json.loads(self.file.read_text(encoding="utf-8"))["files"]
            return files if isinstance(files, dict) else {}
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            return {}

    def choose(self, choices):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with jobfile.locked(self.file.parent) as check:  # the tool can be open two times
            saved = self.read()
            for name, choice in choices.items():
                saved[name] = {"file": self.stamps[name], "choice": choice}
            jobfile.write_json(self.file, {"version": 1, "folder": self.title, "files": saved}, check)

    def copy_kept(self, task):
        """Copy the kept files to the folder "kept". Each copy is compared with its source and keeps its dates."""
        kept = [f for f in self.files.values() if f["choice"] == "keep"]
        target = self.folder / KEPT
        task.update(count=len(kept), index=0, copied=0, failed=[])
        # A link can lead to the files of the user or to a different drive.
        if os.path.normcase(os.path.realpath(target)) != os.path.normcase(os.path.join(os.path.realpath(self.folder), KEPT)):
            raise jobfile.JobError(f'The folder "{KEPT}" is a link to another folder. Rename it, then try again.')
        target.mkdir(exist_ok=True)
        used = {n.casefold() for n in os.listdir(target)}
        for index, file in enumerate(kept, 1):
            task.update(index=index)
            try:
                if not self.has_copy(target, file):
                    jobs.copy_verified(file["path"], target / jobfile.free_name(file["name"], used))
                    task["copied"] += 1
            except (OSError, jobfile.JobError) as err:
                task["failed"].append(f"{file['name']}: {jobs.reason_for(err)}")

    @staticmethod
    def has_copy(target, file):
        """Return True if an earlier copy has the same name, modified date and content."""
        source = file["path"].stat()
        stem, ext = os.path.splitext(file["name"])
        name = re.compile(re.escape(stem) + r"( \(\d+\))?" + re.escape(ext), re.IGNORECASE)
        for path in target.iterdir():
            if name.fullmatch(path.name):
                # Some drives store dates in steps of 2 seconds.
                if abs(path.stat().st_mtime - source.st_mtime) <= 2 and filecmp.cmp(file["path"], path, shallow=False):
                    return True
        return False


def open_files(path, store):
    folder = Path(path)
    job = job_of(folder)
    return JobFiles(job) if job else FolderFiles(folder, store)
