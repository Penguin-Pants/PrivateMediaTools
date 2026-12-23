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

**Suggest face boxes locally** is on by default. Uncheck it before opening the folder to draw every box yourself. The app checks the current photo and prepares just the next one in the background. Photos and suggestions stay on your computer.

**Check every photo.** The app also looks for small and distant faces. Detection can still miss faces, especially very small, covered or side-facing ones. It can also suggest extra boxes. Draw missing boxes and remove any mistakes. Press **Right Arrow** to accept the boxes on screen, save a copy and go to the next photo. A photo with no boxes is skipped. The program stops by itself 5 minutes after you close the browser tab.

| Key | Action |
| --- | --- |
| Drag on empty space | Add a box |
| Drag inside a box | Move it |
| Drag a corner | Resize the box |
| Right-click a box | Remove it |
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

If you choose a job folder with **Open folder**, the tool opens it as a job too.

## Visible people
Every face stays covered. You can show the people that you choose, for example the family in a party photo. The tool only suggests. You show each face.

1. Point at a face box and press **K**. The face is shown and the tool marks it as a visible person (**Person 1**).
2. In the next photos, a box that looks like Person 1 gets the label **Person 1? Press K to show**. The box stays a mosaic until you press **K** over it.
3. Press **1** to **9** over a box to show it as that person. This also adds an example, up to 5. Use it when the tool did not suggest the face.
4. Press **K** over the dashed green outline of a shown face to cover it again.
5. Use **×** next to a person to remove the person. Use **Delete face data** to remove everyone.

The tool gives no suggestion for a face under 48 pixels wide, for a box with no clear face and for a box with two faces. In poor light, with blur or with a partly covered face, it often finds nothing. Different people who look alike get a wrong suggestion now and then. Look at each face before you press K.

Face data is a list of 128 numbers for each example, not a picture. In a job it is the file `people.json` in the job folder and goes with the job. For a plain folder it stays in memory and is gone when you close the program or open another folder. A copy of a photo shows a face if you pressed K over it. That choice is for this photo only.

## Rules
- Going back preserves edits, including cleared suggestions. If a copy without saved boxes already exists when you open the folder, the app skips suggestions for that photo to avoid overwriting the earlier copy.
- If the detector is unavailable, you can still draw boxes manually.
- The tool lists `.jpg`, `.jpeg`, `.png`, `.heic` and `.heif` files in the folder. Subfolders are ignored.
- Edited photos go to a `pixelated` subfolder (`covered` in a job) with the same file name and format. Originals are never changed. Skipped photos are not copied.
- JPEG copies re-encode only the 8x8 blocks under a box, with the original quality settings. PNG copies are lossless.
- On supported HEIC grids the tool re-encodes only tiles touched by a box. Untouched tiles keep their original compressed bytes. Pixels elsewhere in an edited tile can change slightly. For single-image HEICs and unsupported layouts the tool re-encodes the full image. It aims for a similar file size. Exact sizes vary.
- Copies keep EXIF including Date taken and GPS location. Anyone who gets a copy can see where it was taken. HEIC orientation is normalized for upright display.
- Date modified uses Date taken. Windows and macOS also set Date created. Linux cannot set creation time. If Date taken is missing the tool uses the original file dates where supported.
- Previews that could show the face are replaced or removed: the EXIF thumbnail is pixelated, and previews in camera maker notes, XMP, Photoshop data and JFIF headers are blanked.
- HDR gain maps and depth maps are not copied, because they show faces. Copies show as normal (SDR) photos.
- Palette or 16-bit PNG, animated PNG, CMYK JPEG and HEIC over 8 bits are refused with a message. No copy is written.

## Licenses
The bundled MediaPipe full-range face detection model ships with its [license](models/LICENSE). The visible people use YuNet ([MIT](models/YuNet-LICENSE)) and SFace ([Apache 2.0](models/SFace-LICENSE)). See [model details](models/README.md).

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
