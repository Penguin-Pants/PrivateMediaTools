# Decision log

The owner asked for a tool that adds a PNG or SVG logo to a folder of images, with a position and size to choose. The choices below are defaults of the developer and are open to correction.

| ID | Date | Decision | Reason |
| --- | --- | --- | --- |
| W-001 | 2026-12-22 | The size is a percentage of the shorter side of each photo. Default 25%. | Portrait and landscape photos of one camera get an equal logo. The logo always fits. |
| W-002 | 2026-12-22 | One position for all photos, relative to the free space. Default bottom right, 3% from the edge. | One choice applies to each photo shape. |
| W-003 | 2026-12-22 | Opacity can change. Default 70%. | The owner gave no value. The preview shows the result. |
| W-004 | 2026-12-22 | Photos only, no videos and no subfolders. | The owner wrote "a folder of images". |
| W-005 | 2026-12-22 | The browser makes a PNG of 3000 px from an SVG logo. | No SVG package is necessary. Those need extra programs on Windows. |
| W-006 | 2026-12-22 | HDR gain maps and depth data stay. Bulk Speed Pixelator removes them. | There they can show a face. A logo hides nothing. |
| W-007 | 2026-12-22 | In a job, the source is the covered copy. The result goes in `watermarked/` and in its own field. | Other tools do not cover, correct or check a picture that already has a logo. |
| W-008 | 2026-12-22 | A new run replaces earlier copies. | A changed logo or size must not make a second set of files. |

A01. Job photos require approval for the exact source stamp. Standalone folders remain independent. Existing watermarked copies do not update automatically.
