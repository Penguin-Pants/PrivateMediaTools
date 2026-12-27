"""The files to check: from a job or from a plain folder. Results of a job go to `check` in job.json."""
import copy
import os
import threading
from pathlib import Path

import jobfile
import reader
from jobfile import JobError

FIELDS = ("status", "boxes", "check")
SAME = (*FIELDS, "current", "covered")  # undo needs all of these unchanged
GONE = "This file changed. Look at the new result first."


def finished(item):
    """Return the file to share, or None if a face cover tool did not finish the item."""
    status = item.get("status", "new")
    if status == "covered":
        return item.get("covered")
    if status == "clear":
        return item.get("current")
    return (item.get("covered") or item.get("current")) if status == "approved" else None


def stamp(path):
    """Change if the file changes. The number of the file is necessary, because a new copy gets the date of the photo."""
    info = os.stat(path)
    return f"{info.st_size}-{info.st_mtime_ns}-{info.st_ino}"


def valid(item, path):
    """Return the saved result if it belongs to this file."""
    check = item.get("check")
    if not isinstance(check, dict) or check.get("sent") or not isinstance(check.get("faces"), list):
        return None
    try:
        if check.get("stamp") != stamp(path):
            return None
        # Older full checks have no coverage counts. Expose both recovery actions
        # even if decoding fails before a new result can be written.
        if check.get("every") and "decoded" not in check:
            return {**check, "requested": True}
        return check
    except OSError:
        return None


def sent_back(item):
    """Return the result of a file that the user sent back, while the item still has that file."""
    check = item.get("check")
    known = isinstance(check, dict) and check.get("sent") and check.get("file") in (item.get("covered"), item.get("current"))
    return check if known and item.get("status", "new") == "new" else None


class JobFiles:
    is_job = True

    def __init__(self, folder):
        self.folder = Path(folder)
        self.title = jobfile.open_ready(folder).get("name") or self.folder.name

    def items(self):
        return jobfile.items(jobfile.read_job(self.folder))

    def path(self, file):
        return jobfile.resolve(self.folder, file)

    def change(self, item_id, change):
        return jobfile.change_item(self.folder, item_id, None, lambda job, item, file: change(item))


class FolderFiles:
    """Finished files without a job. The results stay in memory."""
    is_job = False

    def __init__(self, folder):
        self.folder, self.title, self.lock = Path(folder), Path(folder).name or str(folder), threading.Lock()
        names = sorted(p.name for p in self.folder.iterdir() if p.is_file() and reader.kind_of(p) and not p.name.startswith("."))
        self.found = [{"id": str(n), "kind": reader.kind_of(Path(name)), "current": name, "status": "clear"}
                      for n, name in enumerate(names)]

    def items(self):
        return self.found

    def path(self, file):
        return self.folder / file

    def change(self, item_id, change):
        with self.lock:
            change(next(i for i in self.found if i["id"] == item_id))


def open_files(folder):
    folder = Path(folder)
    inside = folder.name.lower() in ("originals", "edited", "covered", "share")
    for path in (folder, folder.parent) if inside else (folder,):
        if (path / "job.json").is_file():
            return JobFiles(path)
    return FolderFiles(folder)


class Stopped(Exception):
    pass


