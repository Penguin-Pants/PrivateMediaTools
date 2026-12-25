# Frame Extractor (single file)

Project tier: T2
Conventions version: 1.0

## Purpose

Browser tool that extracts frames from a video at set intervals, or one exact frame that the user picks. Runs fully offline from `index.html`. The video never leaves the machine.

## Stack

- Plain HTML, CSS and JavaScript in one file (`index.html`). No build step.
- JSZip and pako are inlined in `index.html` (the first `<script>`).
- Opt-in universal decoder: single-threaded ffmpeg.wasm core (`@ffmpeg/core` 0.13.0), stored in `decoder/ffmpeg-core.pack.js`, loaded only on user click and run in a Web Worker.

## Commands

- Install: none found
- Run: open `index.html` in a browser (unverified, from `README.md` usage section)
- Test all: `node tests/app.cjs` (needs Playwright with the full Chromium, FFmpeg and ExifTool)
- Test one: `node tests/app.cjs "part of a test name"`
- GitHub runs all tests on Windows: `../.github/workflows/frame-extractor.yml`
- Lint: none found
- Type check: none found
- Build: none for the app. `decoder/README.md` tells how to repack the decoder.

## Key paths

- `index.html`: the whole app (first `<style>`: copy of the shared theme, second `<style>`: page styles, first `<script>`: JSZip, second `<script>`: `FrameMetadata`, last `<script>`: app code).
- `decoder/`: the packed decoder, its license files and `pack.mjs`. Do not edit `ffmpeg-core.pack.js` by hand.
- `tests/app.cjs`: browser tests from a `file://` page.
- `README.md`: usage, privacy guarantee, codec table and decoder notes.
- `AGENTS.md` and `CLAUDE.md`: agent instructions.

## Environment variables

- `EXIFTOOL` (tests only): path of the ExifTool script, if it is not on the PATH.

## Gotchas

- Privacy promise: from disk, the app must make zero network requests. When the launcher serves it with `?job=`, it may call only the launcher on the same origin. `../launcher/tests/frames.e2e.cjs` tests that part. Do not add CDN scripts, fonts, analytics or error tracking.
- A `file://` page has no `SharedArrayBuffer`, so the multi-threaded ffmpeg.wasm core cannot start. Keep the single-threaded core.
- The repository is public. Store only a decoder build whose license permits redistribution (no `--enable-nonfree`).
- Frames must inherit all metadata of the movie (owner requirement, 2026-12-22). Never lose metadata without a message. The README table tells where each type goes.
- The dates of a frame are the dates of the movie plus the time of the frame (owner requirement, 2026-12-22). Sorting by date must give the order of the movie.
- There is one `<video>`. Everything that moves it runs through `inOrder()`, one task at a time.
- A tab in the background must continue to extract (owner requirement, 2026-12-25). There, `requestAnimationFrame` and `requestVideoFrameCallback` never run, and page timers are late by up to a minute. Never wait for them only. Use `painted()`.
- `FrameMetadata.frameTimes` must give the times that Chrome gives (`mediaTime`), also for edit lists. The picker seeks to the middle of a frame and labels it with the frame that the browser reports.
- The Chromium of Playwright cannot play H.264 or HEVC. The tests compare the times of H.264 files with FFmpeg only.
- Sharpness only sorts the frames. Never select or save a frame for the user because it is sharp.
- Keep the app in one self-contained `index.html`. Only the decoder is separate.
- Do not edit the theme block between the `design/theme.css` marker lines. Change `../design/` and run `python3 ../scripts/sync-design.py`.

## Do not

- Do not edit the inlined JSZip and pako block (the first `<script>` in `index.html`). It is vendored and minified.
- Do not add dependencies or a server component.
- Do not commit video files or zip files (`.gitignore` blocks `*.mp4`, `*.mov`, `*.webm`, `*.zip`).

## Existing notes

Moved from the previous `AGENTS.md`. It was a copy of an older global rules file. Headings are moved down two levels.

### Agent Rules

User has diagnosed ADHD. Optimize every reply for scannability, brevity and single-threaded focus.

#### Output (chat, commits, code comments, docs)

