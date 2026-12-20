# Plan 00: Fix GitHub access

## Goal
Cloud sessions can read settings, run `gh` and use the GitHub plugin again.

## Why
- On 2026-12-03 `gh auth status` reported: "The token in GH_TOKEN is invalid."
- The GitHub plugin failed with "Authorization header is badly formatted."
- Without access, Claude cannot check branch protection, Actions runs or Dependabot settings. Plans 01, 04, 06, 07 and 08 need it.

## Steps (you)
1. In claude.ai, open **Settings > Connectors > GitHub**. Disconnect, then reconnect.
2. If you set a `GH_TOKEN` yourself in the cloud environment, delete it. A stale token there overrides the connector.
3. Confirm that the Claude GitHub App has access to all `Penguin-Pants` repos.

## Steps (Claude, in a new session)
1. Run `gh auth status`. Expect "Logged in".
2. Run `gh api repos/Penguin-Pants/HandfullOfBandits --jq .full_name`.
3. Report the result. Fix nothing else.

## Done when
- Both commands succeed in a fresh session.

## Kickoff prompt
> Run plan 00 verification: check `gh auth status` and one `gh api` call on Penguin-Pants/HandfullOfBandits. If it fails, read the environment documentation and tell me exactly what to fix.
