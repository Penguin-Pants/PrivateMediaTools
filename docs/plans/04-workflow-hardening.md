# Plan 04: Harden CI workflows

## Goal
Every workflow uses least-privilege tokens, has time limits and cancels stale runs.

## Why
- These workflows have no `permissions:` block, so their token may get write access by default:
  - HandfullOfBandits `ci.yml`
  - COIN-wizard `test.yml`
  - ClawdMeter `ci.yml`
  - VOB2MP4 `build.yml`
  - JobInterviewCopilot `ci.yml` and `nightly.yml`
- Most CI jobs have no `timeout-minutes`. A hung job can run for 6 hours.
- Most have no `concurrency` group. A new push does not cancel the old run.
- COIN-wizard runs on `[push, pull_request]`, so each PR commit runs twice.

## Concepts to learn
- **Least privilege:** A step that only reads code should not be able to push code. If a dependency is compromised, the damage stays small.
- **Concurrency groups:** One run per branch at a time.
- **Pinned actions:** Your shared `skills-check.yml` already pins actions to a commit SHA. That is the safest form.

## Change per workflow
Add at the top level:
```yaml
permissions:
  contents: read

concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}
```
Add to each job: `timeout-minutes: <about 2x the normal run time>`.

Rules:
- **Release and publish workflows:** Keep the permissions they need (for example `contents: write`). Set them per job, not top level. Do not cancel in-progress release runs.
- **COIN-wizard trigger:** Change to `push: branches: [main]` plus `pull_request`.

## Steps (Claude)
1. Clone each repo with a workflow. List every workflow and its current settings.
2. Read the last 10 run times per job (`gh run list`) to set timeouts.
3. Make the edits. One PR per repo.
4. Add the same block to the shared template workflows if they lack it, then sync.

## Verify
- CI passes on each PR.
- A second push to the same PR cancels the first run.

## Kickoff prompt
> Implement plan 04 (workflow hardening). Start with an inventory table of every workflow in every Penguin-Pants repo with CI, then open one PR per repo.
