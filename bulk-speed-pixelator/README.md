# Bulk Speed Pixelator

Pixelate faces in a folder of photos, fast. A small Python program runs on your computer and opens the tool in your browser. JPEG, PNG and HEIC photos.

## Install once
1. Install Python 3.11 to 3.14 from python.org. Keep "tcl/tk and IDLE" checked.
2. Open a terminal in this folder and run:

```bash
python -m pip install -r requirements.txt
```

If you installed an earlier version, rerun the install command to add LiteRT. The face model ships in the `models` folder. Keep it with the program. Once installed, the app runs offline.

## Start
Double-click `bulk-speed-pixelator.pyw`. Your browser opens the tool. Click **Open folder** and choose a photo folder.

**No face is covered at the start.** The tool finds the faces and draws a thin green outline around each one. Click a face to cover it. Right-click it to uncover it.

**Find faces on this computer and outline them** is on by default. Uncheck it before opening the folder to draw every box yourself. The app checks the current photo and prepares just the next one in the background. Photos and face positions stay on your computer.

**Check every photo.** The app also looks for small and distant faces. Detection can still miss faces, especially very small, covered or side-facing ones. Drag over a missed face to cover it. Press **Right Arrow** to save a copy with the boxes on screen and go to the next photo. A photo with no boxes is skipped, also if it has outlined faces. The program stops by itself 5 minutes after you close the browser tab.

| Key | Action |
| --- | --- |
| Click an outlined face | Cover it |
| Drag | Add a box |
| Drag inside a box | Move it |
| Drag a corner | Resize the box |
| Right-click a box | Remove it. The outline of the face comes back. |
| K over a face | Cover it and remember the person |
| 1 to 9 over a face | Cover it as that person |
| Ctrl+Z | Undo the last box |
| Esc | Clear all boxes on this photo |
| Up or `]` / Down or `[` | Bigger / smaller blocks (last box and new boxes) |
| E | Ellipse or rectangle for new boxes |
| Right Arrow | Save a copy (if boxes) and next |
| Left Arrow | Previous photo (nothing is written) |

## Stop and continue
The tool saves your boxes after each change. Close the browser at any time. When you open the same folder again, the tool continues at the first photo that is not finished, with your boxes.

Saved boxes show where faces are, so they stay on this computer and never go next to your photos:

| You opened | Boxes are in |
| --- | --- |
| A folder | `%LOCALAPPDATA%\PrivateMediaTools\photo-boxes` on Windows, `~/.local/share/PrivateMediaTools/photo-boxes` on other systems |
| A job | `job.json` in the job folder |

The files hold the folder path, the file names, the box positions and which photos are finished. They hold no picture data. Delete the `photo-boxes` folder to remove them. If you move or rename the photo folder, or change a photo, the tool does not find its old boxes.

## Work on a job
Start the tool from a job in the launcher (`../launcher`). It opens the photos of the job at once. Copies go to the `covered` folder of the job, and `job.json` records the result:

- Right Arrow with boxes: the photo is **covered**.
- Right Arrow without boxes: the photo is **clear**. You checked it and no face needs a cover.
- You change the boxes after a save: the photo is **new** until you press Right Arrow again.
- The copy could not be made: the photo stays **new**, and the last screen names it.
- Final Check sent the photo back: your boxes stay, and the visible faces that it found have an outline too. Click the ones to cover.

If you choose a job folder with **Open folder**, the tool opens it as a job too.

## People to cover
The tool can point out the same person in the next photos. It never covers a face by itself.

1. Point at a face and press **K**. The face is covered and the tool remembers the person (**Person 1**).
2. In the next photos, an outlined face that looks like Person 1 gets the label **Person 1? Click to cover**. Click it or press **K** over it.
3. Press **1** to **9** over a face to cover it as that person. This also adds an example, up to 5. Use it when the tool did not give the face a label.
4. Use **×** next to a person to remove the person. Use **Delete face data** to remove everyone. Your boxes stay.

A click covers a face and stores no face data. Only **K** and **1** to **9** do.

The tool gives no label to a face under 48 pixels wide and to a face that it cannot see clearly. In poor light, with blur or with a partly covered face, it often finds nothing. Different people who look alike get a wrong label now and then. So a face without a label can still be a person that you want to cover. Look at each photo.

Face data is a list of 128 numbers for each example, not a picture. In a job it is the file `people.json` in the job folder and goes with the job. For a plain folder it stays in memory and is gone when you close the program or open another folder.

## Rules
- Going back preserves your boxes. The tool never adds or removes a box by itself. Boxes from an earlier version stay as you saved them.
- If the detector is unavailable, you can still draw boxes manually.
- The tool lists `.jpg`, `.jpeg`, `.png`, `.heic` and `.heif` files in the folder. Subfolders are ignored.
- Edited photos go to a `pixelated` subfolder (`covered` in a job) in the original format. Repeat job exports can use numbered names. Originals are never changed. Skipped photos are not copied.
- JPEG copies re-encode only the 8x8 blocks under a box, with the original quality settings. PNG copies are lossless.
- On supported HEIC grids the tool re-encodes only tiles touched by a box. Untouched tiles keep their original compressed bytes. Pixels elsewhere in an edited tile can change slightly. For single-image HEICs and unsupported layouts the tool re-encodes the full image. It aims for a similar file size. Exact sizes vary.
- Copies keep EXIF including Date taken and GPS location. Anyone who gets a copy can see where it was taken. HEIC orientation is normalized for upright display.
- Date modified uses Date taken. Windows and macOS also set Date created. Linux cannot set creation time. If Date taken is missing the tool uses the original file dates where supported.
- Previews that could show the face are replaced or removed: the EXIF thumbnail is pixelated, and previews in camera maker notes, XMP, Photoshop data and JFIF headers are blanked. A thumbnail of the movie in a frame from Frame Extractor is blanked too.
- HDR gain maps and depth maps are not copied, because they show faces. Copies show as normal (SDR) photos.
- Palette or 16-bit PNG, animated PNG, CMYK JPEG and HEIC over 8 bits are refused with a message. No copy is written.

## Licenses
The bundled MediaPipe full-range face detection model ships with its [license](models/LICENSE). The people to cover use YuNet ([MIT](models/YuNet-LICENSE)) and SFace ([Apache 2.0](models/SFace-LICENSE)). See [model details](models/README.md).

pillow-heif bundles the x265 HEVC encoder (GPL). jpeglib is MPL-2.0. This tool is for personal use.

## Test
```bash
python -m unittest tests.test_pixelator_server tests.test_people
```
```bash
node tests/pixelator.e2e.cjs
node tests/resume.e2e.cjs
node tests/people.e2e.cjs
```
The end-to-end tests need Node and Playwright with Chromium. They use `.venv/bin/python`; set `PYTHON` to use another Python with the packages installed.

### Job working copies

For a WebP frame or high bit depth or transparent HEIC, you can make a local 8-bit PNG before editing. This keeps transparency but can lose colour and HDR detail. The copy has no source metadata. The original item remains in the job, deselected. Review the PNG separately. Cancel skips the item in this session.
