# Private Media Tools launcher

One page that makes job folders and opens the five tools. It runs on your computer only. It has no network access of its own.

![Launcher with one synthetic job](docs/launcher.png)

## Start

1. Install Python 3.10 or newer from python.org. Keep "tcl/tk and IDLE" checked. The launcher needs no other packages.
2. Double-click `Private Media Tools.pyw`. The page opens in Chrome or Edge.

The launcher stops 5 minutes after you close the page. It never stops during a copy.

## New job

1. Enter a name. Click **Add folder** or **Add files**. Subfolders are included.
2. Open the list of files that are not in the job. The launcher shows why it cannot use each one.
3. Click **Create job**.

The launcher copies each photo and video, reads the copy again and compares it with the source (SHA-256). It keeps the file dates. Your files stay where they are and do not change.

- Supported: JPG, JPEG, PNG, HEIC, HEIF, MP4 and MOV.
- Two files with the same name are both copied. The second one gets a number.
- If a file cannot be copied, the job shows it. The other files are still copied.
- **Cancel** deletes the new job folder. Your files stay. If a copy cannot be deleted, the page shows the folder.
- The check can read from the memory of the computer, not from the disk. It finds copy errors, but not each disk error.

Jobs go in `Private Media Jobs` in your user folder. Use **Change folder** for a larger drive. Do not use a folder that a cloud service synchronizes.

## Tools

| Tool | What you need |
| --- | --- |
| Local Video Pixelator | Click **Choose program** once and select `Local Video Pixelator.exe`. A source setup in `.venv` also works. |
| Bulk Speed Pixelator | Its [Python packages](../bulk-speed-pixelator/README.md) |
| Red Light Corrector | Node.js 22 or later. The first start builds the app and needs a network connection. It builds again after an update. Video also needs [FFmpeg](../red-light-corrector/docs/user-guide.md#correct-videos). |
| Frame Extractor | Nothing |
| BGremover | Node.js 20 or later. The first start downloads the model (about 340 MB). On macOS and Linux, run `npm ci` and `npm run setup` in its folder first. |

BGremover and red light video open a second window. Close it to stop the tool.

**The tools do not open jobs yet.** Until they do, choose the files yourself. Bulk Speed Pixelator and Local Video Pixelator make a `pixelated` subfolder next to the files that they open. Do not open files in the `originals` folder of a job with them. Use your source files.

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
```

The second test needs Node.js and Playwright with Chromium.
