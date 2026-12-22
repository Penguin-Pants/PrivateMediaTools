// Browser tests. They open index.html from disk (file://), as a user does.
// Needs: Node.js, Playwright with Chromium, FFmpeg, and npm for the decoder files.
// Set FE_DECODER_DIR to a folder with ffmpeg-core.js and ffmpeg-core.wasm to skip the npm download.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { chromium } = require("playwright");

const PAGE = pathToFileURL(path.join(__dirname, "..", "index.html")).href;
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "frame-extractor-"));
const ffmpeg = (...args) => execFileSync("ffmpeg", ["-v", "error", "-y", ...args]);

// Each frame shows its own number as black and white columns, so a test can
// read which frame was saved. All frames depend on the first, so seeks are slow.
function numberedVideo(name, size, seconds, codec) {
  const file = path.join(tmp, name);
  ffmpeg("-f", "lavfi", "-i", `color=black:s=16x16:r=60:d=${seconds},format=gray,` +
    `geq=lum='if(bitand(N,pow(2,floor(X))),235,16)',scale=${size}:flags=neighbor,format=yuv420p`,
    ...codec, "-g", "9999", file);
  return file;
}

function decoderDir() {
  if (process.env.FE_DECODER_DIR) return process.env.FE_DECODER_DIR;
  execFileSync("npm", ["pack", "@ffmpeg/core-st@0.11.1", "--silent"], { cwd: tmp, shell: process.platform === "win32" });
  execFileSync("tar", ["xzf", "ffmpeg-core-st-0.11.1.tgz"], { cwd: tmp });
  return path.join(tmp, "package", "dist");
}

