# Project context

- Name: Bulk Speed Pixelator
- Purpose and users: One person pixelates faces in a folder of photos, one photo at a time, with the keyboard and mouse. Files are overwritten in place.
- Tier and rationale: Unassigned (owner to confirm). Risk: the tool overwrites original files.
- Status and current focus: First working version (single file `index.html`).
- Scope / non-goals: Manual boxes only. No face detection, no upload, no network calls, no subfolders, no undo after save.
- Stack and runtime versions: One HTML file with inline CSS and JavaScript. No dependencies, no build step. Chrome or Edge with the File System Access API (`showDirectoryPicker`).
- Install, run, test, lint, typecheck, build commands:
  - Run: open `index.html` in Chrome or Edge. If the folder picker is blocked on `file://`, run `python -m http.server` in the repository root and open `http://localhost:8000/index.html`.
  - Test: `node tests/pixelator.e2e.cjs [screenshot.png]` (needs Node, Python 3 and Playwright with Chromium; not a repository dependency).
  - Lint, typecheck, build: none.
- Key paths and source precedence: `index.html` (application), `tests/pixelator.e2e.cjs` (end-to-end test with synthetic fixtures).
- Environment variable names (never values): None.
- Reference implementations and known gotchas:
  - Boxes are stored in original image pixels. Block size = longest box side / N (N defaults to 12).
  - Decode uses `createImageBitmap(file, { imageOrientation: "from-image" })`, so EXIF rotation is applied to pixels before save.
  - Save drops EXIF (including GPS) and ICC color profiles. Wide-gamut photos are converted to sRGB.
  - A photo with no boxes is never written, so it stays byte-identical.
- Privacy, security, accessibility and platform constraints: Local only. A Content Security Policy blocks all network requests. Keyboard driven; pointer needed to draw boxes.
