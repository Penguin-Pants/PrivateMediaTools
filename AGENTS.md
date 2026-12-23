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
- The user uses the tools on Windows only. Run the tool tests on Windows only. The small repository checks and the build of Local Video Pixelator use Linux because it costs less.
- Run the tests of the changed tool locally first. Then push all commits together, because each push starts the GitHub tests.
- A GitHub test starts only if a file in its path list changed. It is skipped if the same files already passed in the pull request. If a test reads a new file outside its folder, add that file to the path list and to the `passed-` key.
