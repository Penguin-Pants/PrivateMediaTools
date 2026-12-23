# Agent instructions

Project name: Final Check
Project tier: unassigned
Status: first version

## Required shared instructions

Before any work, read and follow `../.agents/shared/instructions.md`. If the file is absent, stop before modifying the repository and report the missing standards. Read `../docs/project-context.md` for local project context. Project-specific rules below and in applicable nested instruction files are additive; do not weaken the shared authorization, safety or security requirements.

@../.agents/shared/instructions.md

## Project-specific instructions

Add project constraints, architecture, commands and decisions here. This entry point remains project-owned after creation.

- The start point is `final-check.pyw`. `final_check_server.py` is the local server, `store.py` has the files, results and decisions, `reader.py` reads photos and videos and `finder.py` finds faces. The page is `final-check.html`.
- Never write to a photo or a video. In a job, change only `status`, `boxes` and `check` in `job.json` (`../docs/job-format.md`).
- Never show a clean result as proof that no face is visible. Do not use the success color or the word "safe" for it.
- Do not commit photos of real people. The tests use drawn faces.
- `jobfile.py`, `dialogs.py` and `design/` are copies. Change the source, then run `python3 ../scripts/sync-design.py`.
- Record product decisions in docs/decision-log.md.
