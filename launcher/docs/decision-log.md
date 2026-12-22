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
