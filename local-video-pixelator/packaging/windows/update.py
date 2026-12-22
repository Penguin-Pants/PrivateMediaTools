"""Generate the small portable update and verify its overlay on the previous patch."""

import hashlib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[2]
DOWNLOADS = ROOT / "downloads"
FULL = ROOT / "dist/Local-Video-Pixelator-Windows-x64.zip"
UPDATE = DOWNLOADS / "Reliability-update.zip"
FILES = (
    "app.py",
    "jobfile.py",
    "media.py",
    "recovery.py",
    "tracking.py",
    "quicktime.py",
    "local-video-pixelator-index.html",
    "README.md",
    "portable.py",
    *sorted(
        p.relative_to(ROOT).as_posix()
        for p in (ROOT / "design").rglob("*")
        if p.is_file()
    ),
)


def build():
    with ZipFile(FULL) as full, ZipFile(DOWNLOADS / "MOV-export-update.zip") as base:
        overlay = {name: base.read(name) for name in base.namelist()}
        with ZipFile(UPDATE, "w") as patch:
            for name in FILES:
                source = ROOT / (
                    "packaging/windows/portable.py" if name == "portable.py" else name
                )
                data = full.read("Local Video Pixelator/" + name)
                if data != source.read_bytes():
                    raise ValueError(f"Rebuild portable ZIP before packaging {name}")
                patch.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
        with ZipFile(UPDATE) as check:
            overlay.update({name: check.read(name) for name in check.namelist()})
            for name in FILES:
                if overlay[name] != full.read("Local Video Pixelator/" + name):
                    raise ValueError(f"Overlay mismatch for {name}")
    checksum = hashlib.sha256(UPDATE.read_bytes()).hexdigest()
    UPDATE.with_suffix(".sha256").write_text(f"{checksum}  {UPDATE.name}\n")
    print(checksum)


if __name__ == "__main__":
    build()
