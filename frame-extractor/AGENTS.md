# Frame Extractor (single file)

Project tier: T2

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

## Required shared instructions

Read `../.agents/shared/instructions.md` before work.

@../.agents/shared/instructions.md

## Review and testing

Follow the shared authorisation, scope and two-pass review rules in `../.agents/shared/instructions.md`.
Prove a failure with an assertion before fixing it. Test each public function and error branch.
Test each feature end to end with synthetic inputs. Assert behaviour and verify that the tests detect regressions.
