# Agent instructions

Project name: Red Light Corrector
Project tier: unassigned
Status: development

## Required shared instructions

Before any work, read and follow `../.agents/shared/instructions.md`. If the file is absent, stop before modifying the repository and report the missing standards. Read `../docs/project-context.md` for local project context. Project-specific rules below and in applicable nested instruction files are additive; do not weaken the shared authorization, safety or security requirements.

@../.agents/shared/instructions.md

## Project-specific instructions

- The photo page is `index.html` with `src/`. The video page is `video.html` with `video/`. `launch.mjs` starts the local server of both.
- After a change, run `node packaging/build.mjs`. The tests and the launcher use the build in `dist/`. Do not commit `dist/`.
- `video/jobfile.mjs`, `video/savefolder.mjs` and `design/` are copies. Change the source, then run `python3 ../scripts/sync-design.py`.

## Review and testing

Follow the shared authorisation, scope and two-pass review rules in `../.agents/shared/instructions.md`.
Prove a failure with an assertion before fixing it. Test each public function and error branch.
Test each feature end to end with synthetic inputs. Assert behaviour and verify that the tests detect regressions.
