# Agent instructions

Project name: Batch Watermark
Project tier: unassigned
Status: first version

## Required shared instructions

Before any work, read and follow `../.agents/shared/instructions.md`. If the file is absent, stop before modifying the repository and report the missing standards. Read `README.md` and `../docs/project-context.md` for project context. Project-specific rules below and in applicable nested instruction files are additive; do not weaken the shared authorization, safety or security requirements.

@../.agents/shared/instructions.md

## Project-specific instructions

Add project constraints, architecture, commands and decisions here. This entry point remains project-owned after creation.

- Start point is batch-watermark.pyw. The server is watermark_server.py, folders and jobs are in batch.py, and one photo is in watermark.py.
- Never write to a source photo. A copy changes only the pixels under the logo and the small previews. All other metadata stays.
- `place()` in watermark.py and in the page are the same rule. Change both.
- Do not edit `jobfile.py`, `dates.py`, `dialogs.py` or `design/` here. They are copies. See `../scripts/sync-design.py`.
- No network access. The page rasterizes SVG logos, so no SVG package is necessary.
- Record product decisions in docs/decision-log.md.
