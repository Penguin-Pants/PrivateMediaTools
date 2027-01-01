---
name: Local Video Pixelator design spec
status: replaces version 0.3
version: 1.0
scope: local-video-pixelator-index.html
basis: ../../design/README.md
---

# Local Video Pixelator design spec

The look comes from the [shared design](../../design/README.md): dark only, `--ui-*` tokens, Inter and Rajdhani. `design/` in this folder is a copy. Do not change the copy. Run `python3 scripts/sync-design.py` from the repository root.

This file holds only the rules that are special to this tool.

## Color

1. Face tracks use the colors in `faceColors`, in order, together with the face number. From face 15 on, `faceColor()` calculates the color. Each color has 3:1 or more on a normal and on a selected lane.
2. Amber (`--ui-warning`) marks a problem on the timeline and in the face list. Face colors never use amber.
3. The box that you draw is a light line (`--ui-text`) on a wider dark line (`--ui-surface-inset`). One of the two lines shows on every video. The line width follows the size on the screen, not the size of the video.
4. The face colors and `theme-color` are the only color values in the page.

5. A frame around a face in the preview has the color and number of its row and lane. Solid is pixelated, dashed is visible. The selected face has a thicker frame on top. Possible faces have a frame only while their list is open. Frames are page elements. They are never in the preview picture or in the export.

## Differences from the shared design

| Rule | Here | Reason |
| --- | --- | --- |
| Controls are 44 px high | 36 px from 960 px window width. Smaller in the face rows (28 px times, 34 px row) and lanes (13 px). Below 960 px, 44 px except the lanes | 14 faces must fit at 1366 x 869 without a scroll bar. Each lane has the same action in its face row |
| Page title is a visible `h1` | The `h1` "Video workspace" is for screen readers only | The same space limit |
| Body text is 16 px | 14 px, and 12 px for captions, times and problem text | The same space limit |

## Layout

- The video, its controls and the seek bar are one block (`.player`). The controls are directly under the video. The block stays in view while the lanes and the face list scroll. Below 960 px width or 570 px height it scrolls with the page.
- Faces without one clear look are in a closed list, **Possible faces**. They start without pixelation, by decision of the user (2027-01-01). Their lanes show only while the list is open.

## Components

- Icons are inline SVG outline icons that use `currentColor`. Do not use emoji or text glyphs as icons. Every icon-only button has an `aria-label`.
- Use the monospace font only for time, frame and numeric output.
- Use native controls (`button`, `input`, `label`, `dialog`).
- Every action has a keyboard path where the design allows it. Drawing a box needs a pointer.
- Status changes use `role="status"` or `role="alert"`.
