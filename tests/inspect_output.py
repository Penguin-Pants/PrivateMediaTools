"""Print facts about one photo as JSON, for tests/pixelator.e2e.cjs.

Run: python tests/inspect_output.py <file> <x> <y> <size>
x, y and size give a square in upright coordinates; std is the luminance standard deviation there.
"""
import json
import sys
import warnings

warnings.filterwarnings("ignore")

import numpy  # noqa: E402
import piexif  # noqa: E402
import pillow_heif  # noqa: E402
from PIL import Image, ImageOps  # noqa: E402

pillow_heif.register_heif_opener()


def main(path, x, y, size):
    im = Image.open(path)
    fmt = im.format
    raw = im.info.get("exif")
    upright = im if fmt == "HEIF" else ImageOps.exif_transpose(im)
    square = numpy.asarray(upright.convert("L").crop((x, y, x + size, y + size)), dtype=float)
    exif = {"make": None, "gps": False, "orientation": None, "date": None}
    if raw:
        d = piexif.load(raw)
        exif = {
            "make": (d["0th"].get(piexif.ImageIFD.Make) or b"").decode("latin1") or None,
            "gps": bool(d["GPS"]),
            "orientation": d["0th"].get(piexif.ImageIFD.Orientation),
            "date": (d["Exif"].get(piexif.ExifIFD.DateTimeOriginal) or b"").decode("latin1") or None,
        }
    print(json.dumps({"w": upright.width, "h": upright.height, "std": float(square.std()), "format": fmt,
                      "exif": exif}))


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]))
