# Final Check

Look for faces that are still visible in your finished photos and videos. A second face detector examines each file and shows every face that it finds. Then you approve the file or send it back. It runs on your computer only.

![Final Check with a synthetic photo](docs/final-check.png)

**A clean result is not proof.** The detector can miss a face, for example a small, dark, turned or partly hidden one. Look at each file before you share it.

## Install once

1. Install Python 3.11 to 3.14 from python.org. Keep "tcl/tk and IDLE" checked.
2. Open a terminal in this folder and run:

```bash
python -m pip install -r requirements.txt
```

The face models are in the `models` folder. After the installation, the tool needs no network.

## Start

Select the job in the [launcher](../launcher/README.md) and open **Final Check**. Without a job, double-click `final-check.pyw` and choose a folder with finished files.

## Check a job

The check starts at once. Photos are first. You can decide about one file while the tool examines the others.

| The list shows | Meaning |
| --- | --- |
| Faces not covered yet | Bulk Speed Pixelator or Local Video Pixelator did not finish this file. |
| 2 visible faces | The detector found two faces with no mosaic. People who may stay visible show here too. |
| No visible face found | The detector found nothing. Look at the file yourself. |
| Approved, Sent back | Your decision |

| Key | Action |
| --- | --- |
| `A` | Approve the file |
| `S` | Send the file back |
| `U` | Undo the last decision |
| `F` or a click on the picture | Full size |
| Up, Down | Previous or next file |

- **Send back, photo:** your boxes stay, and no new face is covered. Open Bulk Speed Pixelator from the launcher. Each visible face has an outline there. Click the faces to cover and save the photo again. First mark a wrong find with **Not a face**. Final Check then sends no outline for it.
- **Send back, video:** the page keeps the times of the faces. Open Local Video Pixelator from the launcher, cover the faces at these times and export again.
- After a new export, the tool examines the file again.
- **Covered faces that still look like a face:** the detector sees a face under the blocks. Use larger blocks for a stronger cover.

If an approved file changes, the tool examines it again and you must approve it again. An approved file stays where it is, in the `covered` folder of the job. If no face needed a cover, it is the file that the job already had.

## Limits

- Videos: the tool checks five pictures of each second. A face that shows for less than 0.2 seconds can be missed. **Check every picture** finds more, but it is slow. For an approved video, you must approve again after it.
- The tool uses the CPU. A 4K video at 60 pictures per second took about 2.5 times its length on a test computer with 4 cores.
- Do not export a video again while Final Check examines it. Windows can block the new file.
- HDR videos look pale in the pictures. The file does not change.
- If the browser cannot play a video, use the slider.
- Without a job, the tool shows results only. It does not save them.

## How the check works

- [CenterFace](https://github.com/Star-Clouds/CenterFace) finds the faces. Neither face cover tool uses it, so it does not repeat their misses. YuNet runs too. See [the models](models/README.md).
- Each picture is examined at 1920 and at 640 pixels, for small and for very large faces.
- A find counts as covered if the middle of the box shows a mosaic. In doubt, it shows as visible.
- The tool reads the finished files and never changes them. In a job it saves its results and your decisions in [`job.json`](../docs/job-format.md).

## Test

```text
python -m unittest discover -s tests -v
node tests/check.e2e.cjs
```

The second test needs Node.js and Playwright with Chromium. All test files are drawings.

A full scan withdraws the previous approval. If decoding fails or a picture has no timestamp, retry or explicitly return to sampling. The last result shows how many pictures were decoded, examined and skipped.
