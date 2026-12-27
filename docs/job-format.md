# Job folder format, version 1

A job is one batch of photos and videos in one folder. Every tool reads and writes the same folder, so no file moves by hand.

The reference implementation is [`launcher/jobs.py`](../launcher/jobs.py). The shared code to read and change a job is in [`job-format/`](../job-format). Each tool has an exact copy, because each tool must work alone. Change the source, then run `python3 scripts/sync-design.py`.

## Folder

```text
job-name/
  job.json      the list of files and their status
  originals/    verified copies, never changed
  edited/       red light, trim, frames, cutouts
  covered/      output of the two pixelators
  watermarked/  copies with a logo (made by Batch Watermark when necessary)
  share/        approved copies (reserved, no tool uses it yet)
```

## Rules for every tool

1. Never write, rename or delete a file in `originals/`. Do not add files or subfolders there.
2. Open the file that `current` names. Do not search the folders.
3. Write output to a temporary name in the target folder. Rename it to a free name when it is complete, including repeat exports. Then change `job.json`. Retire the earlier copy only after commit. On restart use the last committed record. An interruption can leave an extra file. Never adopt or delete an unreferenced file on a folder scan.
4. Never replace the output file of another item. If the name is in use, add ` (2)`, then ` (3)` before the extension. Compare names without case.
5. Keep all metadata in the output.
6. Keep every field that you do not know when you write `job.json`. Do not write a job with a `version` above the one you know.
7. Before you use a path from `job.json`, check that it is relative and that it stays inside the job folder.
8. Work without a job too.
9. Do not use a job whose `edited/` or `covered/` is a link to another folder. The link can lead to `originals/`.
10. A file in `edited/` or `covered/` that only this item named, and that it no longer names, is old. Delete it after you write `job.json`, before you release the lock. Never delete another file.

## job.json

UTF-8 JSON. Paths are relative to the job folder and use `/`. Times are UTC in ISO 8601.

```json
{
  "format": "private-media-tools-job",
  "version": 1,
  "name": "Garden party",
  "created": "2026-12-22T12:00:00Z",
  "state": "ready",
  "items": [
    {
      "id": "3f9c2a7be01d",
      "kind": "photo",
      "original": {
        "file": "originals/IMG_0001.HEIC",
        "source": "D:\\Import\\IMG_0001.HEIC",
        "size": 2483112,
        "sha256": "…64 hex characters…"
      },
      "made_from": null,
      "current": "originals/IMG_0001.HEIC",
      "covered": null,
      "selected": true,
      "sorted": true,
      "status": "new",
      "boxes": null
    }
  ],
  "problems": [
    {
      "source": "D:\\Import\\notes.txt",
      "size": 120,
      "kind": "unsupported",
      "reason": "This file type is not supported."
    }
  ]
}
```

| Job field | Meaning |
| --- | --- |
| `state` | `importing` while New job copies files. `ready` after that. Tools open only `ready` jobs. |
| `problems` | Source files that are not in the job. `kind` is `unsupported` or `failed`. |

| Item field | Meaning |
| --- | --- |
| `id` | Unique in the job. It never changes. |
| `kind` | `photo` or `video` |
| `original` | The verified copy. `null` for an item that a tool made. Equal `sha256` values mean equal files. |
| `made_from` | The `id` of the source item, for a frame or a cutout. Otherwise `null`. |
| `current` | The file that the next tool opens. It starts as the original. |
| `covered` | The pixelated copy in `covered/`, or `null` |
| `corrected` | Only for a red light correction: `{"from", "to"}`. While `to` equals `current`, a new correction starts from `from` and replaces `to`. This way the picture is not corrected twice. `"resized": true` means that `to` has a different size than `from`, so boxes on `to` do not fit the next correction. |
| `watermarked` | Optional. The copy with a logo in `watermarked/`. Batch Watermark makes it from `covered`, or from `current` if there is no covered copy. Only that tool changes this field and folder. The copy does not change if a tool changes `current` or `covered` later, so make it last. |
| `selected` | `false` means that the user rejected the file. Tools skip it. The file stays in the job folder. |
| `sorted` | `true` means that the user decided to keep or reject the file in Media Sorter. `false` or no field means not decided. Other tools ignore it. |
| `status` | See below |
| `check` | Only after the final check: its result. See below. |
| `boxes` | Face boxes of a photo. `null` means that no tool saved boxes. `[]` means that the user removed all boxes. |

### Status

| Value | Meaning | Set by |
| --- | --- | --- |
| `new` | The faces are not checked yet | New job, or a tool that changes `current` |
| `covered` | `covered` names a copy with hidden faces | Pixelators |
| `clear` | The user checked the file. No face needs a cover. | Pixelators |
| `approved` | The user approved the finished file in the final check. The finished file is `covered`, or `current` if `covered` is `null`. | Final Check |

### Boxes

The format is that of Bulk Speed Pixelator: `{"x", "y", "w", "h", "n", "shape"}`. Units are pixels of the upright photo in `current`. `n` is the number of blocks across the longest side, from 3 to 64. `shape` is `rect` or `ellipse`.

Video face tracks have a box for each frame. They do not go in `job.json`. Local Video Pixelator keeps them in its own saved edits.

### Final check

`check` holds the result for one finished file: `{"file", "stamp", "width", "height", "pictures", "every", "faces", "more"}`. Final Check reads it. Bulk Speed Pixelator reads only the faces of a photo that was sent back. Final Check ignores a result with a different `stamp` than the file.

