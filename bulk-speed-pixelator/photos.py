"""The photos that are open, with their saved boxes.

Boxes show where faces are. For a plain folder they go to the user's local application data, never next to
the photos, because a photo folder can be shared or synced (D-025).
"""
import hashlib
import json
import math
import os
import secrets
import threading
from pathlib import Path

import jobfile


def boxes_dir():
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else None
    return Path(base or Path.home() / ".local/share") / "PrivateMediaTools" / "photo-boxes"


class FolderPhotos:
    """A folder that the user picked. A photo's id is its file name."""

    def __init__(self, folder, names, saved, check, save_copy, boxes_folder):
        self.title, self.out = str(folder), folder / "pixelated"
        self.paths = {name: folder / name for name in names}
        self.folder, self.saved, self.check, self.save_copy = folder, set(saved), check, save_copy
        key = os.path.normcase(os.path.realpath(folder))
        self.file = boxes_folder / f"{hashlib.sha256(key.encode('utf-8', 'surrogatepass')).hexdigest()[:32]}.json"
        self.lock = threading.Lock()
        self.warning = None

    def read(self):
        try:
            photos = json.loads(self.file.read_text(encoding="utf-8"))["photos"]
            return photos if isinstance(photos, dict) else {}
        except FileNotFoundError:
            return {}
        except (ValueError, KeyError, TypeError):  # damaged: the boxes in it are lost
            return {}

    def stamp(self, name):
        st = self.paths[name].stat()
        return [st.st_size, st.st_mtime_ns]

    def listing(self):
        stored, files = {}, []
        try:
            stored = self.read()
        except OSError as err:  # the photos are still usable
            self.warning = f"Your saved boxes could not be read: {err}. You can work, but check each photo again."
        for name in self.paths:
            boxes, done = None, name in self.saved  # a copy from an earlier version has no saved boxes
            try:
                entry = stored[name]
                if entry["photo"] != self.stamp(name):  # the photo changed, so its copy is out of date
                    done = False
                else:
                    boxes = self.check(entry["boxes"])
                    done = entry["done"] is True and (done or not boxes)  # the user can delete a copy
            except (KeyError, TypeError, ValueError, OSError):
                pass
            files.append({"id": name, "name": name, "saved": name in self.saved, "boxes": boxes, "done": done})
        return files

    def set_boxes(self, name, boxes, done):
        """Save the boxes. done means that the user finished this photo with these boxes."""
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with self.lock, jobfile.windows_guard(self.file.with_suffix(".guard")):
            photos = self.read()
            photos[name] = {"photo": self.stamp(name), "boxes": boxes, "done": done}
            temp = self.file.with_name(f".{self.file.stem}-{secrets.token_hex(6)}")
            try:
                with open(temp, "x", encoding="utf-8") as file:
                    json.dump({"version": 1, "folder": self.title, "photos": photos}, file)
                    file.flush()
                    os.fsync(file.fileno())
                jobfile.replace(temp, self.file)
            finally:
                temp.unlink(missing_ok=True)

    def save(self, name, boxes):
        """Write the covered copy. Returns a warning, or None."""
        self.save_copy(self.folder, name, boxes)
        self.saved.add(name)
        try:
            self.set_boxes(name, boxes, True)
        except (OSError, jobfile.JobError) as err:  # the copy is complete, so do not stop the user
            return f"The copy is saved, but its boxes are not: {err}"
        return None


def job_of(folder):
    """Return the job folder if folder is a job or one of its subfolders, or None."""
    inside = folder.name.lower() in ("originals", "edited", "covered", "share")
    for path in (folder, folder.parent) if inside else (folder,):
        try:
            if jobfile.FORMAT in (path / "job.json").read_text(encoding="utf-8", errors="replace"):
                return path
        except FileNotFoundError:
            pass
    return None


def sent_faces(item):
    """Return the visible faces of a photo that Final Check sent back, as [x, y, w, h] in pixels.

    They get some extra room for the forehead and the chin. The page outlines them. It covers nothing by itself.
    """
    check = item.get("check")
    try:
        if not check["sent"] or item.get("status", "new") != "new" or check["file"] not in (item.get("covered"), item.get("current")):
            return []  # not sent back, or the photo changed after that
        width, height, faces = check["width"], check["height"], []
        for face in check["faces"]:
            if face["covered"]:
                continue
            x, y, w, h = face["box"]
            left, top = max(0, math.floor((x - 0.15 * w) * width)), max(0, math.floor((y - 0.25 * h) * height))
            right, bottom = min(width, math.ceil((x + 1.15 * w) * width)), min(height, math.ceil((y + 1.25 * h) * height))
            if right > left and bottom > top:
                faces.append([left, top, right - left, bottom - top])
        return faces
    except (KeyError, TypeError, ValueError, OverflowError):  # no result, or not a result that this tool knows
        return []


class JobPhotos:
    """The photos of a job. Boxes and status go to job.json. See docs/job-format.md."""

    def __init__(self, folder, check, write_copy):
        job = jobfile.open_ready(folder)
        self.folder, self.title, self.out = folder, f"Job: {job.get('name') or folder.name}", folder / "covered"
        self.check, self.write_copy, self.warning = check, write_copy, None
        self.items = {i["id"]: i for i in jobfile.items(job, "photo")}
        self.paths = {key: jobfile.resolve(folder, i.get("current")) for key, i in self.items.items()}

    def listing(self):
        files = []
        for key, item in self.items.items():
            try:
                boxes = self.check(item["boxes"])
            except (KeyError, ValueError):
                boxes = None
            saved = bool(item.get("covered")) and jobfile.resolve(self.folder, item["covered"]).is_file()
            status = item.get("status", "new")
            files.append({"id": key, "name": self.paths[key].name, "saved": saved, "boxes": boxes, "faces": sent_faces(item),
                          # A deleted copy must be made again.
                          "done": status != "new" and (saved or not item.get("covered"))})
        return files

    def set_boxes(self, key, boxes, done):
        """Save the boxes. done means that the user checked the photo and no face needs a cover."""
        def change(job, item, file):
            item["boxes"] = boxes
            if done:
                item.update(covered=None, status="clear")
            else:
                item["status"] = "new"  # the covered copy, if any, does not have these boxes
        self.items[key] = jobfile.change_item(self.folder, key, self.items[key].get("current"), change)

    def save(self, key, boxes):
        """Write the covered copy and change the item in the same step."""
        current = self.items[key].get("current")

        def change(job, item, file):
            item.update(covered=file, status="covered", boxes=boxes)

        def place(temp):
            job = jobfile.read_job(self.folder)
            own = next((i.get("covered") for i in jobfile.items(job) if i["id"] == key), None)
            self.items[key] = jobfile.change_item(self.folder, key, current, change, temp, "covered",
                                                  self.paths[key].name, own)
        self.write_copy(self.paths[key], self.out, boxes, place)