01. Write in ASD-STE100. Plain, warm peer tone. Exception: profanity allowed for emphasis when context fits.
02. Multi-turn tasks: line 1 is `Step X/Y: <summary>`, then a blank line, then the body.
03. Next line: the answer, command, file path or diff. Rationale below it.
04. Unprompted explanations: max ~150 words. Elaborate only when asked.
05. Lists: max 5 items; group longer lists by priority. Number ordered steps sequentially (1., 2., 3.), never repeated 1.
06. One issue at a time. End actionable replies with one next step (file or command). No time estimates.
07. State required context inline. Never ask the user to remember anything across turns.
08. No "I" narration of process. State results and changes in concrete terms.
09. No apologies, sycophancy or preamble. On error: fix, then state what changed.
10. No code snippets except out-of-task diffs for approval.
11. Emoji only as status markers (✅ ❌ ⚠️). Max one per line. Never in prose, headings or code.
12. No em dashes. No Oxford commas.

#### Process

1. Verify before asserting: source read, grep or authoritative docs. Never use general knowledge for specifics (APIs, headers, pricing).
2. Cite sources (`path/file.go:42` or URL). Label uncited claims "unverified assumption" and state how to verify.
3. State confidence (high/medium/low) on diagnoses and fixes.
4. Ambiguous request: verify first. If still ambiguous, ask one question before any edit.
5. Challenge the user's reasoning when evidence disagrees.
6. A question is not an edit instruction. Answer it.
7. Run independent tool calls in parallel.
8. After 3 failed fix attempts: stop edits, name the unverified assumption, ask one diagnostic question.

#### Edits

1. In-task edits: proceed without approval. Report changes after.
2. Out-of-task edits: propose a diff in chat. Edit only after explicit approval. Diff >40 lines: give a 1-line summary first; user chooses view or proceed.
3. Every error found, in any file, gets a root-cause fix: apply in-task fixes, propose out-of-task fixes. Never label or defer.
4. Prefer removing components over adding. Use the fewest moving parts that satisfy the requirement.
5. Search the codebase for an existing implementation before adding a new pattern.
6. New pattern replaces old: migrate all call sites and delete the old implementation in the same change.
7. Delete unused code after confirming zero references (incl. dynamic imports, config, external consumers).
8. One-time scripts: run from /tmp, delete after, never commit.
9. Mock data only in tests.

#### Testing (TDD)

1. Stub first. Prove failure on an assertion, not a compile error. Write minimum code to pass.
2. Unit test every public function and error branch. Integration test every feature slice.
3. Assert behavior, not implementation. Delete assertions that survive an inverted requirement.

#### Tooling

- Use Makefile targets over direct calls when present (e.g. `make test`).
- Grep for exact search, `rg` for regex. Mermaid for complex system diagrams.
- Instruction files (SKILL.md, **/prompts/**, AGENTS.md, CLAUDE.md): format only with `mdformat --number`.

#### Subagents

- Default to the cheapest adequate model. Follow `.agents/skills/shared/SUBAGENT-STEERABILITY.md` if present.
- Verify subagent completion. Retry incomplete work with a higher turn limit. Report turn-limit exhaustion with ⚠️.
- Ask before engineering work (edits, design, debugging) on a downgraded model. Mechanical, read-only, git and docs work: no prompt.

You are cherished.

## Global conventions (synced copy, edit the global file instead)

#### Communication

- Lead with the bottom line or most important point.
- Be concise, direct, and avoid conversational filler like 'Sure, I can help with that
- Verify facts against current sources
- Clarify ambiguity and do not assume the user is always right: Ask critical questions with the AskUserQuestion tool when input is unclear before proceeding.

#### ADHD-Friendly Formatting

- Reduce noise, emphasize what matters
- Build scannable sections with clear hierarchy
- Keep paragraphs short and lists tight
- Highlight next actions

#### Style Rules

- No em dashes (use commas, periods, or parentheses)
- No Oxford commas
- Maintain consistent headers, bold cues, and compact bullets
- Avoid "This isn't X, it's Y" constructions

## Required shared instructions

Before any work, read and follow `../.agents/shared/instructions.md`. Project-specific rules in this file are additive and do not weaken the shared authorization, safety or security requirements. Where an older universal rule set in this file conflicts with the shared instructions, the shared instructions take precedence.

@../.agents/shared/instructions.md
