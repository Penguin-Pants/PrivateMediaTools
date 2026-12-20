# Plan 07: Add Dependabot config

## Goal
Dependencies and GitHub Actions update on a weekly schedule, in grouped PRs.

## Why
- None of the 13 repos I read has `.github/dependabot.yml`.
- `repo-template` ships `.github/dependabot.yml.example` (GitHub Actions only). Repos must add their ecosystems and rename it.
- A Dependabot PR exists in Clawdio, so some Dependabot setting is on. Without a config file you get only security fixes, one PR per package.
- Your "Game repository audit" session updated dependencies by hand.

## Concepts to learn
- **Version updates vs security updates:** Security updates fix known problems. Version updates keep you current, so big jumps do not pile up.
- **Grouping:** One PR for all minor and patch updates is easier to review than twenty.

## Target file (extends `.github/dependabot.yml.example`)
```yaml
version: 2
updates:
  - package-ecosystem: "npm"
    directory: "/"            # HandfullOfBandits uses /sim
    schedule: { interval: "weekly" }
    groups:
      minor-and-patch:
        update-types: ["minor", "patch"]
  - package-ecosystem: "github-actions"
    directory: "/"
    schedule: { interval: "weekly" }
    groups:
      actions:
        patterns: ["*"]
```
Add a `cargo` block for Clawdio (Tauri, `src-tauri`). Add other ecosystems only where the repo uses them.

## Steps (Claude)
1. In `repo-template`, add the `groups` block to `.github/dependabot.yml.example`.
2. For each repo, find every manifest (`package.json`, `Cargo.toml`, `pyproject.toml`) and its folder.
3. Copy the example to `dependabot.yml`, add the ecosystems. One PR per repo.
4. With plan 01 in place, let patch-level Dependabot PRs auto-merge when CI is green.

## Verify
- **Insights > Dependency graph > Dependabot** shows each ecosystem as active.

## Kickoff prompt
> Implement plan 07 (Dependabot). List manifests per repo first, then open one PR per repo.
