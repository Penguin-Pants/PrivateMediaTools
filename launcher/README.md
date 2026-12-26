# Private Media Tools launcher

One page that makes job folders and opens the tools. It runs on your computer only. It has no network access of its own.

![Launcher with one synthetic job](docs/launcher.png)

## Start

1. Install Python 3.11 to 3.14 from python.org. Keep "tcl/tk and IDLE" checked. The launcher needs no other packages, but it starts the tools with the same Python, and their packages need these versions.
2. Double-click `Private Media Tools.pyw`. The page opens in Chrome or Edge.

The launcher stops 5 minutes after you close the page. If you opened a tool, it stays ready for 24 hours, so that the link back to it works. It never stops during a copy.

## New job

1. Enter a name. Click **Add folder** or **Add files**. Subfolders are included.
2. Open the list of files that are not in the job. The launcher shows why it cannot use each one.
3. Click **Create job**.

The launcher copies each photo and video, reads the copy again and compares it with the source (SHA-256). It keeps the file dates. Your files stay where they are and do not change.

- Supported: JPG, JPEG, PNG, HEIC, HEIF, MP4 and MOV.
- Two files with the same name are both copied. The second one gets a number.
- If a file cannot be copied, the job shows it. The other files are still copied.
- **Cancel** is available until the final job record starts saving. An accepted cancellation deletes the new job folder. Your files stay. If a copy cannot be deleted, the page shows the folder.
- The check can read from the memory of the computer, not from the disk. It finds copy errors, but not each disk error.

Jobs go in `Private Media Jobs` in your user folder. Use **Change folder** for a larger drive. Do not use a folder that a cloud service synchronizes.

## Tools

| Tool | What you need |
| --- | --- |
| Media Sorter | Its [Python packages](../sorter/README.md). They are part of the packages for Bulk Speed Pixelator. |
| Local Video Pixelator | Click **Choose program** once and select `Local Video Pixelator.exe`. An older download ignores the job. Get a new one. A source setup in `.venv` also works. |
| Bulk Speed Pixelator | Its [Python packages](../bulk-speed-pixelator/README.md) |
| Red Light Corrector | Node.js 22 or later. Run `node packaging/build.mjs` in the tool folder before first use and after updates. For offline setup pass the local pinned libheif archive as the last argument. Videos also need [FFmpeg](../red-light-corrector/docs/user-guide.md#correct-videos). |
| Frame Extractor | Nothing |
| Final Check | Its [Python packages](../final-check/README.md) |
| BGremover | Node.js 20.15 or later. Complete [BGremover setup](../bgremover/README.md#setup) before opening a job. Setup shows verified sizes. |
| Batch Watermark | Its [Python packages](../batch-watermark/README.md) |

Each tool shows **Back to launcher** on every screen. The launcher opens in the same tab with **No job** selected. Select the job again to continue with it. The browser asks first if you can lose work. A tool that you start without the launcher does not show the link.

BGremover and Red Light Corrector open a second window. Close it to stop the tool.

**Files for the tools** always starts with **No job. I choose files in the tool.** To work on a job, select the job there. The choice stays until you open or reload the launcher page. Then open the tools in this order:

1. **Media Sorter**, to keep or reject each file. The other tools skip the rejected files. Nothing is deleted.
2. **Red Light Corrector**, if the light was red. Check only the files that need it.
3. **Frame Extractor**, to make photos from a video. **BGremover**, to make cutouts.
4. **Bulk Speed Pixelator** for the photos and **Local Video Pixelator** for the videos.
5. **Final Check**, to look for faces that are still visible. Approve each file or send it back to step 4.
6. **Batch Watermark**, to add your logo. Do this last. It uses the covered copy of a photo if there is one.

Each tool opens the newest version of each file. Corrected files, frames and cutouts go in the `edited` folder of the job. Files with covered faces go in `covered`. Copies with a logo go in `watermarked`. The files in `originals` never change. The job list shows how many files are checked for faces and how many you approved.

If you correct a file again, its covered copy is deleted, because it shows the old picture. Cover it again.

To use a tool without a job, keep **No job** selected. Do not open files in the `originals` folder of a job this way.

## If a tool does not open

The launcher watches each tool that it starts. If a tool stops before its page opens, or stops later with an error, the launcher shows the error below the name of the tool. Open **Show the full error** to see all of it. If there is no page after 30 seconds, the launcher says that too.

BGremover and Red Light Corrector show the full error in their own window. `Local Video Pixelator.exe` shows its errors in a message, and the launcher cannot see if its page opened.

## Limits

- Copy files from the phone to the computer first. The folder dialog does not show a phone that is connected by USB.
- An import that stopped cannot continue. Create the job again with a new name.

## Files

- [Job folder format](../docs/job-format.md): the rules for all tools
- [Decisions](docs/decision-log.md)
- [Shared design](../design/README.md): the dark theme, the fonts and the logo. Keep the `design` folder next to the `launcher` folder.
- Settings: `%LOCALAPPDATA%\PrivateMediaTools\settings.json`

## Test

```text
python -m unittest discover -s tests -v
node tests/launcher.e2e.cjs
node tests/frames.e2e.cjs
node tests/back.e2e.cjs
```

The last three tests need Node.js and Playwright with Chromium. `frames.e2e.cjs` also needs FFmpeg.

Use local drives for jobs. The launcher checks the configured and resolved drive and warns about possible sync folders. These checks cannot identify every sync client. Check the folder before importing.
