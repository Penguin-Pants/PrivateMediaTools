# Job folder format, version 1

A job is one batch of photos and videos in one folder. Every tool reads and writes the same folder, so no file moves by hand.

The reference implementation is [`launcher/jobs.py`](../launcher/jobs.py). Tools share this format, not code.

## Folder

```text
job-name/
  job.json      the list of files and their status
  originals/    verified copies, never changed
  edited/       red light, trim, frames, cutouts
  covered/      output of the two pixelators
  share/        approved copies (reserved, no tool uses it yet)
```

## Rules for every tool

1. Never write, rename or delete a file in `originals/`. Do not add files or subfolders there.
2. Open the file that `current` names. Do not search the folders.
3. Write output to a temporary name in the target folder. Rename it when it is complete. Then change `job.json`.
4. Never replace the output file of another item. If the name is in use, add ` (2)`, then ` (3)` before the extension. Compare names without case.
5. Keep all metadata in the output.
6. Keep every field that you do not know when you write `job.json`. Do not write a job with a `version` above the one you know.
7. Before you use a path from `job.json`, check that it is relative and that it stays inside the job folder.
8. Work without a job too.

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
| `selected` | `false` means that the user rejected the file. Tools skip it. |
| `status` | See below |
| `boxes` | Face boxes of a photo. `null` means that no tool saved boxes. `[]` means that the user removed all boxes. |

### Status

| Value | Meaning | Set by |
| --- | --- | --- |
| `new` | The faces are not checked yet | New job, or a tool that changes `current` |
| `covered` | `covered` names a copy with hidden faces | Pixelators |
| `clear` | The user checked the file. No face needs a cover. | Pixelators |
| `approved` | The finished file passed the final check | Final check (later) |

### Boxes

The format is that of Bulk Speed Pixelator: `{"x", "y", "w", "h", "n", "shape"}`. Units are pixels of the upright photo in `current`. `n` is the number of blocks across the longest side, from 3 to 64. `shape` is `rect` or `ellipse`.

Video face tracks have a box for each frame. They do not go in `job.json`. Local Video Pixelator keeps them in its own saved edits.

## What each kind of tool changes

| Tool action | Change |
| --- | --- |
| Corrects a file (red light, trim) | Write to `edited/`. Set `current` to it, `covered` to `null` and `status` to `new`. Set `boxes` to `null` if the picture size or rotation changed. |
| Makes a new file (frame, cutout) | Write to `edited/`. Add an item with a new `id`, `original: null`, `made_from`, `current` and `status: "new"`. |
| Covers faces | Write to `covered/`. Set `covered` and `status: "covered"`. |
| Finds nothing to cover | Set `covered` to `null` and `status: "clear"`. Delete the item's old file in `covered/` if no other item names it. |
| Saves boxes | Set `boxes`. If the item has a copy or was clear, also set `status: "new"`, because the copy does not have these boxes. Keep `covered`, so that the next copy replaces the same file. |

## Change job.json safely

Two tools can be open on one job. Do these steps for each change:

1. Create `job.lock` in the job folder. The call must fail if the file exists (`O_EXCL` in Python, flag `wx` in Node.js). Write a random value in it.
2. If it exists, wait 50 ms and try again. If its modified time is more than 30 seconds old, a tool stopped during a write. Delete it and try again. Stop after 40 seconds with an error.
3. Read `job.json` again. Change only your fields.
4. Write a temporary file in the job folder. Check that `job.lock` still has your value. Rename the temporary file to `job.json`.
5. Delete `job.lock` if it has your value.

Hold the lock for the change only. Do not hold it during an export or while you wait for the user. On Windows the rename can fail while another program reads the file. Try again for up to 2 seconds.

## How a tool gets the job

The launcher will set the environment variable `PRIVATE_MEDIA_JOB` to the full path of the job folder when it starts a tool from a job. A tool that finds no variable starts as it does today. The launcher does not set it yet, because no tool reads it. That is part of the "Connect the five tools to jobs" step.

The two browser pages that open from disk (Frame Extractor and red light photos) cannot read an environment variable or save to a folder without a prompt. That step must decide how they get and save files.

## Privacy

`job.json` holds source paths, file names and face positions. It stays in the job folder. No tool sends it anywhere. Do not commit a job folder to a repository.
