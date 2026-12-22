# Media Sorter

Look at each photo and video of a batch. One key keeps it and one key rejects it. Similar photos are together, with the sharpest first. You make each choice.

It runs on your computer only. It never changes, moves or deletes a photo or video.

![Media Sorter with synthetic pictures](docs/media-sorter.png)

## Start

1. Install Python 3.10 or newer.
2. Open a terminal in this folder and run `python -m pip install -r requirements.txt`. If Bulk Speed Pixelator already works, skip this step.
3. Select a job in the launcher and open **Media Sorter**. Or double-click `media-sorter.pyw` and choose a folder.

You can start before all files are ready. The tool prepares them in the background, in date order.

## Keys

| Key | Action |
| --- | --- |
| `K` | Keep, then go to the next file that is not decided |
| `X` | Reject, then go to the next file that is not decided |
| `O` | Keep only this photo and reject the others of its group |
| `Z` or `Ctrl`+`Z` | Undo the last choice |
| `←` `→` | Move without a choice |
| `Space` | Zoom a photo to its real pixels, or play and pause a video |

Click a photo to zoom at that point. Move the mouse to see other parts. In a group, the next photo shows the same part.

## Result

- **In a job:** the other tools skip the rejected files. The files stay in the job folder. A file that you did not decide is not skipped.
- **In a folder without a job:** your choices are saved in `%LOCALAPPDATA%\PrivateMediaTools\sort-choices`. **Copy kept files** copies the kept files to the folder `kept`, compares each copy with its source and keeps the file dates. It uses the files in the folder only, not its subfolders. A copy from an earlier time stays, also if you reject the file later.

Each choice is saved at once. You can stop at any time and continue later. To change a choice, select **Rejected** or **Kept** under **Show**.

## Groups

Photos are in one group if one of these is true:

- They were taken 1 second or less after each other.
- They were taken 10 seconds or less after each other and look the same. Such a group covers 30 seconds at most.

The capture date comes from the photo. A photo without a capture date is only in a group if it looks the same as the photo before it. Videos are never in a group.

## Limits

- "Sharpest" compares the edges in the clearest parts of each photo. It does not know if eyes are open or if the face is in focus. Look at the photo before you decide.
- Videos play in the browser. HEVC videos from an iPhone need a browser and a graphics card that can play HEVC. You can keep or reject a video that does not play.
- Videos have no small picture in the row at the bottom.

## Test

```text
python -m unittest discover -s tests -v
node tests/sorter.e2e.cjs
```

The last test needs Node.js, Playwright with Chromium and FFmpeg.
