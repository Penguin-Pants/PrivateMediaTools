# Face tracks: recorded check

Date: 2026-12-22. All media is synthetic: 14 tracks and 33 review sections, 8 seconds at 30 fps.

Environment: Linux, Chromium 159.0.8154.112, Python 3.12, FFmpeg 7.1.1, 100% zoom unless stated.

## Reference size, 1366 × 869

| Measure | Before | After |
|---|---|---|
| Rows fully visible | 2 of 14 | 14 of 14 |
| Row pitch | 79 px | 38 px |
| List scroll | 1106 px inside 170 px | None |
| Lanes | 1 shared line | 14 lanes, 13 px each |
| Page height | 869 px | 869 px |

![Before](face-tracks-before.png)

![After](face-tracks-after.png)

[Long review reason, two faces off and images hidden](face-tracks-long-reason.png)

## Commands and results

- `python -m unittest discover -s tests -p <module>.py -v` for each module: 84 passed, 0 failed, 0 skipped. Before the change 74 passed.
- `python tests/browser_messages.py`: passed. It now expects **Next problem** to turn off, not disappear, when nothing needs review.
- `python tests/browser_tracks.py`: 6 of 6 checks passed.

| Check | Covers |
|---|---|
| layout | 1366 × 869 with long reason, faces off, images hidden, saved edits and an exported video. 1920, 1440, 1024, 960, 959, 683 (200% zoom), 390 and 320 px widths. 0, 1, 14 and 30 faces. Long filename |
| hours | A clip across 59:59.999, `HH:MM:SS.mmm` in every row |
| uneven | Variable frame rate: both time jumps against the displayed frame |
| lanes | First, middle and last frame within 0.15 px of the slider thumb. Gaps, single frames, one-frame video, 60 colors, contrast, warnings without a face |
| behaviour | Selection does not seek. All 33 problems and the wrap. Keyboard use, focus, fast toggles, undo, failed refresh, late response, exported lock |
| portraits | At most two requests, hide, reload, late and broken images, video change, seek during slow images, no external request, no image on disk |

Mask comparison with main at `5f74a48` for identical edits (faces off, drawn box, tracked box, undo, reopened edits): the boxes, the previews, the recovery file and all 60 frames sent to the encoder are identical. The source file is unchanged. Encoded bytes differ between runs on main too, because the encoder is not deterministic.

## Not checked

- Windows, Edge and the Segoe UI font. The test font is a substitute, so row widths can differ slightly.
- A real screen reader. Names, roles and states were checked in the page.
- Browser zoom through the browser menu. The 200% check uses half the window size in CSS pixels.
- Real faces. Image selection was checked with synthetic pictures only.
- The portable Windows update in `downloads/` was not rebuilt.
