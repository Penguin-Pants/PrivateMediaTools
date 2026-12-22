# Plan 06: Finish agent instructions and template sync

## Goal
Every active repo gives Claude real project rules, and all repos are on the current template.

## Why
- **Placeholders:** VOB2MP4 and DrClawDev AGENTS.md still say "Add project constraints, architecture, commands and decisions here."
- **Missing files:** COIN-wizard and Red-Light-Corrector have no AGENTS.md or CLAUDE.md.
- **Held PRs:** Your last sync session reported 7 sync PRs held by project CI failures. COIN-wizard and Red-Light-Corrector still need renaming and migration.
- **No tests:** Red-Light-Corrector has no test files.

## Steps (Claude)
1. **Inventory:** List open sync PRs across all repos. For each, record why CI fails.
2. **Fix CI:** Fix the failing CI on `main` of each repo first, in its own PR. A red `main` blocks every later change.
3. **Merge:** Rebase and merge the held sync PRs.
4. **Migrate COIN-wizard and Red-Light-Corrector:** Do the template migration. Write AGENTS.md from the code: stack, commands (`npm test`, `make publish-check`, `node packaging/build.mjs`), layout and key rules from README.
5. **Fill in placeholders:** Write real project sections in VOB2MP4 and DrClawDev AGENTS.md from the code and README.
6. **Add tests:** For Red-Light-Corrector, add a minimal test setup and 3 to 5 tests for the image correction logic in `src/app.js`. Add them to CI.

## You
- Review each AGENTS.md. Remove anything wrong. Claude follows it literally.

## Verify
- No open sync PRs.
- Every active repo has an AGENTS.md with a filled project section.

## Kickoff prompt
> Implement plan 06. Start with the inventory of open sync PRs and their CI failures across Penguin-Pants repos. Fix red main branches before anything else.
