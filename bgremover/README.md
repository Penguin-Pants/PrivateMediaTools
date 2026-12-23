# BGremover

BGremover removes the background from an image. All processing runs on your own machine. No image is uploaded to a server.

The idea and the interface follow [bg-gone](https://bentossell.com/bg-gone/) by [Ben Tossell](https://bentossell.com). This repository is a separate, original implementation. It uses the same class of open model (BiRefNet lite, MIT license) through [transformers.js](https://github.com/huggingface/transformers.js).

BGremover has two parts:
- A browser app. The page runs in your browser. A small local server on your computer does the processing.
- A CLI tool.

## Setup

Requires [Node.js](https://nodejs.org) 20.15 or later. Setup is the only step that needs a network connection. It downloads a model file of about 224 MB.

**Windows:** double-click `Start BGremover.cmd`. The first start does the setup. Later starts only open the app, unless an update or an interrupted setup makes the setup necessary again.

**All systems:**

```
npm ci
npm run setup
```

Setup downloads the model to `models/`. It uses one fixed model revision and checks the SHA-256 of each file. A file that does not match is not installed. You can run setup again to repair the files.

To use BGremover on a computer with no network connection, do the setup on a computer with the same operating system. Then copy the full `bgremover` folder.

## Browser app

On Windows, double-click `Start BGremover.cmd`. On other systems, run:

```
npm start
```

The app opens at `http://localhost:3000/`. Only your own computer can open it. Keep the terminal window open while you use the app. To use a different port, set the `PORT` environment variable.

Opening `web/index.html` directly from disk (a `file://` URL) does not work. The page needs the local server.

**Manual use**
1. Start the app.
2. Drop an image on the page, or click the drop zone to choose a file.
3. Wait for the status line to show the result size and time.
4. Click **Save**. BGremover saves `<name>-no-bg.png` with the date of the photo in a new folder `bgremover`, next to the image. A web page cannot see the folder of the image, so at the first save a folder window opens and you choose the folder that holds the image. BGremover checks that the folder holds the image (name, size and date). It keeps the choice until you save an image from another folder, and then it asks again. It never replaces a file. It saves nothing in a folder that you did not choose. To use one fixed folder with no window and no subfolder, set the `BGREMOVER_OUTPUT_DIR` environment variable.

**Download PNG** gives the same image, but the browser sets the file date to the time of the download.

**Fix edges**

Use this when hair, a hand or another edge is wrong.
1. Click **Fix edges** below the cutout.
2. Paint with **Bring back** to get a removed part back. The removed parts of the photo show weakly behind the cutout.
3. Paint with **Remove** to erase a part that must go.
4. **Undo** (or Ctrl+Z) takes back the last stroke. You can take back all strokes.
5. Click **Save**. **Done** closes the brush and keeps your repairs.

For fine work, use the **Zoom** slider, or turn the mouse wheel while you hold Ctrl. The brush keeps its size on the screen, so a larger zoom gives a finer brush. The wheel and the scroll bars move an enlarged photo.

A repaired cutout keeps the metadata and the date of the photo. The brush is not available with a filled background (`bg`).

**With a job**

Select a job in the [launcher](../launcher/README.md) and open BGremover there. Select a photo in the list. **Save** then puts the cutout in the `edited` folder of the job and adds it to the job as a new photo.

**Automated use**

Add query parameters to the URL to process an image without clicking anything:
- `?src=<image-url>` loads and processes that image on page load. An image on another server needs a network connection.
- `&bg=white`, `&bg=black`, `&bg=<css-colour-name>` or `&bg=<hex-without-the-hash>` fills the background with a solid colour instead of leaving it transparent.

Example: `http://localhost:3000/index.html?src=https://example.com/photo.jpg&bg=white`

The page exposes a fixed set of elements and behaviour for automation:
- The cutout renders into `canvas#cv`.
- `#status` reads `WxH · Ns` when the cutout is done, or starts with `failed` if it could not process the image.
- Click `#save` to save the result with its dates (the server asks for the folder at the first save, so set `BGREMOVER_OUTPUT_DIR` in a test), or `#dl` to download `<name>-no-bg.png`. After a save, `#status` starts with `Saved:`.
- `document.querySelector('#cv').toDataURL('image/png')` gives only the pixels, with no metadata.
- The local server runs the model on your CPU. The first image after a start takes longer, because the model must load.

## CLI tool

Do the setup first.

```
node bin/bgremover.mjs photo.jpg
node bin/bgremover.mjs a.jpg b.png --bg white --out ./cut
```

- `bgremover <image...>` writes `<name>-no-bg.png` in a new folder `bgremover` next to each input file. It never replaces a file. If the name is in use, it adds a number, for example `photo-no-bg (2).png`.
- `--bg <color>` fills the background with a solid colour (name or hex) instead of alpha.
- `--out <dir>` writes all output files to this folder instead.

Processing runs on the CPU. Expect several seconds to tens of seconds for each image, depending on your computer.

## No hidden background

Transparent pixels in a PNG file can still have a color, and other programs can show it. BGremover removes these colors from each cutout: from **Save**, **Download PNG**, a job and the CLI. Soft edges keep only the color that is visible. A cutout from before this change can still contain the background. Make it again before you share it.

The maker notes of some cameras contain a small preview of the full photo. BGremover keeps maker notes, so that preview stays in the cutout. iPhone maker notes have no known preview.

## Metadata and dates

A cutout keeps the EXIF data (with GPS position and maker notes), XMP, IPTC and comments of the photo. **A cutout that you share can show where and when the photo was taken.**

These items change, because they describe the old pixels:
- Rotation, size and color space agree with the cutout.
- Preview images are removed, because they still show the background. A preview inside maker notes stays.
- Extended XMP, depth maps, gain maps and content credentials (C2PA) are not copied.

The file date is the date when the photo was taken. If the photo has no such date, it is the modified date of the photo. On Windows, "Date created" gets the same treatment.

## How it works

Both parts use the `background-removal` pipeline from [`@huggingface/transformers`](https://www.npmjs.com/package/@huggingface/transformers) with the [`onnx-community/BiRefNet_lite-ONNX`](https://huggingface.co/onnx-community/BiRefNet_lite-ONNX) model. Both run the full-precision (fp32) model in Node on the CPU and share the code in `lib/`. They use [`sharp`](https://sharp.pixelplumbing.com/) to read and write images.

The model does not run inside the browser. A browser stops it with an error, because the model needs more GPU buffers for one step than Chrome allowed in our tests (11, limit 10), and more than the 4 GB of memory that a browser tab can use on the CPU.

The browser app and the CLI do not download code or model files. Only `npm ci` and `npm run setup` do. No part of this tool uploads an image or a result.

## Tests

```
npm test
```

`tests/save.test.mjs` checks the file dates. The other tests block the network, then make a cutout with the CLI and with the browser app. One test paints with the edge brush. They use a stub model. To use the installed model, set `BGREMOVER_REAL_MODEL=1`. The browser test needs [Playwright](https://playwright.dev) on `NODE_PATH`.
