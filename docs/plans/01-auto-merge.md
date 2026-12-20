# Plan 01: Auto-merge instead of polling

## Goal
GitHub merges a PR on its own when CI is green and review is clean. No agent wakes up to check.

## Why
- You created 30 or more one-shot "Re-check PR CI" scheduled tasks between Nov 5 and Dec 3.
- Each one resumes a long session and re-reads its full context. One no-op wake on COIN-wizard#51 cost about $0.09 to $0.40.
- On Nov 28 these wakes ran into the weekly limit and returned 429 errors.

## Concepts to learn
- **Required status checks:** GitHub refuses a merge until named CI jobs pass.
- **Auto-merge:** You mark a PR "merge when ready". GitHub does the merge later.
- **Rulesets:** The modern form of branch protection. `repo-template/.github/rulesets/README.md` already describes one.

## Scope
Active repos first: HandfullOfBandits, COIN-wizard, Clawdio, JoyFox, JobInterviewCopilot, Margin, VOB2MP4, BrandChameleon, ClawdMeter.

## Steps
1. **Claude:** For each repo, read the CI job names from the last run on main (`gh run list`, `gh run view`).
2. **Claude:** Draft one ruleset per repo: protect `main`, require a PR, require those CI checks. Do not require approvals (you are solo).
3. **You:** Approve the list. Then Claude applies it with `gh api` (or you apply it in **Settings > Rules**).
4. **Claude:** Turn on **Allow auto-merge** and **Automatically delete head branches** in each repo (`gh repo edit --enable-auto-merge --delete-branch-on-merge`).
5. **Claude:** In `repo-template`, edit the shared agent instructions:
   - After opening a PR, run `gh pr merge --auto --squash` only when the user authorized merging that PR or approved an auto-merge scope. Auto-merge is a merge request. Without that authorization, open the PR and stop.
   - Subscribe to PR activity for review comments.
   - Create a backup check-in only if no subscription is possible. Never more than one per PR.
6. **Claude:** Sync that change to downstream repos through the existing sync process.

## Verify
- Open a small docs PR in one repo. Confirm it merges with no session wake.
- `list_triggers` shows no new "Re-check PR" tasks for a week.

## Risks
- A required check name that never runs (path filters in HandfullOfBandits CI) blocks docs-only PRs forever. Fix: add a tiny always-run job, or exclude that check for docs paths.

## Rollback
Disable the ruleset in **Settings > Rules**.

## Kickoff prompt
> Implement plan 01 (auto-merge). Start with step 1 for the listed repos and show me the proposed rulesets before applying anything. Watch for the HandfullOfBandits CI path filter risk.
