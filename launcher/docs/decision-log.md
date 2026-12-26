# Decision log

| ID | Date | Decision | Reason |
| --- | --- | --- | --- |
| L-001 | 2026-12-22 | Five tools, one launcher and shared job folders (option C). Approved by the owner. | It removes manual file moves and keeps each screen simple. |
| L-002 | 2026-12-22 | No Live Photo pairs. | The owner does not use Live Photos. |
| L-003 | 2026-12-22 | Python standard library only. The start file is a `.pyw` file. | The photo tool already needs Python. No packages to install. |
| L-004 | 2026-12-22 | No portable Windows build yet. | The build must include the tools too. Decide after the tools open jobs. |
| L-005 | 2026-12-22 | Unsupported files are listed and not copied. | No tool can open them. The source stays complete. |
| L-006 | 2026-12-22 | Each item names its `current` file. Tools do not search folders. | A corrected file replaces the original as input without a guess. |
| L-007 | 2026-12-22 | Video face tracks stay in Local Video Pixelator. `job.json` holds photo boxes only. | Tracks have a box for each frame and would make the file very large. |
| L-008 | 2026-12-22 | Jobs go in the user folder by default, not in Documents or Pictures. | OneDrive often synchronizes those two folders. |
| L-009 | 2026-12-22 | The page never sends a path. Dialogs on this computer choose files. | A bad page cannot make the launcher read or open other paths. |
| L-010 | 2026-12-22 | The page is always dark. There is no light theme. | The owner uses dark mode only. One theme needs fewer tests. |
| L-011 | 2026-12-22 | Colors, fonts and the logo are in `design/` at the repository root. | All tools must get the same look from one place. |
| L-012 | 2026-12-22 | If the logo file is missing, the page shows the name as text. | The launcher must also work without the image. |
| L-013 | 2026-12-22 | The user selects the job once in the launcher. The newest job is the default. | Each tool then opens the correct files with one click. |
| L-014 | 2026-12-22 | A tool gets the job from an environment variable, or from a local request if it uses a fixed address. The page never gets the path to open. | A tool that already runs cannot get a new variable. A bad page cannot open a folder. |
| L-015 | 2026-12-22 | The launcher serves Frame Extractor for a job. From disk the tool works as before, with no requests. | A page from disk cannot save in a folder or set a file date. |
| L-016 | 2026-12-22 | Red light photos always open through the local program of the tool. FFmpeg is needed for videos only. | A page from disk cannot open a job or set file dates. |
| L-017 | 2026-12-22 | A second red light correction starts from the first input and replaces the first result. | The picture is not corrected twice and no old files stay. |
| L-018 | 2026-12-22 | The job code has one source in `job-format/` and an exact copy in each tool. | One tested version, and each tool still works alone. |
| L-019 | 2026-12-22 | A checked video without faces gets the status `clear` and no copy. | The photo tool does the same. The file in the job stays the one to share. |
| L-020 | 2026-12-22 | Final Check is a separate tool. It opens finished photos and videos of a job. | The owner approved the plan. A face check must not depend on the tool that covered the faces. |
| L-021 | 2026-12-22 | Media Sorter is the first tool in the list. It also opens a job in which every file is rejected. | Sorting comes first. The user must be able to change a choice. |
| L-022 | 2026-12-23 | Each tool that the launcher opened shows **Back to launcher** on every screen. The link opens in the same tab. | The owner asked for it. There was no way back from a tool. |
| L-023 | 2026-12-23 | The launcher stays for 24 hours after it opened a tool. | The link must also work if the launcher tab was closed. |
| L-024 | 2026-12-23 | The launcher also serves Frame Extractor without a job. This replaces a part of L-015. The page from disk did not change. | The page opens in the same way each time and has the link. |
| L-025 | 2026-12-23 | **No job. I choose files in the tool.** is always the default. A new job and the job of the last tool are not selected. This replaces a part of L-013. | The owner asked for it. A tool gets a job only if the user selects one. |
| L-026 | 2026-12-23 | The launcher follows each tool that it starts and shows an error below the name of the tool. The output of a tool goes to a temporary file that Windows deletes when the tool ends. | A tool crashed and the launcher still said that it was starting. A file also works after the launcher closed, a pipe does not. |
| L-027 | 2026-12-23 | A Python tool prints the address of its page before it opens the page. The launcher uses this line as the sign that the tool works. | All these tools already print it, so they need no new code. |

Startup checks local files only. Install dependencies explicitly before opening a job so an update cannot initiate downloads during editing.
