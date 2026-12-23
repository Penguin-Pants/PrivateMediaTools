# Agent instructions

Project name: Media Sorter
Project tier: unassigned
Status: first version

## Required shared instructions

Before any work, read and follow `../.agents/shared/instructions.md`. If the file is absent, stop before modifying the repository and report the missing standards. Read `../docs/project-context.md` for local project context. Project-specific rules below and in applicable nested instruction files are additive; do not weaken the shared authorization, safety or security requirements.

@../.agents/shared/instructions.md

## Project-specific instructions

Add project constraints, architecture, commands and decisions here. This entry point remains project-owned after creation.

- The tool never changes, moves or deletes a photo or video. "Copy kept files" only adds files to `kept/`.
- `jobfile.py`, `jobs.py`, `dates.py`, `dialogs.py` and `design/` are copies. Change the source, then run `python3 ../scripts/sync-design.py`.
- `analysis.py` has the video dates, the sharpness and the groups. `sources.py` has the files and the saved choices.
- Use synthetic pictures only in tests and screenshots.
- Record product decisions in docs/decision-log.md.
