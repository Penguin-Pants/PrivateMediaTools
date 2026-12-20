# Bulk Speed Pixelator

Pixelate faces in a folder of photos, fast. One file (`index.html`), no dependencies, no build step. Chrome and Edge only.

## Use
1. Open `index.html` in Chrome or Edge. If the folder picker is blocked, run `python -m http.server` in this folder and open `http://localhost:8000/index.html`.
2. Click **Open folder** and allow edit access. The tool lists `.jpg`, `.jpeg` and `.png` files (subfolders are ignored).
3. Drag a box over each face. Press **Right Arrow** to save over the original and go to the next photo. A photo with no boxes is skipped and not written.

**Warning:** saving overwrites the original file. Keep a backup.

**Metadata:** saved JPEGs keep the date taken (EXIF date and time zone fields). All other EXIF data is removed, including GPS location and the embedded thumbnail. PNG files keep no metadata.

## Keep file dates (Windows)
The browser saves through a temporary file that replaces the original. Windows then shows a new **Date created** and **Date modified**. No browser can set file dates, so use `keep_dates.py` (Python 3, no installs):

1. Before you pixelate, run:
   ```bash
   python keep_dates.py "C:\Photos\Party"
   ```
2. Pixelate the folder in the browser.
3. Press Enter in the terminal. The script puts back both dates and deletes its `.pixelator-dates.json` file.

You can also run `python keep_dates.py save <folder>` and `python keep_dates.py restore <folder>` as separate steps. On macOS and Linux only the modified date is restored.

| Key | Action |
| --- | --- |
| Drag | Add a box |
| Ctrl+Z | Undo the last box |
| Esc | Clear all boxes on this photo |
| Up or `]` / Down or `[` | Bigger / smaller blocks (last box and new boxes) |
| E | Ellipse or rectangle for new boxes |
| Right Arrow | Save (if boxes) and next |
| Left Arrow | Previous photo (nothing is written) |

## Test
```bash
node tests/pixelator.e2e.cjs
```
```bash
python3 -m unittest tests.test_keep_dates
```
Needs Node, Python 3 and Playwright with Chromium. The test makes 5 synthetic photos (one with EXIF rotation) in the browser's private file system.

## Repository template

This repository started from a technology-neutral template for solo and AI-assisted development.

### Start a new project
1. Use GitHub's **Use this template** option after the owner enables Template repository in Settings > General.
2. Complete AGENTS.md and docs/project-context.md; assign a tier with the owner.
3. Select the relevant documentation skeletons under docs/templates and copy them into docs when needed.
4. Configure the actual stack, validation commands and CI. Do not install tooling or select a license by default.
5. Apply the ruleset using the instructions in .github/rulesets/README.md.

## Standards
AGENTS.md is the common instruction entry point; CLAUDE.md imports it. Universal instructions live in .agents/shared/instructions.md; the project-owned AGENTS.md directs both agents to that file. Detailed conventions and project tiers are under .agents. The tier definitions are proposed until confirmed. The template does not automatically modify repository settings or synchronize existing repositories.

## Maintenance
Update shared standards in this repository first, then propose changes in downstream repositories. Preserve project-specific content. Never publish private configuration or credentials.

## Agent skills

23 shared skills are installed for Codex and Claude Code. Edit canonical files under `.agents/skills/`, run `python scripts/sync-skills.py`, then `python scripts/validate-skills.py`. See `.agents/skills/README.md` and `docs/skill-evaluations.md`. Behavioral evaluations are defined but not yet executed.

The canonical ownership manifest lists registered shared files, including the skill evaluation definitions. Other files are project-owned. The historical docs/skill-evaluations.json is retained; it is no longer the shared validator input.