class Checker:
    """Examine every finished file in the background and keep the decisions of the user."""

    def __init__(self):
        self.files, self.session = None, 0
        self.lock = threading.Lock()  # one decision at a time
        self.running, self.failed, self.last = None, {}, None
        self.wake, self.closed = threading.Event(), False
        self.worker = threading.Thread(target=self.work, daemon=True)
        self.worker.start()

    def open(self, folder):
        files = open_files(folder)
        self.files, self.failed, self.last = files, {}, None
        self.session += 1
        self.wake.set()

    def close(self):
        """Stop, but let a change of job.json finish. Otherwise its lock stays and blocks the other tools."""
        self.closed = True
        self.wake.set()
        self.worker.join(10)

    # ---------- Background work ----------

    def path_of(self, files, item):
        file = finished(item)
        return files.path(file) if file else None

    def due(self, files):
        """Return the next item to examine. Photos are first, because they are fast."""
        for item in sorted(files.items(), key=lambda i: i.get("kind") == "video"):
            if not finished(item):
                continue
            try:
                path = self.path_of(files, item)
                now = stamp(path)
            except (OSError, JobError):
                self.failed[item["id"]] = (finished(item), None)
                continue
            if self.failed.get(item["id"]) == (finished(item), now):
                continue
            self.failed.pop(item["id"], None)
            check = valid(item, path)
            if check is None or check.get("requested"):
                return item, path, now
        return None

    def work(self):
        while not self.closed:
            self.wake.clear()
            files, found = self.files, None
            try:
                found = self.due(files) if files else None
                if found:
                    self.examine(files, *found)
            except Stopped:
                pass
            except Exception:  # noqa: BLE001 - job.json can be busy or gone for a moment. state() shows the reason.
                found = None
            finally:
                self.running = None
            if not found:
                self.wake.wait(1)

    def examine(self, files, item, path, now):
        item_id = item["id"]
        previous = copy.deepcopy(item.get("check"))
        every = bool(previous and (previous.get("requested") or previous.get("every")))
        self.running = running = {"id": item_id, "part": 0.0}

        def stop():
            if self.closed or self.files is not files:
                raise Stopped

        try:
            source = None
            if files.is_job and item.get("kind") == "video":
                try:
                    source = stamp(files.path(item["current"]))
                except (OSError, JobError, KeyError):
                    pass  # The finished copy can still be checked without jump links.
            result = reader.check(path, every, stop, lambda part: running.update(part=part))
            if source:
                result.update(sourceStamp=source, sourceFile=item["current"])
            if stamp(path) != now:
                return  # a tool replaced the file. Examine the new one.
        except Stopped:
            raise
        except Exception:  # noqa: BLE001 - one bad file must not stop the others
            self.failed[item_id] = (finished(item), now)
            return

        def change(target):
            if target.get("check") != previous or stamp(path) != now:
                return
            if target.get("status") == item.get("status") and finished(target) == finished(item):
                if target["status"] == "approved":  # the approval was for another file or a shorter check
                    target["status"] = "covered" if target.get("covered") else "clear"
                if every and not result["every"]:
                    result["requested"] = True
                    self.failed[item_id] = (finished(item), now)
                target["check"] = {"file": finished(item), "stamp": now, **result}

        files.change(item_id, change)

    # ---------- For the page ----------

    def state(self):
        files = self.files
        if not files:
            return {"open": False}
        shown = [self.describe(files, item) for item in files.items()]
        return {"open": True, "session": self.session, "job": files.is_job, "title": files.title, "items": shown,
                "undo": self.last["id"] if self.last else None}

    def describe(self, files, item):
        status, file = item.get("status", "new"), finished(item)
        shown = {"id": item["id"], "kind": item.get("kind"), "file": file or item.get("current"), "part": None,
                 "check": None, "stamp": None}
        shown["name"] = str(shown["file"]).rsplit("/", 1)[-1]
        running = self.running
        if not file:
            sent = sent_back(item)
            return {**shown, "state": "sent" if sent else "new", "check": sent}
        try:
            path = files.path(file)
            shown["stamp"] = stamp(path)
            shown["check"] = valid(item, path)
        except (OSError, JobError):
            return {**shown, "state": "failed"}
        if running and running["id"] == item["id"]:
            shown["part"] = running["part"]
        if shown["check"] and shown["check"].get("requested"):
            shown["state"] = "failed" if self.failed.get(item["id"]) == (file, shown["stamp"]) else "waiting"
        elif status == "approved" and shown["check"]:
            shown["state"] = "approved"
        elif self.failed.get(item["id"]) == (file, shown["stamp"]):
            shown["state"] = "failed"
        else:
            shown["state"] = "checked" if shown["check"] else "waiting"
        return shown

    def item(self, item_id):
        found = next((i for i in self.files.items() if i["id"] == item_id), None) if self.files else None
        if not found:
            raise JobError("This file is not in the list.")
        return found

    def shown_path(self, item_id):
        """Return the file that the page shows: the finished one, or the last checked one after a send back."""
        item = self.item(item_id)
        return self.files.path(finished(item) or (sent_back(item) or {}).get("file") or item.get("current"))

    def examine_all(self, item_id, every=True):
        files = self.files
        self.item(item_id)

        def request(item):
            path = self.path_of(files, item)
            check = valid(item, path) if path else None
            if item.get("kind") != "video" or not check:
                raise JobError(GONE)
            if every:
                item["check"] = {**check, "requested": True}
            else:
                item.pop("check", None)  # make a fresh sample
            if item["status"] == "approved":
                item["status"] = "covered" if item.get("covered") else "clear"

        with self.lock:
            files.change(item_id, request)
            self.failed.pop(item_id, None)
            self.last = None
        self.wake.set()

    def decide(self, item_id, seen, change):
        """Change an item, but only if the user saw the result of the file that is there now."""
        if not self.files or not self.files.is_job:
            raise JobError("Open the files from a job to approve them or send them back.")
        files, memory = self.files, {}

        def step(item):
            path = self.path_of(files, item)
            if path is None or stamp(path) != seen:
                raise JobError(GONE)
            memory["before"] = {k: copy.deepcopy(item.get(k)) for k in FIELDS}
            change(item, valid(item, path))
            memory["after"] = {k: copy.deepcopy(item.get(k)) for k in SAME}

        with self.lock:
            try:
                files.change(item_id, step)
            except OSError as err:
                raise JobError("The file could not be read.") from err
            self.last = {"id": item_id, "files": files, **memory}
        self.wake.set()

    def approve(self, item_id, seen):
        def change(item, check):
            if not check or check.get("requested"):
                raise JobError("This file is not checked yet.")
            item["status"] = "approved"
        self.decide(item_id, seen, change)

    def send_back(self, item_id, seen, wrong):
        """Send the item back to its face cover tool. wrong: the numbers of the finds that are not a face."""
        def change(item, check):
            check = check or {"file": finished(item), "stamp": seen, "faces": []}
            faces = [f for n, f in enumerate(check["faces"]) if n not in wrong]
            # The boxes stay. The photo tool outlines these faces, and the user picks the ones to cover.
            item.update(status="new", check={**check, "faces": faces, "sent": True})
        self.decide(item_id, seen, change)

    def undo(self):
        with self.lock:
            last, self.last = self.last, None
            if not last or last["files"] is not self.files:
                raise JobError("There is nothing to undo.")

            def step(item):
                if {k: item.get(k) for k in SAME} != last["after"]:
                    raise JobError("Another tool changed this file, so the decision stays.")
                item.update(last["before"])
            last["files"].change(last["id"], step)
        self.wake.set()
        return last["id"]
