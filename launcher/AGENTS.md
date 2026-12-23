# Agent instructions

Project name: Private Media Tools launcher
Project tier: unassigned
Status: first version

## Required shared instructions

Before any work, read and follow `../.agents/shared/instructions.md`. If the file is absent, stop before modifying the repository and report the missing standards. Read `../docs/project-context.md` for local project context. Project-specific rules below and in applicable nested instruction files are additive; do not weaken the shared authorization, safety or security requirements.

@../.agents/shared/instructions.md

## Project-specific instructions

Add project constraints, architecture, commands and decisions here. This entry point remains project-owned after creation.

- `../docs/job-format.md` is the contract for all tools. Change the format and `../job-format/` together, then run `python3 ../scripts/sync-design.py`. Do not edit `jobfile.py` or `dates.py` here. Raise `version` for a change that breaks a tool.
- Use the Python standard library only. Keep Python 3.10 compatibility.
- Never write to source files or to `originals/` of a job.
- Record product decisions in docs/decision-log.md.
