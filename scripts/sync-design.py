"""Keep each tool's copy of the shared theme and fonts equal to design/.

python3 scripts/sync-design.py           updates every copy
python3 scripts/sync-design.py --check   fails if a copy differs (used in CI)

To add a tool, add one line to FOLDERS or INLINE and run the script.
"""

import base64
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Folders with an exact copy of theme.css and fonts/.
FOLDERS = [
    "local-video-pixelator/design",
    "bulk-speed-pixelator/design",
    "bgremover/web/design",
    "red-light-corrector/design",
]
# Pages with the theme and fonts inside the file, between the START and END lines.
INLINE = [
    "frame-extractor/index.html",
]
START = "/* design/theme.css: start */\n"
END = "/* design/theme.css: end */"


def source(root):
    design = root / "design"
    paths = [design / "theme.css", *sorted((design / "fonts").iterdir())]
    return {p.relative_to(design).as_posix(): p.read_bytes() for p in paths}


def inlined(files):
    def data(match):
        return f'url("data:font/woff2;base64,{base64.b64encode(files[match[1]]).decode()}")'

    return re.sub(r'url\("(fonts/[^"]+\.woff2)"\)', data, files["theme.css"].decode())


def sync(root, folders, pages, check):
    """Return one line for each file that differs. Correct the files unless check is set."""
    files, changed = source(root), []
    for name in folders:
        folder = root / name
        found = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
        for path in sorted(found | set(files)):
            target = folder / path
            if path in found and files.get(path) == target.read_bytes():
                continue
            changed.append(f"{name}/{path}")
            if check:
                continue
            if path in files:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(files[path])
            else:
                target.unlink()
    for name in pages:
        page = root / name
        text = page.read_bytes().decode()
        if text.count(START) != 1 or text.count(END) != 1 or text.index(START) > text.index(END):
            raise ValueError(f"{name}: one start line and one end line for design/theme.css are necessary")
        before, rest = text.split(START)
        after = rest.split(END)[1]
        new = before + START + inlined(files) + END + after
        if new != text:
            changed.append(name)
            if not check:
                page.write_bytes(new.encode())
    return changed


def main(args):
    if args not in ([], ["--check"]):
        sys.exit(__doc__)
    changed = sync(ROOT, FOLDERS, INLINE, bool(args))
    for name in changed:
        print(("Differs from design/: " if args else "Updated: ") + name)
    if args and changed:
        sys.exit("Change design/ only, then run: python3 scripts/sync-design.py")
    print(f"{len(FOLDERS) + len(INLINE)} copies equal design/.")


if __name__ == "__main__":
    main(sys.argv[1:])
