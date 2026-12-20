# Bulk Speed Pixelator

Pixelate faces in a folder of photos, fast. A small Python program runs on your computer and opens the tool in your browser. JPEG, PNG and HEIC photos.

## Install once
1. Install Python 3.10 or newer from python.org. Keep "tcl/tk and IDLE" checked.
2. Open a terminal in this folder and run:

```bash
python -m pip install -r requirements.txt
```

## Start
Double-click `bulk-speed-pixelator.pyw`. Your browser opens the tool. Click **Open folder** and choose a photo folder.

Drag a box over each face. Press **Right Arrow** to save a copy and go to the next photo. A photo with no boxes is skipped. The program stops by itself 5 minutes after you close the browser tab.

| Key | Action |
| --- | --- |
| Drag | Add a box |
| Ctrl+Z | Undo the last box |
| Esc | Clear all boxes on this photo |
| Up or `]` / Down or `[` | Bigger / smaller blocks (last box and new boxes) |
| E | Ellipse or rectangle for new boxes |
| Right Arrow | Save a copy (if boxes) and next |
| Left Arrow | Previous photo (nothing is written) |

## Rules
- The tool lists `.jpg`, `.jpeg`, `.png`, `.heic` and `.heif` files in the folder. Subfolders are ignored.
- Edited photos go to a `pixelated` subfolder with the same file name and format. Originals are never changed. Skipped photos are not copied.
- Only the pixels under the boxes change. JPEG copies re-encode only the 8x8 blocks under a box, with the original quality settings. PNG copies are lossless. HEIC copies are lossless, so they are about twice the size of the original.
- Copies keep all metadata. Their Date created and Date modified are set to the photo's Date taken. A photo without Date taken keeps the original's file dates.
- Copies keep GPS location and all other metadata. Anyone who gets a copy can see where it was taken.
- Previews that could show the face are replaced or removed: the EXIF thumbnail is pixelated, and previews in camera maker notes, XMP, Photoshop data and JFIF headers are blanked.
- HDR gain maps and depth maps are not copied, because they show faces. Copies show as normal (SDR) photos.
- Palette or 16-bit PNG, animated PNG, CMYK JPEG and HEIC over 8 bits are refused with a message. No copy is written.

## Licenses
pillow-heif bundles the x265 HEVC encoder (GPL). jpeglib is MPL-2.0. This tool is for personal use.

## Test
```bash
python -m unittest tests.test_pixelator_server
```
```bash
node tests/pixelator.e2e.cjs
```
The end-to-end test needs Node and Playwright with Chromium. It uses `.venv/bin/python`; set `PYTHON` to use another Python with the packages installed.
