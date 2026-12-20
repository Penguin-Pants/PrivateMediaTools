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
- Copies keep all metadata and the original Date created and Date modified.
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
