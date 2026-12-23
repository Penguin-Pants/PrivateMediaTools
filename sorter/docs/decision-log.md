# Decision log

| ID | Date | Decision | Reason |
| --- | --- | --- | --- |
| S-001 | 2026-12-22 | Reject marks a file. It never deletes it. | A wrong key must not lose a file. |
| S-002 | 2026-12-22 | `sorted` in `job.json` shows that the user decided. A file without a decision is not skipped. | The user can continue later, and no file is missed without a choice. |
| S-003 | 2026-12-22 | The user makes each choice. The tool only sets the order in a group. | The sharpest photo is not always the best one. |
| S-004 | 2026-12-22 | Group by time first. Photos up to 10 seconds apart must also look the same. | A person often takes the same picture again after some seconds. |
| S-005 | 2026-12-22 | A group never changes after the page shows it. | Files must not move while the user decides. |
| S-006 | 2026-12-22 | Without a job, choices are saved in the local application data. | The photo folder can be shared or synchronized. Bulk Speed Pixelator does the same. |
| S-007 | 2026-12-22 | No face detection for the sharpness. | It needs a model and more time for each photo. Add it if the order is often wrong. |
| S-008 | 2026-12-23 | The capture date comes from EXIF, then from XMP. The code is shared: `../job-format/dates.py`. | All tools must sort a photo at the same date. |
| S-009 | 2026-12-23 | The page tells the server that it is open, also on the start screen. | The tool stopped after 5 minutes when the user had not chosen a folder. |
