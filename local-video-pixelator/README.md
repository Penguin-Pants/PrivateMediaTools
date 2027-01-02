# Local Video Pixelator

A local FastAPI application for reviewing and pixelating faces in MP4 and MOV files. Use desktop Chrome or Edge. No account, external service, CDN or model download is needed at runtime.

## Portable Windows app (recommended)

1. Download **Local-Video-Pixelator-Windows-x64.zip** from [GitHub Releases](https://github.com/Penguin-Pants/PrivateMediaTools/releases) when available. Choose the Windows asset instead of GitHub’s source archive.
2. Use **Extract All** to a short path such as `C:\Apps`. Keep the entire folder together.
3. Double-click **Local Video Pixelator.exe**. The startup indicator closes when the local server is ready. Chrome or Edge opens automatically. Create a desktop shortcut to the EXE if desired.

Requires 64-bit Windows 10 or 11 on Intel or AMD and Chrome or Edge. The ZIP includes Python, its libraries, FFmpeg, FFprobe, ExifTool and the detector. It needs no installer, admin rights, internet or update service. The executable is unsigned. Verify the SHA-256 against the release checksum and follow your Windows security policy. To remove the app, wait for idle shutdown and delete the extracted folder.

The portable workflow builds a ZIP and SHA-256 file for PRs, manual Actions runs and published releases with a tag that starts with `local-video-pixelator-`. The runs do not keep the ZIP, because stored builds fill the GitHub storage of a private repository. For a test build, use the build commands below. Release assets are attached after Windows verification.

### Update an existing portable installation

Close the app and allow five minutes for idle shutdown. Extract the full ZIP of the new version to a new folder, then start **Local Video Pixelator.exe** there. In the launcher, choose the new program. Saved edits and scans stay, because they are not in the app folder. Delete the old folder when the new version works. Do not copy single files over an old version.

### Package maintenance

On Ubuntu 24.04 with Python 3.12, create an isolated build environment and run:

```sh
python3 -m venv .build
.build/bin/python -m pip install ziglang==0.13.0
.build/bin/python packaging/windows/build.py
```

Builds go to `dist/`. The builder verifies downloads from NuGet and npm and installs hash-pinned Windows wheels from PyPI. Update `packaging/windows/wheels.lock` with dependency changes. The ZIP contains the Python license, wheel licenses, face model licenses, ExifTool notices and FFmpeg GPL notices. FFmpeg tools and libraries come from [TqkLibrary FFmpegBuild](https://github.com/tqk2811/FFmpegBuild). See the packaged FFmpeg README for build information.

## Windows installation from source

1. Install 64-bit [Python 3.12](https://www.python.org/downloads/windows/) with the Python launcher, pip and Tcl/Tk enabled.
2. Install FFmpeg 7.1 or later with FFprobe. In PowerShell, run `winget install --id Gyan.FFmpeg --exact`. Alternatively, use the [Windows builds linked by FFmpeg](https://ffmpeg.org/download.html#build-windows), extract the archive and add its `bin` directory to your user Path.
3. Download the 64-bit Windows executable from [ExifTool](https://exiftool.org/). Extract the entire archive to a permanent folder such as `C:\Tools\ExifTool`. Rename `exiftool(-k).exe` to `exiftool.exe`. Leave `exiftool_files` beside it. In **Edit environment variables for your account**, edit **Path** and add the folder containing the executable.
4. Open a new PowerShell window in this project folder and run the following commands.

```powershell
ffmpeg -version
ffprobe -version
exiftool -ver
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

For installation without internet, prepare the installers and a wheel directory on a connected machine with the same OS, architecture and Python version. Run `py -3.12 -m pip download --only-binary=:all: -r requirements.txt -d wheels`. Transfer the files and add `--no-index --find-links wheels` to the pip install command.

## Start

```powershell
.\.venv\Scripts\python.exe app.py
```

The launcher opens the browser at `local-video-pixelator-index.html`. If the editor does not open, check that Chrome or Edge is enabled and restart Pixelator. The server binds to 127.0.0.1 on a random port and checks the origin and session key. After five minutes without activity outside a running job or scan queue it exits and discards the session report. Closing the browser alone does not stop a job.

On Linux, use a graphical session with Tk, FFmpeg 7.1+, ExifTool and the OpenCV runtime libraries installed. Create the environment with `python3.12 -m venv .venv`, run `source .venv/bin/activate`, then `python -m pip install -r requirements.txt`. Launch with `python app.py`.

## Review and export

1. Click **Open video** and choose one MP4 or MOV. Pixelator scans it and opens it. Choose more than one file to scan them all first, see [Scan several videos](#scan-several-videos). Only the chosen files are scanned. Keep them in place during the session.
2. Review the timeline. Use the frame buttons for precise edits. Playback is a silent JPEG preview and can run slower than real time. HDR colors in the preview are approximate.
3. **Face tracks** shows every face with its image, number, color and both times. Every clear face starts enabled. Clear the checkbox to expose that track. **Select all** and **Select none** change every face, including the possible faces. Click **Start** to show the first covered frame. Click **End** to review the first frame after coverage stops, or the final frame when coverage reaches the end. Click a face or its numbered lane under the seek bar to highlight both without moving the video. In the preview, each face in the list has a frame with its number and color. A solid frame is pixelated and a dashed frame is visible. The frames are not in the exported video. **Hide frames** removes them from the preview. To cover a miss, choose **Add box** and drag over the face. For a one-frame correction, leave the box in place or click **Undo box** to remove it. To follow a missed face, draw a snug box, set **Track through frame** to the last frame you want included and click **Track forward**. Preview the result and use **Undo tracked box** to restore the seed. Tracking may stop early if the subject disappears. The most recent box becomes a padded face track you can toggle. If a face is right at first and the box is on something else later, go to the first wrong frame, click the face in the picture and click **Stop Face … here**. The face stays pixelated before that frame. The rest becomes a new face that is switched off. If the box is right again later, select that new face, go to the frame and click **Start Face … here**. **Undo stop or start** joins the two parts again. To cover the real face after the stop, use **Add box** and **Track forward**. Choose **Hide images** to remove the face images from the screen and from memory. They come from the original video on this device and are never saved.
   **Possible faces** holds the finds that never looked clearly like a face, such as bricks, a ball, a sleeve or the back of a head. They start visible, without pixelation. A real face that is turned away or partly covered can be among them, so click **Show** and check their images before you export. Select a checkbox to cover one of them, or the checkbox next to **Possible faces** to cover all. The export question tells you how many stay visible. They add no amber marks. Edits that were saved with an older version keep the old list. Click **Delete saved data** and open the video again to get the two lists.
4. Adjust **Smallest block** in source pixels. Larger faces get larger blocks automatically, with at most 12 blocks along the longest side of a box (about 8 across the face). Click **Export video**. With no enabled boxes, the app copies the file byte for byte. Cancel discards unfinished output.
5. Find the result in the original video's `pixelated/` subfolder with the same filename. Existing outputs are never replaced. Review metadata differences before opening another video.

**With a job:** select a job in the [launcher](../launcher/README.md) and open Pixelator there. Select the video in the list next to the job name. The copy goes in the `covered` folder of the job. A second export replaces the first one. With no enabled boxes, Pixelator marks the video as checked and makes no copy.

### Scan several videos

1. Choose more than one file in the **Open video** window. For a job, click **Scan … videos** next to the video list. This adds all videos of the job that are not checked yet.
2. Pixelator scans the videos one after another. The bottom of the window shows the progress.
3. Choose a video with the text **ready to review** in the list at the top left. It opens without a new scan. You can review and export it while the other videos scan. A video with the text **waiting** also opens. Pixelator then scans it first and holds the queue.
4. **Stop scanning** keeps the finished scans. Click **Scan … videos** to continue. If a scan failed, choose the video in the list to see the reason.

Pixelator keeps the result of each finished scan on this device, also after you close it. The same video does not scan again, unless the face detection changed in an update. Leave the Pixelator page open during a long queue. Without an open page, Pixelator closes five minutes after the last scan, but the finished scans stay.

Each lane shows where a face is covered, including predicted boxes between sightings. Amber marks on a lane indicate uncertainty for enabled tracks. Use **Next problem** to select the face and see the face number, reason and frame range. Warnings describe the underlying estimate and can remain after a manual correction. Check the preview and the exported file. An entirely missed face may have no warning.

![Synthetic review example](docs/editor-dark.png)

**Review every video before sharing.** Detection can miss profiles, occlusions and faces under about 40 pixels wide in 4K video. It can also cover an object that looks like a face. Most of these are in **Possible faces** and start visible. Clear a track to uncover it. Tracks can swap when faces cross. The tracker follows image features between detections and checks recent frames for late detections (up to two seconds or 95 earlier frames). It can follow motion for longer than two seconds. If the box no longer looks like the face and lies still on the background for one second, the track ends. A turned head that stays still can lose its box this way, so check those moments. If it loses visual evidence, it holds the last mask for up to two seconds and interpolates if the face returns in time. Abrupt scene changes reset tracking. A held mask can miss a moving face or cover the background. Pixelation is not a guarantee of anonymity. Audio, GPS coordinates, cover art and identifying metadata are intentionally retained.

## Fidelity and limits

- PyAV edits native planar YUV samples. Only detection and preview use upright RGB. Export maps boxes back to the stored orientation. Chroma samples can span adjacent pixels along a box edge.
- Edited exports support progressive H.264, HEVC, AV1 and VP9 in planar formats. The video is re-encoded with the same codec at the original's average video bitrate, so the copy is about the same size (usually within 5%). This is a second lossy encode: pixels outside the boxes are close to the original but not identical. Unsupported combinations, including ProRes, interlaced content and multiple primary video streams, can fail. The app does not silently transcode to another codec. Edited exports initially budget three times the source size plus 16 MiB. Stage checks use the actual free space. Temporary metadata and the system temporary directory also need space.
- With an NVIDIA card and a current driver, H.264 (8-bit 4:2:0) and HEVC (8-bit and 10-bit 4:2:0, including HLG) are encoded on the card with NVENC. The export step then reads **Applying pixelation with the graphics card**. If the card fails, or its copy does not pass a check, the app starts the encode again on the processor. Other formats, and HEVC with static HDR10 mastering or light-level data, always use the processor. Pixelation and all checks are the same on both paths.
- FFmpeg cannot write the sample description of Apple timed-metadata tracks (`mebx`: Live Photo still-image time, camera data). After the remux, the app copies each lost track header (sample description, media handler, media header) back from the original. The track samples stay as FFmpeg copied them, and the payload check confirms they match.
- The app checks frame count, every presentation timestamp, average rate, time base, frame dimensions, sample aspect ratio, pixel format, color tags, quarter-turn rotation and the final sample span before publishing. Variable timing is retained. The final frame duration uses the original sample count and exact average rate when a MOV edit list rounds the playback duration. A mismatch fails that file. Arbitrary display matrices and mirrored transforms are unsupported.
- HEVC carries forward static HDR10 mastering and light-level data from the first frame and keeps HLG tags. Dolby Vision dynamic metadata may be dropped. Use sources with a compatible base layer. Dynamic HDR metadata and Dolby Vision-only playback are not guaranteed.
- FFmpeg maps source streams, substitutes the edited video and stream-copies the rest, including audio, subtitle, timecode and data tracks. It copies chapters and metadata. The app verifies the stream layout, copied packet payloads, packet timing, audio priming and chapter table. Some private tracks cannot be remuxed.
- After the remux, the app replaces the tags and dates that FFmpeg wrote with the exact bytes of the original. This covers QuickTime Keys, ItemList, UserData, XMP, private tags and all track dates. Tags with unknown names survive, and FFmpeg adds no tags of its own. Preview images that a camera stored next to the tags are left out, because they show the picture before the edit. Cover art is kept. The comparison shows extracted tag differences, including container-generated fields, sizes and paths. Differences are held in a private temporary SQLite database and displayed in pages of 100. Frame times and face tracks still grow with clip length.
- Before encoding, a reference mosaic checks every plane. After encoding, a luma comparison flags missing edits on textured areas. The report counts frames where verification is inconclusive, including small or flat areas. These checks cannot identify the intended person.
- Modified time is restored. Windows creation time uses SetFileTime on supported filesystems. Linux generally cannot set creation time. macOS uses SetFile when available and requires the developer tools. Non-Windows output requires a filesystem supporting hard links for safe publication.

## Validation

With the virtual environment active and both external tools on Path, run `python -m unittest discover -s tests -v`. The integration tests generate short synthetic videos using FFmpeg with libx264 and libx265. Check the test summary for skipped integration tests. With Playwright installed on the test machine, run `PYTHONPATH=. BROWSER=/path/to/browser python tests/browser_tracks.py` to check the face panel, lanes and images. See [the recorded results](docs/face-tracks-check.md).

The full-range sparse model in `models/` comes from the MediaPipe 0.10.21 distribution, under the accompanying Apache 2.0 license. The pinned package provides its CPU graph. `face_detection_yunet_2023mar.onnx` is the YuNet model from [OpenCV Zoo](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet), under the MIT license in `models/YuNet-LICENSE`. Its SHA-256 is `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`. OpenCV runs it on the CPU at up to 1920 pixels on the longest side. YuNet finds small faces and BlazeFace adds faces that YuNet misses.

## Development

See the [Codex reliability implementation plan](docs/pixelator-reliability-plan.md) and its validation record.

### Local recovery

Select **Save edits** to save without exporting. Check for **Edits saved on this
device** before closing Pixelator. If a save fails, keep the editor open, check
the available disc space and try **Save edits** again. Reopen the same original
movie on this device to resume after scanning. Pixelator also saves automatically
after edits and before export. The saved project includes face boxes,
selections, tracking corrections, block size and timeline position under
`%LOCALAPPDATA%\Pixelator\Projects` on Windows or `~/.local/share/Pixelator/Projects`
on Linux. The result of each finished scan is in the same folder: frame times, face
positions and warnings, without names, tags or images. The file contents identify the movie. Identical copies share the same
project. These local files contain sensitive tracking positions. They stay until
you choose **Delete saved data** or remove the Projects directory with the app
closed. **Delete saved data** removes the scan and the edits of the open video, so
that video scans again next time. Deleting a snapshot keeps the current session open. The next edit or
export saves a new snapshot. A failed save leaves the in-memory edits available.

Complex exports first test the copied tracks with a blank picture. Pixelator
preserves the source movie clock and restores compatible timing tables only for
matching samples. If a copied track still fails verification, Pixelator can
retry assembly once without repeating pixelation. After a failure, **Save
diagnostic report** downloads a local JSON file. It can include frame counts,
timing values and differences. It excludes names, paths, tags, images and sound.
Review it before sharing.
