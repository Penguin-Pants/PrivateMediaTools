# Agent instructions

Project name: Bulk Speed Pixelator
Project tier: unassigned
Status: first working version

## Required shared instructions

Before any work, read and follow `../.agents/shared/instructions.md`. If the file is absent, stop before modifying the repository and report the missing standards. Read `docs/project-context.md` for local project context. Project-specific rules below and in applicable nested instruction files are additive; do not weaken the shared authorization, safety or security requirements.

@../.agents/shared/instructions.md

## Project-specific instructions

Add project constraints, architecture, commands and decisions here or in docs/project-context.md. This entry point remains project-owned after creation.

- The application file is always named `bulk-speed-pixelator-index.html`. Never rename it to `index.html` or create an `index.html`.
- Start point is bulk-speed-pixelator.pyw. Server code is pixelator_server.py. Copies change only the pixels under the boxes and the EXIF thumbnail. Record product decisions in docs/decision-log.md.
