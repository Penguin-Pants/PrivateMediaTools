# User-visible message audit

[CSV inventory](user-visible-messages.csv) · [Export progress example](export-progress.png)

The baseline is `3f90d22`. Each row describes a visible state or a guarded path investigated during review. Braces represent variable values. The shared severity scale describes the impact of unclear or unsafe wording. Low covers routine labels, Medium covers limited disruption and High covers failures that could mislead someone about privacy, lost edits or export fidelity. No Critical exposure was established. Identical current and proposed text indicates a retained label.

**236 states.** 216 verified and 20 blocked. Verification applies to the message at the boundary named in the row. A synthetic fault exercises the real handling path but does not establish that a specific device produces the fault. The CSV lists the test or the reason a check is blocked. Line numbers refer to the audited source.

## Scope

Includes the editor, confirmations, status and timeline, metadata report, source startup, file picker, local HTTP responses and both portable launcher components. Repeated instances of a template share a row unless the trigger or recovery differs. The metadata report preserves actual file facts, including identifying metadata. The privacy boundary for messages covers diagnostics, private launch credentials and implementation details.

Excludes user-supplied names and metadata values, third-party library logs, OS and browser chrome, installer and build tooling, CI logs, internal test output, documentation prose, historical screenshots and previously distributed binary archives. A new build is required to deploy the current source. No release was published.

## Evidence

- Run `python -m unittest discover -s tests -v` in the activated environment. All 60 tests passed. Message-specific fault tests use controlled failures at the worker, command, metadata and export boundaries. The remaining suites exercise real local video operations.
- From the repository root with Playwright available on the test machine, run `PYTHONPATH=. BROWSER=/path/to/browser python tests/browser_messages.py` separately for each browser. Chrome 159 and Edge 159 passed on Linux. Tests run a local server with a synthetic movie, supply picker results, control selected detector outputs and inject failures. They exercise the real page, including cancellation, preview recovery, an unchanged export and an edited export. Playwright is not an application dependency.
- Checked the actual Tk picker under Xvfb, including the title, file type and cancellation. Ran `python -S app.py` to check missing dependencies. Cross-built the portable package and checked ZIP integrity. Native Windows dialogs were not exercised.
- Blocked states comprise ten Windows UI states, three report states, three guarded media states, three rare movie-header failures and one unknown tracking reason. The common handlers were tested separately. The table leaves those individual states blocked.

## TWO-PASS REVIEW

1. Traced browser text insertion, modal prompts, file selection, worker status, API errors, startup and export failures. Corrected raw errors and removed private launch addresses from messages. A retry initially retained a stale low-space warning. The browser test now asserts that it disappears at 13% progress.
2. Rechecked the diff, message inventory and failure paths. Repeated the raw-text search. Tool output stays in private exceptions. The server exposes approved notices and generic fallbacks, and the page ignores arbitrary error bodies and rejected promise text. Verified rendered controls and alerts, rechecked the packaged sources and kept unsupported cases blocked.
