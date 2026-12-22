# Plan 05: Cloud environments and setup scripts

## Goal
Cloud sessions start with the tools each repo needs. No task waits for "run this on your own machine".

## Why
- The "PKK Agitation domestic-only rule" session is blocked: "run `make print` on a machine with xelatex and DejaVu fonts".
- All work uses one "Default" environment with no repo-specific setup. Each session reinstalls dependencies.

## Concepts to learn
- **Environment:** Saved settings for cloud sessions: network hosts, variables and a setup script.
- **Setup script:** Runs once when a container starts. It installs tools before Claude begins.

## Steps
1. **Claude:** In a session on HandfullOfBandits, find what `make print` needs (`Makefile`, `docs/printdata.py`).
2. **Claude:** Install those tools in the session (likely `texlive-xetex` and `fonts-dejavu`). Run `make print` and confirm it works.
3. **Claude:** Propose a personal environment named "HandfullOfBandits" with a setup script that has only the commands that worked. You approve the prompt.
4. **Claude:** Finish the blocked task: run `make print` and commit the PDFs and `*.inputs.json` on a new branch from main.
5. **Later:** Repeat for Clawdio (Tauri and Rust) and COIN-wizard (Chrome for UI tests) if their sessions spend time on installs.

## Alternative
Build the PDFs in a GitHub Action with a TeX image. Then no session needs TeX. Choose this if you change rules often.

## Verify
- A fresh session on the new environment runs `make print` with no installs.

## Kickoff prompt
> Implement plan 05 for HandfullOfBandits: make `make print` work in this container, then propose an environment with a setup script, then finish the blocked print task.
