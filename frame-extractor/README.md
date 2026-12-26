# Frame Extractor (single file)

## Optional smaller copy for Windows

First test your usual files with the browser decoder. For a smaller standalone copy, copy only `index.html` to another folder and name the copy `lean.html`. Open it from disk. Keep that name to disable decoder requests. This saves 16.35 MB per copy. Some phone MOV files, exact frame times and metadata need the decoder. Keep the full package for those files.

Extract individual frames from a video — entirely in your browser. One `index.html` plus a `decoder` folder. No installation, no server, no uploads.

## Privacy guarantee
- Your video is read with `URL.createObjectURL` and decoded locally by the browser. It is **never** uploaded.
- There are **zero** network requests at runtime. JSZip is inlined and the universal decoder is in the `decoder` folder. There is no analytics, no error tracking, no CDN and no font from the network. The fonts are inside `index.html`.
- Works fully offline. Open `index.html` from disk with your network disconnected and it still works.
- Keep the `decoder` folder next to `index.html`. Without it, everything except the universal decoder still works.

## How to verify the privacy claim yourself
1. Open `index.html` in your browser.
2. Open DevTools → **Network** tab, check "Disable cache", and clear the log.
3. Load a video, extract frames, download the zip.
4. The Network tab stays empty (or shows only the local `index.html`). Nothing leaves your machine.

## How it works
Hidden `<video>` → seek to each timestamp → wait for `seeked` (however slow the seek is) + two animation frames (or 50 ms, because a tab in the background gets no animation frames) → `drawImage` onto a `<canvas>` at the video's original resolution → `canvas.toBlob`. Each frame is shown as a thumbnail immediately and kept in memory so you can download it individually, or zip a selection / all of them in-memory with JSZip and save via a generated link.

## Usage
Open `index.html`, drop in a video, set the interval/format, click **Extract frames**. Thumbnails appear live as each frame is captured. When it finishes you can:
- **Download** any single frame with the button on its thumbnail,
- click the thumbnails (or their checkboxes) to select frames, then **Download selected** (one file if you pick one, a `frames_selected.zip` if you pick several),
- or **Download all as ZIP** (`frames.zip`).

### Several videos at the same time
Open Frame Extractor in one tab for each video and start each extraction. A tab continues when you go to another tab or minimize the window. The tabs share the video decoder and the memory of the computer, so each one is slower than one tab alone. Keep each tab open until you saved its frames.

### Pick the best frame
Open **Pick the best frame** to go to one exact frame.
1. Move the slider, use the arrow keys on it, or use the buttons for 1 frame and 1 second. **Actual size** shows each pixel.
2. **Add this frame** puts the frame in the list, selected.
3. **Find the sharpest frames** checks 1 second or 5 seconds around the frame, or the whole video. It shows the 24 sharpest frames, sharpest first. None is selected, because sharp is not always good. You choose.
4. **View large** on a frame shows it in the picker.

- A search checks at most 300 frames. In a long part it takes them at equal distances, and the page tells how many it checked. Then search again around a good frame.
- A new search keeps the frames that you selected. A new extraction keeps the frames that you picked here and selected.
- **Order: Sharpest first** also works for frames at intervals. The percentage compares a frame with the sharpest one in the list. Compare pictures of the same scene only, because a scene with more detail gets a higher number.
- Picked frames have the number of the frame and the exact time in the name, for example `Videotest_frame_0124_4.100s.jpg`. The metadata, the dates and the ways to save are the same as for the other frames.
- WebM, MKV and other types without an MP4 index use the included decoder to read the times of the frames.

Frame files are named after the video, for example `Videotest.mov` gives `Videotest_frame_001_0.00s.jpg`.

Nothing downloads automatically — you choose what to save.

**Save selected to a folder** (Chrome and Edge) writes the frames in a new folder `frameextractor`, next to the movie. A web page cannot see the folder of the movie, so the browser asks you to choose it. The page checks that the folder holds the movie (name, size and date) and writes nothing in another folder. It never replaces a file: a name in use gets a number. A browser cannot set file dates, so these files get the date of the save. The dates in the images are exact, and the ZIP download keeps the file dates.

### With a job
Select a job in the [launcher](../launcher/README.md) and open Frame Extractor there. Select a video of the job, extract the frames, then click **Save selected to job**. The frames go in the `edited` folder of the job with the date of the movie plus the time of the frame. The page then talks to the launcher on your own computer only. The launcher also serves the page if you open it without a job. The zero requests promise above is for the page from disk.

## Video format & codec support
The container (`.mp4`, `.mov`, `.webm`, …) barely matters — the **codec inside** is what counts, and the default path can only decode what your browser's `<video>` element supports:

| Codec | Chrome / Edge | Firefox | Safari |
|-------|:-:|:-:|:-:|
| H.264 / AVC | ✅ | ✅\* | ✅ |
| VP8 / VP9 | ✅ | ✅ | ⚠️ |
| AV1 | ✅ | ✅ | ⚠️ (newer) |
| HEVC / H.265 | ⚠️ (hardware) | ❌ | ✅ |
| ProRes / MJPEG / MPEG-4 ASP | ❌ | ❌ | ❌ |