async function main() {
  const slow = numberedVideo("slow.webm", "2560:1440", 5,
    ["-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "8", "-threads", "4", "-auto-alt-ref", "0", "-b:v", "4M"]);
  const small = numberedVideo("small.webm", "320:192", 1, ["-c:v", "libvpx", "-deadline", "realtime"]);
  const hevc = numberedVideo("hevc.mov", "320:192", 1, ["-c:v", "libx265", "-x265-params", "log-level=none", "-tag:v", "hvc1"]);
  const longHevc = numberedVideo("long.mov", "1280:720", 10, ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=none", "-tag:v", "hvc1"]);
  const broken = path.join(tmp, "broken.mov");
  fs.writeFileSync(broken, "not a video");
  const decoder = decoderDir();

  const browser = await chromium.launch();
  const test = async (name, options, run) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    const requests = [], errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await context.route(/^https?:/, async (route) => {
      const url = route.request().url();
      requests.push(url);
      const body = fs.readFileSync(path.join(decoder, path.basename(url)));
      if (options.tamper === path.basename(url)) body[body.length - 1] ^= 1;
      await route.fulfill({ body, headers: { "access-control-allow-origin": "*" } });
    });
    await page.goto(PAGE);
    await run(page, requests);
    assert.deepEqual(errors, []);
    await context.close();
    console.log("ok - " + name);
  };
  const load = async (page, file) => {
    await page.setInputFiles("#fileInput", file);
    await page.waitForFunction(() => __fe.loaded, null, { timeout: 60000 });
  };
  const savedFrames = (page) => page.evaluate(() => Promise.all([...document.querySelectorAll("#grid img")].map(async (img) => {
    await img.decode();
    const canvas = Object.assign(document.createElement("canvas"), { width: 16, height: 1 });
    const ctx = canvas.getContext("2d");
    let number = 0;
    for (let bit = 0; bit < 10; bit++) {
      ctx.drawImage(img, (bit + 0.5) * img.naturalWidth / 16, img.naturalHeight / 2, 1, 1, bit, 0, 1, 1);
      if (ctx.getImageData(bit, 0, 1, 1).data[0] > 128) number |= 1 << bit;
    }
    return number;
  })));
  const notice = (page, pattern) => page.waitForFunction(
    (source) => new RegExp(source).test(document.querySelector("#noticeMsg").textContent), pattern.source, { timeout: 90000 });

  try {
    await test("a slow seek saves the frame that was asked for", {}, async (page, requests) => {
      await load(page, slow);
      await page.fill("#interval", "1.505");   // the middle of a frame, away from rounding
      await page.click("#extractBtn");
      await page.waitForFunction(() => /^(Done|Error)/.test(document.querySelector("#status").textContent), null, { timeout: 90000 });
      assert.deepEqual(await savedFrames(page), [0, 90, 180, 270]);
      assert.deepEqual(requests, [], "the default path makes no network request");
    });

    await test("Cancel stops during a slow seek and saves no wrong frame", {}, async (page) => {
      await load(page, slow);
      await page.evaluate(() => {   // a seek that never completes
        Object.defineProperty(__fe.video, "currentTime", { set() {}, configurable: true });
      });
      await page.click("#extractBtn");
      await page.waitForTimeout(600);   // longer than the old 200 ms limit
      assert.equal(await page.locator("#grid img").count(), 0);
      await page.click("#extractBtn");
      await page.waitForFunction(() => document.querySelector("#extractBtn").textContent === "Extract frames", null, { timeout: 2000 });
      assert.match(await page.textContent("#status"), /^Cancelled at 0/);
    });

    await test("Cancel between two frames does not start another seek", {}, async (page) => {
      await load(page, small);
      await page.fill("#interval", "0.5");
      await page.evaluate(() => {
        const real = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, "currentTime");
        window.seeks = [];
        Object.defineProperty(__fe.video, "currentTime", { set(t) { seeks.push(t); real.set.call(this, t); } });
        const status = document.querySelector("#status");
        new MutationObserver((_, observer) => {
          if (!status.textContent.startsWith("Captured 1")) return;
          observer.disconnect();
          document.querySelector("#extractBtn").click();
        }).observe(status, { childList: true });
      });
      await page.click("#extractBtn");
      await page.waitForFunction(() => document.querySelector("#extractBtn").textContent === "Extract frames" &&
        document.querySelector("#grid img"));
      assert.deepEqual(await page.evaluate(() => seeks), [0]);
    });

    await test("a seek that never completes ends with an error and keeps earlier frames", {}, async (page) => {
      await page.clock.install();
      await load(page, small);
      await page.fill("#interval", "0.5");
      await page.evaluate(() => {
        const real = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, "currentTime");
        Object.defineProperty(__fe.video, "currentTime", { set(t) { if (t < 0.4) real.set.call(this, t); } });
      });
      await page.click("#extractBtn");
      await page.waitForFunction(() => document.querySelector("#status").textContent === "Captured 1 / 2");
      await page.waitForTimeout(200);
      await page.clock.fastForward(31000);
      await page.waitForFunction(() => /^Error: .*0\.50s/.test(document.querySelector("#status").textContent), null, { timeout: 5000 });
      assert.equal(await page.locator("#grid img").count(), 1);
      assert.ok(await page.locator("#downloadZipBtn").isVisible());
    });

    await test("a new file stops the run on the old file", {}, async (page) => {
      await load(page, slow);
      await page.click("#extractBtn");
      await load(page, small);
      await page.waitForTimeout(500);
      assert.equal(await page.locator("#grid img").count(), 0);
    });

    await test("the universal decoder starts from a local file and converts HEVC", {}, async (page, requests) => {
      // Chromium test builds cannot play H.264, so read the converted file itself.
      await page.evaluate(() => {
        const real = URL.createObjectURL;
        URL.createObjectURL = (blob) => { if (blob.type === "video/mp4") window.converted = blob; return real(blob); };
      });
      await page.setInputFiles("#fileInput", hevc);
      await notice(page, /Detected codec: HEVC/);
      assert.deepEqual(requests, []);
      await page.click("#universalBtn");
      await page.waitForFunction(() => window.converted || document.querySelector("#notice.error") &&
        /Could not|failed/.test(document.querySelector("#noticeMsg").textContent), null, { timeout: 90000 });
      const bytes = await page.evaluate(async () => window.converted ? [...new Uint8Array(await converted.arrayBuffer())]
        : document.querySelector("#noticeMsg").textContent);
      assert.ok(Array.isArray(bytes), String(bytes));
      const mp4 = path.join(tmp, "converted.mp4");
      fs.writeFileSync(mp4, Buffer.from(bytes));
      const pixels = execFileSync("ffmpeg", ["-v", "error", "-i", mp4, "-vf", "scale=16:1:flags=neighbor,format=gray", "-f", "rawvideo", "-"]);
      const numbers = Array.from({ length: pixels.length / 16 }, (_, f) =>
        [...pixels.subarray(f * 16, f * 16 + 10)].reduce((n, v, bit) => n | (v > 128 ? 1 << bit : 0), 0));
      assert.deepEqual(numbers, Array.from({ length: 60 }, (_, i) => i));
      assert.deepEqual(requests.map((url) => path.basename(url)), ["ffmpeg-core.js", "ffmpeg-core.wasm"]);
    });

    await test("a file that the decoder cannot read gives an error", {}, async (page) => {
      await page.click("#universalBtn");
      await notice(page, /ready/);
      await page.setInputFiles("#fileInput", broken);
      await notice(page, /Universal decoder failed: .*Invalid data/);
    });

    await test("a new file stops the conversion of the old file", {}, async (page) => {
      await page.click("#universalBtn");
      await notice(page, /ready/);
      await page.setInputFiles("#fileInput", longHevc);
      await notice(page, /Transcoding .*[1-9]%/);   // progress shows, and the page responds
      await load(page, small);
      const dimensions = () => page.evaluate(() => __fe.video.videoWidth);
      await page.waitForTimeout(1500);
      assert.equal(await dimensions(), 320);
      assert.ok(await page.locator("#notice").isHidden());
    });

    for (const tamper of ["ffmpeg-core.js", "ffmpeg-core.wasm"]) {
      await test(`a changed ${tamper} is refused`, { tamper }, async (page) => {
        await page.click("#universalBtn");
        await notice(page, /Could not load the universal decoder/);
        assert.ok(await page.locator("#universalBtn").isEnabled());
      });
    }
  } finally {
    await browser.close();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
