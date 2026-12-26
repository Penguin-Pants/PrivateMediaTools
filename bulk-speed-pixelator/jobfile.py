"""Read and change a job folder. See docs/job-format.md.

The source is job-format/jobfile.py. Each tool has an exact copy, because each tool must work alone.
Change the source, then run: python3 scripts/sync-design.py
Python 3.10 standard library only.
"""
import contextlib
import json
import os
import re
import secrets
import time
from pathlib import Path

FORMAT = "private-media-tools-job"
VERSION = 1
VARIABLE = "PRIVATE_MEDIA_JOB"  # the launcher gives the job folder to a tool in this environment variable
LAUNCHER = "PRIVATE_MEDIA_LAUNCHER"  # "port.token" of the launcher, for the link back to it
WORK = ("edited", "covered")  # tools write in these folders only
LOCK_STALE, LOCK_WAIT = 30, 40
CHANGED = "Another tool changed this file. Open it again from the job."


class JobError(Exception):
    """A problem with a message for the user."""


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
def windows_guard(path):
    """Lock a stable byte range. Windows releases it when the last handle closes."""
    if os.name != "nt":
        yield
        return
    import msvcrt
    deadline = time.monotonic() + LOCK_WAIT
    with open(path, "a+b") as guard:
        guard.seek(0)
        while True:
            try:
                msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError as err:
                if time.monotonic() >= deadline:
                    raise JobError("Another tool is changing this job. Try again.") from err
                time.sleep(0.05)
        try:
            yield
        finally:
            msvcrt.locking(guard.fileno(), msvcrt.LK_UNLCK, 1)


@contextlib.contextmanager
def locked(folder):
    with windows_guard(Path(folder) / ".job.guard"), token_lock(folder) as check:
        yield check


@contextlib.contextmanager
def token_lock(folder):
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


def update_job(folder, change, done=lambda job: None, failed=lambda: None):
    """Read job.json, call change(job) and write the result, safe against other tools.

    done(job) runs after the write and failed() after an error. Both run while the lock is held.
    """
    with locked(folder) as check:
        try:
            job = read_job(folder)
            change(job)
            write_json(Path(folder) / "job.json", job, check)
        except BaseException:
            failed()
            raise
        done(job)
        return job


def new_item(kind, current, original=None, made_from=None):
    return {"id": secrets.token_hex(6), "kind": kind, "original": original, "made_from": made_from,
            "current": current, "covered": None, "selected": True, "status": "new", "boxes": None}


def free_name(name, used):
    """Return name, or name with a number if it is in use. Windows ignores case."""
    stem, ext = os.path.splitext(name)
    number, result = 1, name
    while result.casefold() in used:
        number += 1
        result = f"{stem} ({number}){ext}"
    used.add(result.casefold())
    return result


# ---------- For the tools ----------

def open_ready(folder):
    """Return the job if tools can use it."""
    job = read_job(folder)
    if job.get("state") != "ready":
        raise JobError("The import of this job did not finish. Create the job again.")
    return job


def from_environment():
    """Return the job folder from the launcher, or None."""
    value = os.environ.get(VARIABLE)
    return Path(value) if value else None


def launcher_query():
    """Return the part of the page address that shows the link back to the launcher, or an empty text."""
    value = os.environ.get(LAUNCHER)
    return f"?launcher={value}" if value else ""


def items(job, kind=None):
    """Return the items that the user did not reject."""
    return [i for i in job["items"] if isinstance(i, dict) and i.get("id") and i.get("selected", True)
            and (kind is None or i.get("kind") == kind)]


def resolve(folder, file):
    """Return the full path of a file that job.json names. It must be inside the job folder."""
    folder = Path(os.path.realpath(folder))
    if isinstance(file, str) and file and not re.search(r"[\\:\x00]", file):
        path = Path(os.path.realpath(folder / file))
        if path.is_relative_to(folder) and path != folder:
            return path
    raise JobError("The job file names a file outside the job folder.")


