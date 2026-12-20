# Plan 10: Replace hand-copied handoff prompts

## Goal
A new session continues work from one short line. You never copy a long prompt between sessions.

## Why
- About 12 sessions end with "paste this prompt into a fresh session" or "prompt saved to scratchpad".
- Scratchpad files disappear when the container ends.
- One session noted "plan.md is out of date (B1 done but still listed, header stale)".

## Concepts to learn
- **Single source of truth:** The plan file in the repo is the memory. Chat history is not.
- **Skills:** A saved, reusable instruction set that Claude loads by name. Your template already ships 23.

## Design
1. **Plan file:** Each repo with phased work keeps `docs/plan.md` with a status table and a "Next" section at the top.
2. **Done-step:** Shared instructions add a required last step for every phase PR: update status, write the next phase into "Next", in the same PR.
3. **Skill `next-phase`:** It reads "Next" from `docs/plan.md`, confirms main is green, then starts work. Kickoff becomes: "/next-phase".
4. **CI check (optional):** A small script fails a PR that changes code under a phase but leaves `docs/plan.md` unchanged. Start with a warning, not a failure.

## Steps (Claude)
1. Read the current plan files in HandfullOfBandits (`docs/prototype/11-build-plan.md`) and COIN-wizard (`docs/plan.md`). Pick one format.
2. Write the skill and the done-step in `repo-template`:
   1. Add `.agents/skills/next-phase/SKILL.md`.
   2. Register both `.agents/skills/next-phase/SKILL.md` and `.claude/skills/next-phase/SKILL.md` in `.agents/ownership.json`. The scripts and downstream sync ignore unregistered skills.
   3. Add the five required evaluation cases for `next-phase` to `.agents/shared/skill-evaluations.json`.
   4. Run `scripts/sync-skills.py`, then `scripts/validate-skills.py`.
3. Bring the two plan files up to date. One PR each.
4. Sync to the other repos.

## Verify
- Start a fresh session on COIN-wizard with only "/next-phase". It names the right next task.

## Kickoff prompt
> Implement plan 10. Start by comparing the plan file formats in HandfullOfBandits and COIN-wizard and propose one format before writing the skill.
