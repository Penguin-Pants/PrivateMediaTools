# Red Light Corrector

## Prepare the app

Download and extract the repository. Install Node.js 22 or later for the packaging step. Run `node packaging/build.mjs` from the extracted repository while online. The builder downloads and verifies the HEIC decoder once. For offline preparation, pass the path to the [pinned decoder archive](https://registry.npmjs.org/libheif-js/-/libheif-js-1.23.5.tgz) to the same command.

Open `dist/red-light-corrector/index.html` in Chrome on Windows 11. You can copy the full `red-light-corrector` folder or extract `dist/red-light-corrector.zip` elsewhere. The packaged app runs without Node.js or an internet connection.

## Correct and export

1. Drop image files anywhere on the page, choose files with **Import files**, or use **Import folder** to include subfolders. The app accepts up to 100 JPEG, PNG or HEIC candidates. Failed images remain in the list so you can retry or clear the batch.
2. Select a photo and compare the previews. Select a mode. Use **Low confidence only** to find cases that need review.
3. Change the controls and select **Apply adjustments** to use them for exports. Choose this photo, checked photos or the whole batch. Save a named preset to reuse the controls later.
4. Select the photos, modes and format to export. For **Checked photos**, use **Select all** or **Select none** in the gallery to check or clear every imported photo, including photos hidden by the filter. Only ready photos are exported. Choose **Original size** to retain the full dimensions. See [File dates](#file-dates) for the difference between **Save to folder** and **Export ZIP**.
5. For ZIP export, a progress bar shows how many photos are in the ZIP. The download button is disabled until the last photo is done. If there is more than one archive, all download buttons appear together. Download each one and extract all parts into the same folder. Names are coordinated across parts. The browser controls completion of the download. The app only reports the handoff.

## Correct videos

1. Prepare the app as above. Install a full [Windows FFmpeg build](https://ffmpeg.org/download.html#build-windows) with `ffmpeg`, `ffprobe`, libx264, libx265 and zscale. Put both executables on PATH, or set `RLC_FFMPEG_PATH` and `RLC_FFPROBE_PATH` to their full paths before launching.
2. In the packaged app folder, run `node launch.mjs`. Open the printed local address in Chrome. Use the **Photos** and **Video** tabs to switch modes. The photo app still opens directly from its HTML file.
3. Drop MOV or MP4 clips onto the Video page. Select a video. Its live preview loads and shows 8 seconds. Change the correction and compare it with the original, see [Live preview](#live-preview). Then select **Apply to an 8-second clip** to check a part of the result, or **Apply to the entire video** to export the video.
4. To export more than one video, check them and select **Export checked**. Choose **Save next to the originals** to save files with the date of the video, or **Prepare downloads** for individual download links. The run continues after an individual file fails. You can cancel the current run or uncheck the successful clips before trying again.
5. Finish downloads before closing the launcher. **Clear videos** removes prepared results for the current page. Close the launcher window or press Ctrl+C in it to shut it down and remove its session directory. The next start removes the directory of a launcher that was stopped by force.

### Live preview

- Each change of a preset or slider shows immediately, also while the preview plays.
- **Original** and **Corrected** switch the picture. The key C does the same. **Split** shows the original on the left and the correction on the right. Drag on the picture to move the line.
- **Custom** brings back the last values that you set with the sliders.
- **Start (seconds)** selects another part of the video.
- **Apply to an 8-second clip** makes a clip in export quality, with sound. It shows below the live preview and is not saved. After a change of the settings, make a new clip.
- **Apply to the entire video** exports the selected video to the selected destination.

The live preview is smaller than the video. It needs graphics acceleration in the browser. Exports work without it.

### Automatic settings for videos

**Automatic natural** is the start value. The app checks 16 frames from the full video and measures the red light in the same way as for photos. Each video gets its own values. **Automatic balanced** and **Automatic aggressive** remove more red.

- The app measures a video at its first preview or export. The sliders then show the values, and the text above them shows the confidence.
- To change the values, move a slider. The change applies only to the selected video, and the other videos stay automatic. **Use shared preset for this video** removes the change.
- **Natural**, **Balanced** and **Aggressive** use the same values for all videos. If you change a slider with one of these presets, the change applies to all videos without an override.
- A video keeps one set of values from start to end, so the correction does not flicker. If the light changes during the video, the confidence is low. The app then corrects for the red light if at least half of the checked frames are red. If fewer are red, it does not change the color.
- A video without a strong red cast keeps its color.

### HDR videos

An HDR video, such as an iPhone recording, stays HDR in the export. The export uses HEVC with 10 bits and keeps the HDR format of the original (HLG or PQ).

- The live preview shows the video in SDR. The export gets the same correction, and its bright parts stay brighter than SDR. On an HDR screen, the export thus looks brighter than the live preview.
- To check the HDR colors, make an 8-second clip. Chrome shows it in HDR if HDR is on in the Windows display settings.
- An NVIDIA graphics card encodes the HDR export if it can. Otherwise the processor does it, which is much slower. The export result says which one did it.
- Dolby Vision data is not kept. The export has the HDR picture without it. Dolby Vision Profile 5 has no such picture and is rejected.
- After a correction, colors that SDR cannot show can become less strong.

The launcher listens only on `127.0.0.1`, on port 18749 by default. Set `RLC_VIDEO_PORT` if that port is in use. Photo preferences saved through the launcher belong to that address. Photo preferences saved from the HTML file belong to its file location. The launcher reads the browser-selected file into a local temporary directory, removes the temporary input after processing and keeps prepared files there until cleared or the launcher closes. A forced process kill can leave a `red-light-video-*` directory in the system temporary folder. No files are sent off the computer.

Video exports of SDR videos use H.264 MP4 and SDR Rec. 709. HDR videos stay HDR, see [HDR videos](#hdr-videos). Audio streams compatible with MP4 are copied. Other audio streams are encoded as AAC. The export keeps source frame timing without forcing a constant frame rate. It keeps source resolution apart from orientation normalization and up to one pixel of padding for odd dimensions. The original files are unchanged.

Video exports keep the metadata of the original. This includes GPS, camera, capture dates, track dates, languages, XMP, tags with unknown names, chapters, subtitles, time code and timed metadata tracks. The app copies tag data byte for byte and needs no extra tool. The export result lists each track that was left out, such as a second video track. If the metadata cannot be copied, the export fails with a message. These items change:

- The picture is stored upright, so the rotation flag is not set. Positions inside timed metadata tracks still refer to the original orientation.
- Fields that describe the encoding, such as codec, size and bitrate, describe the new file.

Kept metadata can show where and when a video was made. Think about this before you share an export.

The app processes one video at a time. It accepts up to 100 files, with a limit of 8 GiB per file. Prepared results share a 32 GiB session limit. Use folder export to release temporary outputs as the batch runs. Severe red illumination can still leave color missing.

## Work on a job

Select a job in the [launcher](https://github.com/Penguin-Pants/PrivateMediaTools/tree/main/launcher) and open Red Light Corrector there. The photos or videos of the job load without an import. A job can have more than 100 photos. **Next photos** then opens the next group.

1. Check only the files that need a correction.
2. Click **Save to job** for photos. For videos, choose **Save to the job** and click **Export checked**.

The corrected file goes in the `edited` folder of the job, and the next tool opens it. The original does not change. If you correct the file again, the app starts from the original and replaces the first result. With more than one mode, the first mode is the photo of the job. The others are added as new photos.

Presets that you saved in the page from disk do not show here, because the browser keeps them for each address.

## File dates

A saved file gets the date when the photo or video was taken. If the source has no such date, it gets the modified date of the source. A browser cannot set file dates, so the way you save matters:

| How you save | File date |
| --- | --- |
| **Save to folder** in the app that `node launch.mjs` starts | Capture date. On Windows, "Date created" is also set |
| **Save next to the originals** for videos | Capture date. On Windows, "Date created" is also set |
| **Export ZIP** | Capture date, after you extract the files |
| **Save to folder** in the app opened from `index.html` | Export date |
| **Prepare downloads** for videos | Download date |

The app that `node launch.mjs` starts saves in a new folder `redlightcorrector`, next to the originals. A web page cannot see the folder of the originals, so before the first save a folder window opens and you choose the folder that holds them. If you do not see the window, press Alt+Tab. **Cancel** closes the window, and the next save opens a new one. The app checks that the folder holds the file (name, size and date). It keeps the choice until you use a file from another folder, and then it asks again. The app saves nothing in a folder that you did not choose. Set `RLC_OUTPUT_DIR` to use one fixed folder with no window and no subfolder. It never replaces a file. It adds a number to the name if the name is in use.

## Photo privacy and limits

The app processes images in memory with a local worker. It has no telemetry or remote services, and sends exports only to the launcher on the same computer when you use it. Original files are opened for reading only. Saved exports include GPS, so think about this before you share them. Browser-managed temporary files and downloads follow Chrome and Windows behavior.

Only preferences and up to 50 presets are kept in local storage. Moving the app folder, changing profiles or clearing browser data can remove access to them. If storage is blocked, preferences last for the session.

JPEG export flattens transparency onto white. PNG retains alpha. Exports use the color space supplied by Display P3 Canvas. The app uses HEIC ICC profiles when Chrome can apply them and recognizes SDR sRGB and Display P3 NCLX profiles. Other HEIC color and HDR cases can shift in color and are reported. Review output before relying on color or metadata. The probe and development tests do not establish support for all iPhone cameras and metadata variants.

Exports keep EXIF, GPS, maker notes, XMP, IPTC and comments. The app reports each item that it leaves out. These items change:

- Rotation, size and color space describe the new image. The embedded thumbnail shows the corrected image.
- Depth maps, HDR gain maps and content credentials (C2PA) are left out, because they describe the original pixels.
- A JPEG made from a PNG has no PNG time, resolution or compressed text fields.

Images above 50 megapixels or 128 MiB are rejected by this build. ZIP volumes are limited to 256 MiB. A single encoded file above that limit needs the folder destination or a smaller export. Natural, Balanced and Aggressive use different correction strengths. Confidence is a heuristic. Missing color information may be unrecoverable.
