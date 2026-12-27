# Batch Watermark

Add your logo to a folder of photos. JPG, PNG and HEIC. It runs on your computer only and has no network access.

![Batch Watermark with a synthetic photo](docs/screen.png)

## Install once

1. Install Python 3.11 to 3.14 from python.org. Keep "tcl/tk and IDLE" checked.
2. Open a terminal in this folder and run:

```bash
python -m pip install -r requirements.txt
```

If Bulk Speed Pixelator already works, this step is not necessary. It uses the same packages.

## Use

1. Double-click `batch-watermark.pyw`.
2. **Logo**: choose a PNG or SVG file.
3. **Photos**: choose a folder. Subfolders are not included.
4. **Position and size**: choose one of nine positions, or drag the logo in the photo. With the keyboard, select the photo and use the arrow keys. Set size, distance from the edge and opacity.
5. Use **Next** to look at a portrait and a landscape photo.
6. Click **Add watermark**.

The tool remembers the last logo and settings. It stops 5 minutes after you close the page, but never during a run.

## Rules

- Your photos never change. Copies go in a `watermarked` subfolder with the same file name and format.
- A new run starts from your photos again and replaces the earlier copies. The page shows how many.
- The size is a percentage of the shorter side of each photo. It applies to the longest side of the logo.
- Copies keep all metadata: date, location, camera data, XMP, IPTC and color profile. The small preview in the file gets the logo too, if the file has a usual preview.
- The file date is the date taken. Without one, the tool uses the dates of your photo.
- HDR and depth data stay.
- JPG: only the 8x8 blocks under the logo change. PNG: no quality loss. HEIC: only the tiles under the logo are compressed again. A HEIC without tiles is one large tile.
- The colors of the logo are converted to the color profile of the photo.

Not supported, with a message for each photo: PNG with 16 bits per color, animated PNG, CMYK and RGB JPEG, HEIC with more than 8 bits or transparent parts, and rare HEIC layouts.

## Work on a job

Select a job in the [launcher](../launcher/README.md) and open the tool. Only photos with a current Final Check approval qualify. The tool lists skipped photos and checks approval again before publication. It uses the covered copy of each approved photo, or the current file if there is no covered copy. Copies go in the `watermarked` folder of the job. Do this step last: a copy does not change when you cover or correct the photo later.

## Files

- Last logo and settings: `%LOCALAPPDATA%\PrivateMediaTools\watermark` on Windows, `~/.local/share/PrivateMediaTools/watermark` on other systems
- [Decisions](docs/decision-log.md)

pillow-heif contains the x265 HEVC encoder (GPL). jpeglib is MPL-2.0.

## Test

```bash
python -W ignore -m unittest discover -s tests
node tests/watermark.e2e.cjs
```

The second test needs Node.js and Playwright with Chromium. Set `PYTHON` to the Python with the packages.

In a job, a repeat save can use a numbered name. Use the record in job.json to identify the current output. Interrupted saves can leave extra copies.
