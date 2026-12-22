# Plan 02: Session and usage-limit hygiene

## Goal
Spend less of your weekly limit on long sessions and on wake-ups that do nothing.

## Why
- Two sessions show "failed" in your list. The cause is the weekly usage limit on Nov 28, not a bug.
- After the limit, scheduled check-ins kept waking those sessions. About 15 wakes each returned a 429 error.
- One session ("Card-driven bots parts D–G") cost about $22 and read 51M cached tokens on Opus.

## Concepts to learn
- **Context cost:** Every turn re-sends the whole conversation. A long session gets more expensive per turn.
- **Fresh session per task:** A new session starts small. Your plan files hold the memory, not the chat.

## Steps (Claude)
1. In `repo-template` shared instructions, add a "Session budget" section:
   - One phase or one PR per session.
   - When work is done, update the plan file and stop. Do not wait in the same session for follow-up phases.
   - If a tool call returns a usage-limit error, cancel all scheduled check-ins for this session and stop.
2. Add a rule: use Sonnet for mechanical steps (CI fixes, rebases, doc sync). Use Opus for design and audits. You already do this by hand; this makes it default.
3. Sync to downstream repos.

## Steps (you)
1. Archive sessions that are finished. Your list has many idle sessions marked "completed" or "review ready".
2. Check usage in **Settings > Usage** once a week.

## Verify
- Next week: no session over about $5 without a clear reason.
- No 429 results in `list_events` for scheduled wakes.

## Kickoff prompt
> Implement plan 02 (session hygiene) in repo-template shared instructions, then propose the sync PRs. Keep the new section under 15 lines.
