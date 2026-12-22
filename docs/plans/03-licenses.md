# Plan 03: Choose licenses for public repos

## Goal
Every public repo has a license that you chose on purpose.

## Why
- With no license, default copyright applies. Others may read the code but may not legally reuse, change or share it.
- Eight public repos have no LICENSE file: HandfullOfBandits, COIN-wizard, ClawdMeter, JobInterviewCopilot, Red-Light-Corrector, DrClawDev, repo-template and repo-sync-sandbox.
- Your template says "do not select a license by default". So this is your decision.

## Options (you decide per repo)
| Choice | Effect | Good for |
|---|---|---|
| **MIT** | Anyone may reuse, with credit | Tools you want people to use |
| **Apache-2.0** | Like MIT, plus a patent grant | Larger tools |
| **GPL-3.0** | Reuse allowed, but changes must stay open | Code you want kept open |
| **No license** | All rights reserved | Code you only want to show |
| **Make private** | Hide the repo | Work in progress |

Notes:
- **Game content:** HandfullOfBandits and COIN-wizard hold game rules and card text. Code and content can have different licenses (for example MIT for code, CC BY-NC 4.0 for rules and art).
- **Third-party material:** COIN-wizard has example faction sheets from published games (for example a Colonial Twilight sheet). Check that you may publish those at all.
- **Existing choices:** Your other public repos already have a LICENSE. Read them for consistency.

## Steps
1. **You:** Fill in the decision table below.
2. **Claude:** For each repo, add `LICENSE` (and `LICENSE-content` if split), add a "License" section to README, one PR per repo.
3. **Claude:** For COIN-wizard, list every third-party image or text file so you can decide to keep or remove it.

## Decision table (fill in)
| Repo | Code | Content | Notes |
|---|---|---|---|
| HandfullOfBandits | | | |
| COIN-wizard | | | |
| ClawdMeter | | | |
| JobInterviewCopilot | | | |
| Red-Light-Corrector | | | |
| DrClawDev | | | |
| repo-template | | | |
| repo-sync-sandbox | | | |

## Kickoff prompt
> Implement plan 03 using my decision table. Start with the COIN-wizard third-party file list.
