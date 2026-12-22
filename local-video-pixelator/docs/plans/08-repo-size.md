# Plan 08: Shrink HandfullOfBandits

## Goal
Stop the repo from growing with generated files. Keep clones fast.

## Why
- The checkout is 124 MB, without history.
- It commits generated output, for example `sim/experiments/runs/dd25-v4b-confirm-43-38/replays.jsonl.gz` (5.7 MB) and UI screenshots (3.3 MB each).
- Git keeps every old version. Each new run adds to every future clone.

## Concepts to learn
- **Source vs build output:** Commit what you write. Regenerate or store elsewhere what a script makes.
- **Release assets and CI artifacts:** Places for large files outside git history.

## Decision (you)
Which experiment results must stay in git for reproducibility? Options:
- **A.** Keep a small summary (JSON or CSV) in git. Move full replays to Release assets.
- **B.** Keep everything in git (no change).
- **C.** Move large binary files to Git LFS. Note: LFS has a free storage limit.

## Steps (Claude, option A)
1. Measure the biggest files and folders in history (`git rev-list --objects --all` with sizes).
2. Find which tests or docs read the replay files. Do not break `make test`.
3. Change the experiment scripts to write full replays to a git-ignored folder and a summary to the tracked folder.
4. Add those paths to `.gitignore`.
5. Upload existing full replays as assets on a "experiments-archive" Release. Remove them from the tree in a PR.
6. Do **not** rewrite history unless you ask. Rewriting breaks all open branches and PRs.

## Verify
- `make test` passes.
- Next experiment run adds no files over 500 KB.

## Kickoff prompt
> Implement plan 08 for HandfullOfBandits. First measure history size and find all readers of sim/experiments output, then show me the options before changing anything.
