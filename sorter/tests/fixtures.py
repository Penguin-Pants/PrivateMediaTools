"""Synthetic pictures and job folders for the tests. python fixtures.py <folder> makes a job for the page test."""
import json
import random
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw, ImageFilter  # noqa: E402

import analysis  # noqa: E402,F401 - adds HEIC to Pillow
import jobfile
import jobs  # noqa: E402


def scene(seed, blur=0, size=(1600, 1200), shift=0):
    """Return colored shapes. The same seed gives the same scene."""
    rng = random.Random(seed)
    im = Image.new("RGB", size, tuple(rng.randrange(40, 200) for _ in range(3)))
    draw = ImageDraw.Draw(im)
    for _ in range(60):
        x, y, r = rng.randrange(size[0]) + shift, rng.randrange(size[1]), rng.randrange(40, 260)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=tuple(rng.randrange(256) for _ in range(3)))
        draw.line((x - r, y, x + r, y + r), fill=(255, 255, 255), width=3)
    return im.filter(ImageFilter.GaussianBlur(blur)) if blur else im


def save(path, im, taken=None, subsec=None, offset="+01:00", **options):
    exif = Image.Exif()
    if taken:
        ifd = exif.get_ifd(0x8769)
        ifd[0x9003] = taken
        ifd[0x9011] = offset
        if subsec:
            ifd[0x9291] = subsec
    im.save(path, exif=exif, **options)


def make_job(root, name, files):
    folder = root / name
    for sub in jobs.FOLDERS:
        (folder / sub).mkdir(parents=True)
    items = []
    for path in sorted(files[0].iterdir(), key=jobs.natural):
        kind = jobs.KINDS.get(path.suffix.lower())
        if kind:
            current = "originals/" + path.name
            size, digest = jobs.copy_verified(path, folder / current)
            items.append(jobfile.new_item(kind, current, {"file": current, "size": size, "sha256": digest}))
    jobfile.write_json(folder / "job.json", {"format": jobfile.FORMAT, "version": 1,
                                             "state": "ready", "name": name, "items": items})
    return folder


def page_job(root):
    """A burst of three, one single photo, one HEIC photo, one damaged photo and one video."""
    source = root / "Import"
    source.mkdir(parents=True)
    for number, blur, subsec in ((1, 4, "100"), (2, 0, "300"), (3, 2, "500")):
        save(source / f"IMG_{number}.jpg", scene(1, blur, shift=number), "2026:06:01 12:00:00", subsec)
    save(source / "IMG_4.jpg", scene(2), "2026:06:01 12:05:00")
    save(source / "IMG_5.HEIC", scene(3), "2026:06:01 12:06:00", format="HEIF")
    (source / "IMG_6.jpg").write_bytes(b"\xff\xd8\xff\xe0 damaged")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=2", "-c:v", "libvpx-vp9", "-f", "mp4",
                    "-metadata", "creation_time=2026-06-01T11:07:00Z", str(source / "clip.mov")], check=True)
    return source, make_job(root / "Jobs", "Garden party", [source])


if __name__ == "__main__":
    print(json.dumps([str(p) for p in page_job(Path(sys.argv[1]))]))
