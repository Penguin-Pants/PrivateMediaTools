# Plan 09: Check artifact privacy

## Goal
Artifacts with personal data are private, or deleted when no longer needed.

## Why
Several artifacts hold personal legal, benefits, identity or job-search content. The list is kept out of this public repo. Run `list_artifacts` to see them.

Claude cannot see or change who an artifact is shared with. Only you can.

## Steps (you)
1. Open each artifact. Check the share setting. It should be private unless you shared it on purpose.
2. Delete the ones you no longer need. Or ask Claude to delete them; you confirm each delete.
3. Check that none of their content is in a **public** repo. Your JobInterviewCopilot repo is public.

## Steps (Claude, optional)
1. Search your public repos for personal names, ID numbers or addresses. Report hits. Change nothing.

## Kickoff prompt
> Implement plan 09 step "Claude, optional": scan my public Penguin-Pants repos for personal data and report hits only.
