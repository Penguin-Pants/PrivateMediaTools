# Agent instructions

Project name: Private Media Tools
Project tier: unassigned
Status: development

## Required shared instructions

Before any work, read and follow `.agents/shared/instructions.md`. If the file is absent, stop before modifying the repository and report the missing standards. Read `docs/project-context.md` for local project context. Project-specific rules below and in applicable nested instruction files are additive; do not weaken the shared authorization, safety or security requirements.

@.agents/shared/instructions.md

## Project-specific instructions

Add project constraints, architecture, commands and decisions here or in docs/project-context.md. This entry point remains project-owned after creation.

- Each tool has its own folder. Read the `AGENTS.md` or `agents.md` in that folder before you change the tool, and run its commands from that folder.
- Keep the shared standards, skills and workflows at the repository root only. Do not copy them into a tool folder.
- GitHub runs only the workflows in the root `.github/workflows/`. Give each tool its own workflow with a path filter.
