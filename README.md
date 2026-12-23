# Private Media Tools

Tools for editing self-made adult content on your computer that are 100% local and do not use cloud services or any cloud AI services. No data leaves your machine. 

## Start

Double-click `launcher/Private Media Tools.pyw`. The [launcher](launcher/README.md) makes job folders and opens the tools. It needs Python 3.11 to 3.14. Some tools use packages that do not support other versions.

## Tools

| Folder | Purpose | Start |
| --- | --- | --- |
| [sorter](sorter/README.md) | Keep or reject photos and videos, with similar photos together | Open `media-sorter.pyw` |
| [local-video-pixelator](local-video-pixelator/README.md) | Find, review and pixelate faces in MP4 and MOV videos | Windows app or `python app.py` |
| [bulk-speed-pixelator](bulk-speed-pixelator/README.md) | Pixelate faces in a folder of photos | Open `bulk-speed-pixelator.pyw` |
| [frame-extractor](frame-extractor/README.md) | Extract still frames from a video | Open `index.html` |
| [bgremover](bgremover/README.md) | Remove the background from an image | Open `Start BGremover.cmd` or run `npm start` |
| [red-light-corrector](red-light-corrector/README.md) | Correct photos and videos taken under red light | Build, then open the packaged `index.html` |
| [final-check](final-check/README.md) | Look for visible faces in finished photos and videos | Open `final-check.pyw` |
| [batch-watermark](batch-watermark/README.md) | Add a logo to a folder of photos | Open `batch-watermark.pyw` |

Each tool also works without the launcher. Run its commands from its own folder. The README in each folder gives the setup, use and network details.

## Repository layout

- One folder for each tool. The folder holds the code, tests and documents of that tool.
- `launcher/`: the start page and New job. The [job folder format](docs/job-format.md) is the contract between the tools.
- `design/`: the shared [dark theme, fonts and logo](design/README.md).
- `.github/workflows/`: one workflow for each tool that has CI. It runs when files of that tool change, except for documents. The tests of the tools run on Windows only. They run in the pull request, not again after the merge.
- `.agents/`, `.claude/`, `scripts/` and `docs/`: shared agent standards, skills and templates.

## History

The tools came from separate repositories, with their full commit history. Pull request numbers in older commit messages refer to the source repositories.

| Folder | Source |
| --- | --- |
| `local-video-pixelator` | [Local-Video-Pixelator](https://github.com/Penguin-Pants/Local-Video-Pixelator) |
| `bulk-speed-pixelator` | [bulk-speed-pixelator](https://github.com/Penguin-Pants/bulk-speed-pixelator) |
| `frame-extractor` | [Single_HTML_Frame_Extractor](https://github.com/Penguin-Pants/Single_HTML_Frame_Extractor) |
| `bgremover` | [BGremover](https://github.com/Penguin-Pants/BGremover) |
| `red-light-corrector` | [Red-Light-Corrector](https://github.com/Penguin-Pants/Red-Light-Corrector) |

To see history from before the move, use the source commit in the import commit. For example, run `git log <source commit> -- app.py`.
