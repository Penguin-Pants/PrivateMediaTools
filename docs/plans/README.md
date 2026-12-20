# Improvement plans: index

Source: development practices review, 2026-12-03.
Each plan stands alone. Start a new Claude Code session per plan and paste its **Kickoff prompt**.

## Order

Plan 00 unblocks most of the others. Do it first.

| # | Plan | Who acts | Effort | Blocked by |
|---|------|----------|--------|------------|
| 00 | [Fix GitHub access](00-github-access.md) | You | 10 min | None |
| 04 | [Harden CI workflows](04-workflow-hardening.md) | Claude | 1 session | 00 |
| 07 | [Add Dependabot config](07-dependabot.md) | Claude | 1 session | 00 |
| 06 | [Finish agent instructions and template sync](06-agent-instructions-sync.md) | Claude, you review | 1 to 2 sessions | 00 |
| 01 | [Auto-merge instead of polling](01-auto-merge.md) | You (settings), Claude (rules) | 1 session | 00, 04 |
| 02 | [Session and usage-limit hygiene](02-session-hygiene.md) | Claude | 1 short session | 01 |
| 05 | [Cloud environments and setup scripts](05-cloud-environments.md) | Claude, you approve | 1 session | None |
| 10 | [Replace hand-copied handoff prompts](10-handoff-automation.md) | Claude | 1 session | 06 |
| 08 | [Shrink HandfullOfBandits](08-repo-size.md) | Claude, you decide | 1 session | 00 |
| 03 | [Choose licenses](03-licenses.md) | You decide, Claude applies | 30 min | 00 |
| 09 | [Check artifact privacy](09-artifact-privacy.md) | You | 10 min | None |

## Rules for every plan
- **One PR per repo.** Do not batch repos into one PR.
- **Template first:** A shared file changes in `repo-template` first, then syncs out. Project-owned files change in the project repo.
- **No direct pushes to main.**
- **Model:** Sonnet at medium effort is enough for plans 04, 07 and 09. Use Opus for 01, 06, 08 and 10.
- **Stop and ask** when a step needs a decision that the plan marks as yours.
