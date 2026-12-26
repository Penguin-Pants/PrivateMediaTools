# Decision log

| ID | Date | Decision | Reason |
| --- | --- | --- | --- |
| F-001 | 2026-12-22 | A separate tool examines the finished files. The user approves or sends back. Approved by the owner. | No tool looked at the finished files. |
| F-002 | 2026-12-22 | CenterFace (MIT) is the main detector, and YuNet runs too. The plan suggested YuNet only. | Local Video Pixelator uses YuNet since its last update, so YuNet alone would repeat its misses. In 13 public test pictures, CenterFace found 53 small faces in one crowd that the two other models missed. |
| F-003 | 2026-12-22 | Finds under a mosaic are in a separate, closed list. | Detectors often still find a face under 12 blocks. In one list, these would hide the faces with no cover. |
| F-004 | 2026-12-22 | The mosaic test looks at the picture only, not at saved boxes. | It works for photos, videos and folders without a job, and it does not trust the tool that it checks. On 861 real test faces, no visible face counted as covered. |
| F-005 | 2026-12-22 | A clean result has a neutral color and the text "This is not proof". | The detector can miss a face. |
| F-006 | 2026-12-22 | Five pictures of each second. Every picture on request. | At 60 pictures per second, every picture means 12 times as many pictures to examine. |
| F-007 | 2026-12-22 | (Photos: replaced by F-010.) A photo goes back with a box for each visible face. A video goes back with times only. | The photo tool reads boxes from the job. The video tool keeps its face tracks in its own files. |
| F-008 | 2026-12-22 | Results stay in `job.json`. They belong to the size, date and file number of the checked file. | A long video is examined once. A copy gets the date of the photo, so size and date alone do not show a new file. |
| F-009 | 2026-12-22 | An approved file is not copied to `share/`. | The next step of the plan makes the share copies. |
| F-010 | 2026-12-23 | A photo goes back with its boxes unchanged. The visible faces stay in `check.faces`, and the photo tool shows them as outlines to pick from. | The user covers only some faces, never all. A box for each visible face would cover people who may stay visible. |

Full scans remain optional. An incomplete requested scan blocks approval until a successful retry or an explicit return to sampling.