def work_folder(folder, area):
    """Return edited/ or covered/. A link to another folder, such as originals/, is refused."""
    path = Path(folder) / area
    # Compare the real paths, because islink() does not find a Windows junction.
    if os.path.normcase(os.path.realpath(path)) != os.path.normcase(os.path.join(os.path.realpath(folder), area)):
        raise JobError(f"The {area} folder of this job is a link to another folder. Replace it with a regular folder.")
    path.mkdir(exist_ok=True)
    return path


def temporary(folder, area, ext):
    """Return a new name for unfinished output. Give the finished file to one of the save functions."""
    if area not in WORK:
        raise ValueError(area)
    return work_folder(folder, area) / f".partial-{secrets.token_hex(8)}{ext}"


def files_of(item):
    """Return the files in edited/ and covered/ that the item uses."""
    corrected = item.get("corrected")
    corrected = corrected if isinstance(corrected, dict) else {}
    named = [item.get("current"), item.get("covered"), corrected.get("from"), corrected.get("to")]
    return {n for n in named if isinstance(n, str) and re.fullmatch(r"(edited|covered)/(?!\.\.?$)[^/\\:\x00]+", n)}


def change_item(folder, item_id, current, change, temp=None, area=None, name=None, own=None):
    """Call change(job, item, file) in one locked step and return the item.

    current: the file that the tool opened. The step fails if the item has a different one now. None skips this check.
    temp, area, name: the finished output. It gets a free name in area, and file is its path in the job.
    own: the earlier output of this item. Output with the same name replaces it.
    Files of the item in edited/ and covered/ that no item uses after the step are deleted.
    """
    folder = Path(folder)
    before, result, made, kept = set(), None, None, None

    def step(job):
        nonlocal made, before, result, kept
        for work in WORK:
            work_folder(folder, work)
        result = next((i for i in items(job) if i["id"] == item_id), None)
        if result is None or current not in (None, result.get("current")):
            raise JobError(CHANGED)
        before, file = files_of(result), None
        if temp is not None:
            stem, ext = os.path.splitext(name)
            again = own and re.fullmatch(re.escape(f"{area}/{stem}") + r"( \(\d+\))?" + re.escape(ext), own, re.IGNORECASE)
            others = set().union(*(files_of(i) for i in items_all(job) if i is not result))
            if again and own not in others:
                file = own
                # Keep the earlier output until job.json is written.
                aside = folder / area / f".old-{secrets.token_hex(8)}{ext}"
                with contextlib.suppress(FileNotFoundError):
                    replace(folder / file, aside)
                    kept = aside
                os.rename(temp, folder / file)
                made = folder / file
            else:
                used = {n.casefold() for n in os.listdir(folder / area)}
                used |= {Path(f).name.casefold() for f in others | before if f.startswith(area + "/")}
                file = f"{area}/{free_name(name, used)}"
                made = folder / file
                os.rename(temp, made)
        change(job, result, file)

    def undo():
        if kept:
            replace(kept, folder / own)
        elif made:
            made.unlink(missing_ok=True)

    def clean(job):
        unused = [folder / f for f in before - set().union(*(files_of(i) for i in items_all(job)))]
        for path in [kept, *unused] if kept else unused:
            with contextlib.suppress(OSError):
                path.unlink()

    # Another tool can use the same names as soon as the lock is free, so both run before that.
    update_job(folder, step, clean, undo)
    return result


def items_all(job):
    return [i for i in job["items"] if isinstance(i, dict)]


def save_covered(folder, item_id, current, temp, name):
    """Move the pixelated copy to covered/. It replaces the earlier copy of the same item."""
    covered = next((i.get("covered") for i in items(read_job(folder)) if i["id"] == item_id), None)

    def change(job, item, file):
        item.update(covered=file, status="covered")

    return change_item(folder, item_id, current, change, temp, "covered", name, covered)


def set_clear(folder, item_id, current):
    """The user checked the file. No face needs a cover."""
    def change(job, item, file):
        item.update(covered=None, status="clear")

    return change_item(folder, item_id, current, change)


def save_new(folder, item_id, temp, name, kind="photo"):
    """Move a new file, such as a frame, to edited/ and add an item for it. Returns the new item."""
    made = []

    def change(job, item, file):
        made.append(new_item(kind, file, made_from=item["id"]))
        job["items"].append(made[0])

    change_item(folder, item_id, None, change, temp, "edited", name)
    return made[0]