- `faces` has a `box` for each face: `[x, y, w, h]` as parts of the picture, from 0 to 1. `covered: true` means that the box shows a mosaic. In a video, `from`, `to` and `time` are seconds. `time` is the picture of the `box`.
- `"sent": true` means that the user sent the file back. `faces` then holds only the finds that the user did not mark as wrong.

## What each kind of tool changes

| Tool action | Change |
| --- | --- |
| Sorts | Set `selected` and `sorted`. Do not change, move or delete the file. |
| Corrects a file (red light, trim) | Write to `edited/`. Set `current` to it, `covered` to `null` and `status` to `new`. Set `boxes` to `null` if the picture size or rotation changed. |
| Makes a new file (frame, cutout) | Write to `edited/`. Add an item with a new `id`, `original: null`, `made_from`, `current` and `status: "new"`. |
| Covers faces | Write to `covered/`. Set `covered` and `status: "covered"`. |
| Finds nothing to cover | Set `covered` to `null` and `status: "clear"`. Delete the item's old file in `covered/` if no other item names it. |
| Approves a finished file | Set `status: "approved"`. |
| Sends a finished file back | Set `status: "new"` and `check.sent`. Keep `covered` and `boxes`. Bulk Speed Pixelator outlines the visible faces of `check.faces`. The user picks the ones to cover. |
| Adds a logo | Write to `watermarked/`. Set `watermarked`. Do not change `current`, `covered`, `status` or `boxes`. |
| Saves boxes | Set `boxes`. If the item has a copy or was clear, also set `status: "new"`, because the copy does not have these boxes. Keep `covered`, so the previous result remains available until the new copy commits. |

## Change job.json safely

Two tools can be open on one job. On Windows, acquire an exclusive OS lock on byte zero of the persistent empty file `.job.guard` before inspecting or removing a token. Keep it through commit, rollback, cleanup and token release. Python uses msvcrt and Node uses a local Windows PowerShell helper. Windows releases the lock on exit. Never delete the guard. Update all running tools together before relying on this protection. Do these steps for each change:

1. Create `job.lock` in the job folder. The call must fail if the file exists (`O_EXCL` in Python, flag `wx` in Node.js). Write a random value in it.
2. If it exists, wait 50 ms and try again. If its modified time is more than 30 seconds old, a tool stopped during a write. Delete it and try again. Stop after 40 seconds with an error.
3. Read `job.json` again. Change only your fields.
4. Write a temporary file in the job folder. Check that `job.lock` still has your value. Rename the temporary file to `job.json`.
5. Delete `job.lock` if it has your value.

Hold the lock for the change only. Do not hold it during an export or while you wait for the user. On Windows the rename can fail while another program reads the file. Try again for up to 2 seconds.

## How a tool gets the job

The user selects a job in the launcher and opens a tool. The launcher gives the job folder to the tool in one of three ways. A tool that gets no job works as it does without the launcher.

| Tool | How it gets the job |
| --- | --- |
| Media Sorter, Local Video Pixelator, Bulk Speed Pixelator, BGremover, Final Check, Batch Watermark | The environment variable `PRIVATE_MEDIA_JOB` holds the full path of the job folder. |
| Red Light Corrector, and BGremover if it already runs | The launcher sends `{"folder": "<full path>"}` to `POST /api/job` of the tool. The answer is `{"job": "<id>"}`. The page opens with `?job=<id>`. |
| Frame Extractor | It has no program of its own. The launcher serves the page, also without a job. For a job it serves the videos and saves the frames. |

A page never gets or sends the path to open. The local program checks the `Origin` of each request, so another website cannot open a job.

## Errors at the start

A Python tool prints the address of its page (`http://127.0.0.1:<port>/…`) just before it opens the page. If it cannot start, it writes the reason as the last line of its output and ends with an exit code that is not 0. The launcher reads this output and shows the error.

## The way back to the launcher

The environment variable `PRIVATE_MEDIA_LAUNCHER` holds `<port>.<token>` of the launcher. A local program adds it to the address of its page as `?launcher=<port>.<token>`. The launcher adds it itself when it opens a page. The page then shows its links with the class `back`. Without a valid value, the links stay hidden. The page builds the address `http://127.0.0.1:<port>/#<token>` itself, so the value cannot lead to another website.

## Face data of marked people

`people.json` is optional. It sits in the job folder next to `job.json`. Only Bulk Speed Pixelator writes it (decisions D-027 and D-028 of that tool). Other tools ignore it and keep it.

```json
{"format": "private-media-tools-people", "version": 1, "next": 3,
 "people": [{"id": "p1", "examples": [[0.01, "…128 numbers…"]]}]}
```

The numbers are SFace vectors of faces of people that the user marked, to find and cover them in other photos. They are biometric data, not pictures. Rules:

1. A tool that deletes a job (Close job) deletes `people.json` too.
2. Never copy `people.json` to `share/`, to a repository or to another computer.
3. The user can delete one person or all face data in Bulk Speed Pixelator at any time.

## Privacy

`job.json` holds source paths, file names and face positions. `people.json` holds face vectors. Both stay in the job folder. No tool sends it anywhere. Do not commit a job folder to a repository.

For video, optional check fields `decoded` and `untimed` count decoded pictures and missing timestamps. `requested: true` means a full scan is outstanding. The old result cannot be approved.