\* Firefox H.264 relies on a system decoder (fine on Windows/macOS; on Linux it needs system ffmpeg/gstreamer installed).

**Why an iPhone `.mov` may fail in Firefox:** iPhones set to "High Efficiency" record **HEVC/H.265**, which Firefox can't decode. The same file usually works in Safari or Chrome. (Note: simply remuxing to `.mp4` in VLC does **not** help — it keeps the HEVC stream. You must *re-encode* to H.264: `ffmpeg -i in.mov -c:v libx264 -pix_fmt yuv420p out.mp4`.)

When a file won't decode, the tool **parses the file and tells you the exact codec** (e.g. "Detected codec: HEVC / H.265 (hvc1)") instead of failing silently, and offers the universal decoder.

## Metadata
Each saved frame gets all metadata of the movie, but not the pictures inside it. JPEG, PNG and WebP work the same way.

| In the movie | In the frame |
|---|---|
| Capture date and time zone, camera make and model, lens, software, GPS position, altitude and accuracy, title, author, copyright | Standard EXIF fields, where photo programs look |
| XMP | The same XMP fields. Dates get the time of the frame added |
| Every tag that can be read, by its original name | XMP list `movie:Tags` |
| Movie file name, file date, capture date, creation date, modification date, time of the frame | XMP fields `movie:FileName`, `movie:FileModifyDate`, `movie:CaptureDate`, `movie:CreateDate`, `movie:ModifyDate`, `movie:FrameTime` |
| Timed metadata tracks (for example the per-frame data of an iPhone) | The entry that applies at the time of the frame, as exact bytes in `movie:TimedMetadata` |
| All movie, track, codec, color and HDR descriptions, also tags with no known meaning | Exact bytes of the movie header in `movie:Header` (gzip, base64) |

- The date of a frame is the date of the movie plus the time of the frame, with milliseconds. A frame at 0:10 is dated 10 seconds later, so programs can sort the frames by date. The `movie:` date fields keep the original dates of the movie.
- If the movie has only a UTC date, the frame has that UTC date with the time zone `+00:00`.
- The frame has no rotation tag, because the picture is already upright.
- Thumbnails and cover pictures inside the movie metadata are filled with zeros. They would show a face that you cover in the frame later. The movie file does not change.
- The sample index of the movie (the positions of the pictures and sound in the file) is not copied. It has no meaning in an image.
- The frame name starts with the movie name. Files in the ZIP have the file date of the movie plus the time of the frame. A ZIP keeps file dates in steps of 2 seconds, so frames that are close together can have the same file date. The dates in the images are exact. A single download gets the date of the download, because a web page cannot set a file date.
- WebM, MKV and AVI tags are read with the included decoder. Subtitles, cover pictures and attached files in these types are not copied, and the page shows a message.
- If metadata cannot be copied, the page shows a message. This includes the timed metadata of a fragmented MP4, which some recording apps make.

## Universal decoder (opt-in)
If your browser can't decode a file, click **Enable universal decoder**. This loads [ffmpeg.wasm](https://github.com/ffmpegwasm/ffmpeg.wasm) (a WebAssembly build of ffmpeg, 16 MB) from the `decoder` folder and uses it to transcode the video to browser-safe H.264 **entirely on your machine**, with no network connection. This handles HEVC, ProRes, AVI, and most other formats. See [decoder/README.md](decoder/README.md) for its license and source.

Trade-offs: transcoding is slower than native decoding, and the converted video is held in memory.

## Tests
`node tests/app.cjs` opens `index.html` from disk in Chromium. It needs Node.js, Playwright with Chromium, FFmpeg and ExifTool. `node tests/app.cjs "metadata"` runs only the tests with that text in the name. You can give more than one text. It fails if the app makes a network request. GitHub runs all tests on Windows for each change of this folder (`../.github/workflows/frame-extractor.yml`).

## Limitations
- If the browser cannot complete a seek in 30 seconds, extraction stops with an error. The frames before it stay available. The tool never saves a frame from an incomplete seek.
- The default path only decodes codecs your browser's `<video>` element supports (see table above); use the universal decoder for the rest.
- Very long/high-res runs are memory-bound — raise the interval or lower max frames if a tab runs out of memory.

## Credit
Inspired by the privacy model of https://frame-extractor.com — this version removes its third-party error tracking and CDN scripts for a truly zero-network build.

Closing the tab warns if any remaining frame lacks a confirmed folder or job save. A browser download request cannot confirm that a file was written.

Job playback and metadata reads use local byte ranges. Switching movies cancels earlier reads. The universal decoder needs the complete movie and can use more memory.

When you open a job video, choose JPEG or PNG. WebP is available for standalone files only.
