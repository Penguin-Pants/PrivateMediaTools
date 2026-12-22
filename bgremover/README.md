# BGremover

BGremover removes the background from an image. All processing runs on your own machine. No image is uploaded to a server.

The idea and the interface follow [bg-gone](https://bentossell.com/bg-gone/) by [Ben Tossell](https://bentossell.com). This repository is a separate, original implementation. It uses the same class of open model (BiRefNet lite, MIT license) through [transformers.js](https://github.com/huggingface/transformers.js).

BGremover has two parts:
- A browser app. It runs in your browser tab, on your GPU.
- A CLI tool. It runs in Node, on your CPU.

## Setup

Requires [Node.js](https://nodejs.org) 20 or later. Setup is the only step that needs a network connection. It downloads about 340 MB of model files.

**Windows:** double-click `Start BGremover.cmd`. The first start does the setup. Later starts only open the app.

**All systems:**

```
npm ci
npm run setup
```

Setup copies the browser runtime to `web/vendor/` and downloads the model to `web/models/`. It uses one fixed model revision and checks the SHA-256 of each file. A file that does not match is not installed. You can run setup again to repair the files.

To use BGremover on a computer with no network connection, do the setup on a computer with the same operating system. Then copy the full `bgremover` folder.

## Browser app

On Windows, double-click `Start BGremover.cmd`. On other systems, run:

```
npm start
```

The app opens at `http://localhost:3000/`. Only your own computer can open it. Keep the terminal window open while you use the app. To use a different port, set the `PORT` environment variable.

Opening `web/index.html` directly from disk (a `file://` URL) does not work. Browsers do not let such a page load the model files.

**Manual use**
1. Start the app.
2. Drop an image on the page, or click the drop zone to choose a file.
3. Wait for the status line to show the result size and time.
4. Click **Download PNG**.

**Automated use**

Add query parameters to the URL to process an image without clicking anything:
- `?src=<image-url>` loads and processes that image on page load. An image on another server needs a network connection.
- `&bg=white`, `&bg=black`, `&bg=<css-colour-name>` or `&bg=<hex-without-the-hash>` fills the background with a solid colour instead of leaving it transparent.

Example: `http://localhost:3000/index.html?src=https://example.com/photo.jpg&bg=white`

The page exposes a fixed set of elements and behaviour for automation:
- The cutout renders into `canvas#cv`.
- `#status` reads `WxH · Ns` when the cutout is done, or starts with `failed` if it could not process the image.
- Read the result with `document.querySelector('#cv').toDataURL('image/png')`, or click `#dl` to download `<name>-no-bg.png`.
- The model runs in a Web Worker, off the main thread. Headless Chrome can poll `#status` while it waits. Launch Chrome with `--enable-unsafe-webgpu` for GPU support in headless mode.

A GPU with WebGPU support processes an image in a few seconds. The page does not work without WebGPU, because the model needs more memory than a browser can use on the CPU. Use the CLI on such a computer.

## CLI tool

Do the setup first.

```
node bin/bgremover.mjs photo.jpg
node bin/bgremover.mjs a.jpg b.png --bg white --out ./cut
```

- `bgremover <image...>` writes `<name>-no-bg.png` next to each input file.
- `--bg <color>` fills the background with a solid colour (name or hex) instead of alpha.
- `--out <dir>` writes all output files to this folder instead.

Processing takes longer than the browser app, since the CLI runs on CPU only; expect on the order of several seconds to tens of seconds per image depending on your machine.

## How it works

Both parts use the `background-removal` pipeline from [`@huggingface/transformers`](https://www.npmjs.com/package/@huggingface/transformers) with the [`onnx-community/BiRefNet_lite-ONNX`](https://huggingface.co/onnx-community/BiRefNet_lite-ONNX) model. The browser app loads a half-precision (fp16) copy of the model on the GPU through WebGPU, or the full-precision (fp32) copy if the GPU does not support fp16. The CLI loads the full-precision (fp32) copy on the CPU, using [`sharp`](https://sharp.pixelplumbing.com/) for the optional solid-background fill.

The browser app and the CLI do not download code or model files. Only `npm ci` and `npm run setup` do. No part of this tool uploads an image or a result.

## Tests

```
npm test
```

The tests block the network, then make a cutout with the CLI and with the browser app. They use a stub model. To use the installed model, set `BGREMOVER_REAL_MODEL=1`. The browser test needs [Playwright](https://playwright.dev) on `NODE_PATH`.
