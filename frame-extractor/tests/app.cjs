// Browser tests. They open index.html from disk (file://), as a user does.
// Needs: Node.js, Playwright with Chromium, FFmpeg and ExifTool.
// Set EXIFTOOL to the path of the ExifTool script if it is not on the PATH.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { randomBytes } = require("node:crypto");
const fs = require("node:fs");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { gunzipSync } = require("node:zlib");
const { chromium } = require("playwright");

const PAGE = pathToFileURL(path.join(__dirname, "..", "index.html")).href;
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "frame-extractor-"));
const ffmpeg = (...args) => execFileSync("ffmpeg", ["-v", "error", "-y", ...args]);

// ExifTool reads its arguments from stdin, because Windows changes "é" and "ï" on the command line.
const exiftool = (...args) => {
  const options = ["-charset", "filename=utf8", "-@", "-"], io = { input: args.join("\n") + "\n", maxBuffer: 1 << 28 };
  return process.env.EXIFTOOL
    ? execFileSync("perl", [process.env.EXIFTOOL, ...options], io)
    : execFileSync("exiftool", options, io);
};

// Windows has no unzip, but its own tar reads ZIP files. The tar of Git Bash does not.
const unzip = (folder, name) => process.platform === "win32"
  ? execFileSync(path.join(process.env.SystemRoot, "System32", "tar.exe"), ["-xf", name], { cwd: folder })
  : execFileSync("unzip", ["-q", name], { cwd: folder });

// Each frame shows its own number as black and white columns, so a test can
// read which frame was saved. All frames depend on the first, so seeks are slow.
function numberedVideo(name, size, seconds, codec) {
  const file = path.join(tmp, name);
  ffmpeg("-f", "lavfi", "-i", `color=black:s=16x16:r=60:d=${seconds},format=gray,` +
    `geq=lum='if(bitand(N,pow(2,floor(X))),235,16)',scale=${size}:flags=neighbor,format=yuv420p`,
    ...codec, "-g", "9999", file);
  return file;
}

// A movie with iPhone tags, XMP, an old-style tag, a timed track and a large text.
function taggedMovie(video) {
  const file = path.join(tmp, "IMG 1234 é.mp4"), text = path.join(tmp, "timed.srt"), tags = path.join(tmp, "tags.txt");
  const large = randomBytes(90000).toString("hex");
  fs.writeFileSync(text, "1\n00:00:00,000 --> 00:00:00,500\nfirst\n\n2\n00:00:00,500 --> 00:00:01,000\nsecond\n");
  fs.writeFileSync(tags, `;FFMETADATA1\nvendor.unknown.tag=kept as is\nvendor.large=${large}\n`);
  ffmpeg("-i", video, "-i", text, "-i", tags, "-map", "0:v", "-map", "1:s", "-map_metadata", "2",
    "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-c:s", "mov_text",
    "-movflags", "use_metadata_tags", "-f", "mp4", file);
  exiftool("-q", "-q", "-overwrite_original", "-Keys:CreationDate=2024:05:01 12:34:56+02:00", "-Keys:Make=Apple", "-Keys:Model=iPhone 15 Pro",
    "-Keys:Software=17.4.1", "-Keys:GPSCoordinates=52.3702, -4.8952, 12.345", "-Keys:LocationAccuracyHorizontal=4.5",
    "-UserData:Title=Tïtle", "-XMP-dc:Creator=Jane", "-XMP:Rating=4",
    "-XMP-xmp:CreateDate=2024:05:01 12:34:56+02:00", "-XMP-photoshop:DateCreated=2024:05:01 12:34:59.5+02:00",
    "-QuickTime:CreateDate=2024:05:01 10:34:56", "-QuickTime:ModifyDate=2024:05:02 10:35:00", file);
  fs.utimesSync(file, new Date("2024-05-03T08:09:10Z"), new Date("2024-05-03T08:09:10Z"));
  return { file, large };
}

function metadataBoxes(buffer, found = []) {   // the exact bytes of every tag box in an MP4 file
  for (let at = 0; at + 8 <= buffer.length;) {
    const size = buffer.readUInt32BE(at), type = buffer.toString("latin1", at + 4, at + 8);
    if (size < 8) break;
    if (/^(moov|trak|mdia|minf)$/.test(type)) metadataBoxes(buffer.subarray(at + 8, at + size), found);
    if (/^(udta|meta|uuid|mvhd|tkhd|mdhd|hdlr|stsd)$/.test(type)) found.push(buffer.subarray(at, at + size));
    at += size;
  }
  return found;
}

async function main() {
  const slow = numberedVideo("slow.webm", "2560:1440", 5,
    ["-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "8", "-threads", "4", "-auto-alt-ref", "0", "-b:v", "4M"]);
  const small = numberedVideo("small.webm", "320:192", 1, ["-c:v", "libvpx", "-deadline", "realtime"]);
  const hevc = numberedVideo("hevc.mov", "320:192", 1, ["-c:v", "libx265", "-x265-params", "log-level=none", "-tag:v", "hvc1"]);
  const longHevc = numberedVideo("long.mov", "1280:720", 20, ["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=none", "-tag:v", "hvc1"]);
  const tagged = taggedMovie(small);
  const broken = path.join(tmp, "broken.mov");
  fs.writeFileSync(broken, "not a video");

  const browser = await chromium.launch({ env: { ...process.env, LC_ALL: "C.UTF-8" } });   // for "é" in a file name
  const test = async (name, options, run) => {
    const parts = process.argv.slice(2);   // node app.cjs "part of a test name" "part of another name"
    if (parts.length && !parts.some((part) => name.includes(part))) return;
    const context = await browser.newContext();
    const page = await context.newPage();
    const requests = [], errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await context.route(/^https?:/, (route) => { requests.push(route.request().url()); return route.abort(); });
    try {
      await page.goto(options.page || PAGE);
      await run(page);
      assert.deepEqual(errors, []);
      assert.deepEqual(requests, [], "the app makes no network request");
      console.log("ok - " + name);
    } catch (e) {   // name the test, and let the other tests run
      console.log("FAIL - " + name + "\n", e);
      process.exitCode = 1;
    } finally {
      await context.close();
    }
  };
  const load = async (page, file) => {
    await page.setInputFiles("#fileInput", file);
    await page.waitForFunction(() => __fe.loaded, null, { timeout: 20000 });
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
    await test("the page is dark in a light browser and has its fonts inside", {}, async (page) => {
      assert.deepEqual(await page.evaluate(async () => {
        await document.fonts.ready;
        const style = getComputedStyle(document.documentElement);
        return [style.colorScheme, style.backgroundColor, [...document.fonts].some((f) => f.status === "loaded" && f.family.includes("Inter"))];
      }), ["dark", "rgb(21, 16, 25)", true]);
    });

    await test("the keyboard opens the file dialog", {}, async (page) => {
      const dialog = page.waitForEvent("filechooser", { timeout: 5000 });
      await page.focus("#dropzone");
      await page.keyboard.press("Enter");
      await dialog;
    });

    await test("a slow seek saves the frame that was asked for", {}, async (page) => {
      await load(page, slow);
      await page.fill("#interval", "1.505");   // the middle of a frame, away from rounding
      await page.click("#extractBtn");
      await page.waitForFunction(() => /^(Done|Error)/.test(document.querySelector("#status").textContent), null, { timeout: 90000 });
      assert.deepEqual(await savedFrames(page), [0, 90, 180, 270]);
    });

    await test("the page does not scroll while frames are extracted", {}, async (page) => {
      await page.setViewportSize({ width: 800, height: 500 });
      await load(page, small);
      await page.fill("#interval", "0.1");
      await page.locator("#extractBtn").scrollIntoViewIfNeeded();
      const before = await page.evaluate(() => {
        window.scrolls = [];
        addEventListener("scroll", () => scrolls.push(scrollY));
        return scrollY;
      });
      await page.evaluate(() => document.querySelector("#extractBtn").click());
      await page.waitForFunction(() => /^(Done|Error)/.test(document.querySelector("#status").textContent), null, { timeout: 30000 });
      await page.waitForTimeout(200);
      assert.ok(await page.evaluate(() => document.querySelector("#grid").lastElementChild.getBoundingClientRect().bottom > innerHeight), "the frames go below the screen");
      assert.equal(await page.evaluate(() => scrollY), before);
      assert.deepEqual((await page.evaluate(() => scrolls)).filter((y) => y !== before), []);
    });

    // Playwright keeps every tab visible. This connection leaves the tabs as they are for a user, so tabs behind another tab are hidden.
    await test("tabs in the background extract at the same time and save the right frames", {}, async () => {
      const port = await new Promise((resolve) => {
        const server = net.createServer().listen(0, "127.0.0.1", () => { const free = server.address().port; server.close(() => resolve(free)); });
      });
      const own = await chromium.launch({
        channel: "chromium",   // the headless shell never hides a tab
        // In the background, Chrome delays page timers a lot after 5 minutes. Here it does that after 1 second.
        args: ["--remote-debugging-port=" + port, "--enable-features=IntensiveWakeUpThrottling:grace_period_seconds/1"],
        ignoreDefaultArgs: ["--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding"],
      });
      try {
        const context = (await chromium.connectOverCDP("http://127.0.0.1:" + port, { noDefaults: true })).contexts()[0];
        const tabs = [];
        for (let i = 0; i < 3; i++) {
          const page = await context.newPage();
          await page.goto(PAGE);
          await load(page, slow);
          tabs.push(page);
        }
        const [first, second, picker] = tabs;
        await first.fill("#interval", "1.505");
        await second.fill("#interval", "0.505");
        await picker.click("#picker summary");
        await picker.waitForFunction(() => /^Frame 1 of 300 /.test(document.querySelector("#frameInfo").textContent), null, { timeout: 30000 });

        await (await context.newPage()).bringToFront();
        for (const page of tabs) await page.waitForFunction(() => document.hidden, null, { polling: 100, timeout: 5000 });
        for (const page of [first, second]) await page.evaluate(() => document.querySelector("#extractBtn").click());
        await picker.evaluate(() => document.querySelector("#findBtn").click());
        for (const page of tabs) await page.waitForFunction(
          () => /^(Done|Error)/.test(document.querySelector("#status").textContent), null, { polling: 100, timeout: 60000 });

        assert.deepEqual(await Promise.all(tabs.map((page) => page.evaluate(() => document.hidden))), [true, true, true]);
        assert.deepEqual(await savedFrames(first), [0, 90, 180, 270]);
        assert.deepEqual(await savedFrames(second), [0, 30, 60, 90, 121, 151, 181, 212, 242, 272]);
        const names = await picker.locator("#grid img").evaluateAll((all) => all.map((img) => Number(/frame_(\d+)_/.exec(img.title)[1])));
        assert.ok(names.length > 10);
        assert.deepEqual((await savedFrames(picker)).map((number) => number + 1), names);
      } finally {
        await own.close();
      }
    });

    await test("frames go in a new folder next to the movie, and only in the folder that holds the movie", {}, async (page) => {
      const info = fs.statSync(small);
      // A folder window that the test controls. The folder is a list of names and files in memory.
      await page.evaluate(({ name, size, modified }) => {
        const dir = (files) => ({
          files,
          dirs: new Map(),
          async getFileHandle(file, options) {
            if (!files.has(file)) {
              if (!options?.create) throw Object.assign(new Error("missing"), { name: "NotFoundError" });
              files.set(file, { size: 0, lastModified: Date.now(), blob: null });
            }
            const entry = files.get(file);
            return {
              getFile: async () => entry,
              createWritable: async () => ({ write: async (blob) => { entry.blob = blob; entry.size = blob.size; }, close: async () => {}, abort: async () => {} }),
            };
          },
          async getDirectoryHandle(child, options) {
            if (!this.dirs.has(child)) {
              if (!options?.create) throw Object.assign(new Error("missing"), { name: "NotFoundError" });
              this.dirs.set(child, dir(new Map()));
            }
            return this.dirs.get(child);
          },
        });
        window.holder = dir(new Map([[name, { size, lastModified: modified }]]));
        window.stranger = dir(new Map());
        window.opened = 0;
        window.answer = window.stranger;
        window.showDirectoryPicker = async () => { window.opened++; if (!window.answer) throw new Error("closed"); return window.answer; };
      }, { name: path.basename(small), size: info.size, modified: info.mtimeMs });
      await load(page, small);
      await page.fill("#interval", "0.5");
      await page.click("#extractBtn");
      await page.waitForFunction(() => /^(Done|Error)/.test(document.querySelector("#status").textContent), null, { timeout: 90000 });
      const names = await page.evaluate(() => window.__fe && [...document.querySelectorAll("#grid .cap span")].map((e) => e.textContent));
      assert.ok(names.length >= 2);

      await page.evaluate(() => { window.answer = null; });
      await page.click("#saveFolderBtn");
      await page.waitForFunction(() => /No folder chosen/.test(document.querySelector("#status").textContent));
      assert.equal(await page.evaluate(() => dispatchEvent(new Event("beforeunload", { cancelable: true }))), false, "a warning, because nothing is saved");

      await page.evaluate(() => { window.answer = window.stranger; });
      await page.click("#saveFolderBtn");
      await notice(page, /That folder does not hold small\.webm\..*Nothing was saved/);
      assert.equal(await page.evaluate(() => window.stranger.dirs.size), 0, "a wrong folder gets no subfolder");

      await page.evaluate(() => { window.answer = window.holder; });
      const first = page.locator("#grid input[type=checkbox]").first();
      await first.uncheck();
      await page.click("#saveFolderBtn");
      await page.waitForFunction(() => /^Saved/.test(document.querySelector("#status").textContent));
      assert.equal(await page.evaluate(() => dispatchEvent(new Event("beforeunload", { cancelable: true }))), false);
      await first.check();
      await page.click("#saveFolderBtn");
      await page.waitForFunction(() => /^Saved \d+ frames in the folder frameextractor/.test(document.querySelector("#status").textContent));
      assert.equal(await page.evaluate(() => dispatchEvent(new Event("beforeunload", { cancelable: true }))), true, "no warning about frames that are in the folder");
      const saved = await page.evaluate(() => [...window.holder.dirs.get("frameextractor").files.keys()]);
      assert.deepEqual(saved.sort(), [...names].sort());
      assert.equal(await page.evaluate(() => window.opened), 3);
      assert.deepEqual([...await page.evaluate(() => [...window.holder.files.keys()])], [path.basename(small)], "the movie folder has only the subfolder added");
      assert.ok(await page.evaluate(() => [...window.holder.dirs.get("frameextractor").files.values()].every((f) => f.size > 0)));

      // The same selection is not written two times. A new extraction adds files with a number, never replaces one.
      await page.click("#saveFolderBtn");
      await page.waitForFunction(() => /All selected frames are in the folder/.test(document.querySelector("#status").textContent));
      await page.click("#extractBtn");
      await page.waitForFunction(() => /^(Done|Error)/.test(document.querySelector("#status").textContent), null, { timeout: 90000 });
      await page.click("#saveFolderBtn");
      await page.waitForFunction(() => /^Saved \d+ frames/.test(document.querySelector("#status").textContent));
      assert.equal(await page.evaluate(() => window.opened), 3, "the folder is remembered for the same movie");
      assert.equal(await page.evaluate(() => window.holder.dirs.get("frameextractor").files.size), saved.length * 2);
    });

    // --- the best-frame picker ---
    const ready = (page) => page.waitForFunction(() => !document.querySelector("#addFrameBtn").disabled, null, { timeout: 30000 });
    const openPicker = async (page) => {
      await page.click("#picker summary");
      await ready(page);
      await atFrame(page, 1);
    };
    const atFrame = (page, number) => page.waitForFunction((n) => document.querySelector("#frameInfo").textContent.startsWith(`Frame ${n} of `),
      number, { timeout: 20000 });
    const previewed = (page) => page.evaluate(() => {
      const image = document.querySelector("#previewCanvas"), data = image.getContext("2d");
      return Array.from({ length: 10 }, (_, bit) => data.getImageData((bit + 0.5) * image.width / 16, image.height / 2, 1, 1).data[0] > 128 ? 1 << bit : 0)
        .reduce((a, b) => a + b);
    });
    const finished = (page) => page.waitForFunction(() => /^(Done|Error|Added|This frame)/.test(document.querySelector("#status").textContent) &&
      document.querySelector("#extractBtn").textContent === "Extract frames" && !document.querySelector("#extractBtn").disabled, null, { timeout: 60000 });

    // Frames with irregular times: every 7th is missing, as in a phone video.
    const uneven = path.join(tmp, "uneven.mp4");
    ffmpeg("-i", small, "-vf", "select='not(eq(mod(n,7),3))'", "-fps_mode", "vfr", "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", uneven);
    exiftool("-q", "-q", "-overwrite_original", "-Keys:CreationDate=2024:05:01 12:34:56+02:00", "-Keys:Make=Apple", uneven);

    for (const [name, file, numbers] of [
      ["an MP4 with irregular times", uneven, Array.from({ length: 60 }, (_, i) => i).filter((i) => i % 7 !== 3)],
      ["a WebM", small, Array.from({ length: 60 }, (_, i) => i)]
    ]) await test(`the picker goes to each frame of ${name}`, {}, async (page) => {
      await load(page, file);
      await openPicker(page);
      assert.match(await page.textContent("#frameInfo"), new RegExp(`^Frame 1 of ${numbers.length} `));
      const seen = [await previewed(page)];
      await page.focus("#frameSlider");
      for (let i = 1; i < numbers.length; i++) {
        if (i % 2) await page.keyboard.press("ArrowRight"); else await page.click("#nextFrameBtn");
        await page.focus("#frameSlider");
        await atFrame(page, i + 1);
        seen.push(await previewed(page));
        const seconds = Number(/· ([\d.]+) s/.exec(await page.textContent("#frameInfo"))[1]);
        assert.ok(Math.abs(seconds - numbers[i] / 60) < 0.002, `time of frame ${i}: ${seconds}`);
      }
      assert.deepEqual(seen, numbers);
      await page.click("#nextFrameBtn");   // the last frame is the end
      await page.click("#backFrameBtn");
      await atFrame(page, numbers.length - 1);
      await page.click("#backSecondBtn");
      await atFrame(page, 1);
    });

    await test("a picked frame has the metadata and the exact date, and stays when other frames are extracted", {}, async (page) => {
      await load(page, uneven);
      await openPicker(page);
      for (let i = 2; i <= 6; i++) { await page.click("#nextFrameBtn"); await atFrame(page, i); }   // picture 6, at 0.100 s
      await page.click("#addFrameBtn");
      await finished(page);
      assert.deepEqual(await savedFrames(page), [6]);
      assert.equal(await page.locator("#grid .cap span").textContent(), "uneven_frame_06_0.100s.jpg");
      await page.click("#addFrameBtn");   // the same frame again
      await page.waitForFunction(() => /^This frame is in the list/.test(document.querySelector("#status").textContent));
      assert.equal(await page.locator("#grid img").count(), 1);
      await page.fill("#interval", "0.505");
      await page.click("#extractBtn");
      await finished(page);
      assert.deepEqual(await savedFrames(page), [0, 6, 30], "in the order of the video");
      const download = page.waitForEvent("download");
      await page.click("#downloadZipBtn");
      const folder = fs.mkdtempSync(path.join(tmp, "out-"));
      await (await download).saveAs(path.join(folder, "frames.zip"));
      unzip(folder, "frames.zip");
      const [tag] = JSON.parse(exiftool("-j", "-n", "-q", "-G1", "-s", "-a", "-All", path.join(folder, "uneven_frame_06_0.100s.jpg")));
      assert.deepEqual(["ExifIFD:DateTimeOriginal", "ExifIFD:SubSecTimeOriginal", "ExifIFD:OffsetTimeOriginal", "IFD0:Make", "XMP-movie:FrameTime"].map((n) => tag[n]),
        ["2024:05:01 12:34:56", 100, "+02:00", "Apple", 0.1]);
    });

    await test("the sharpest frames come first, and nothing is selected for the user", {}, async (page) => {
      const file = path.join(tmp, "focus.webm");   // sharp at 1.0 s, more blur before and after it
      const parts = [6, 4, 2, 0, 2, 4, 6].map((blur, i) => `[0:v]trim=start_frame=${i * 5}:end_frame=${i * 5 + 5},setpts=PTS-STARTPTS${blur ? `,gblur=${blur}` : ""}[p${i}]`);
      ffmpeg("-f", "lavfi", "-i", "color=gray:s=640x360:r=15:d=2.4,noise=alls=60:allf=p,drawgrid=w=40:h=40:t=2:c=white",
        "-filter_complex", `${parts.join(";")};${parts.map((_, i) => `[p${i}]`).join("")}concat=n=7`, "-c:v", "libvpx", "-b:v", "8M", "-deadline", "realtime", file);
      await load(page, file);
      await openPicker(page);
      await page.click("#addFrameBtn");   // the first frame, which is not sharp
      await finished(page);
      await page.selectOption("#findRange", { label: "the whole video" });
      await page.click("#findBtn");
      await page.waitForFunction(() => /^(Done|Error)/.test(document.querySelector("#status").textContent), null, { timeout: 60000 });
      assert.match(await page.textContent("#status"), /^Done\. Checked 35 of 35 frames\. The 24 sharpest/);
      const cards = await page.locator("#grid .card").evaluateAll((all) => all.map((card) => ({
        frame: Number(/_frame_(\d+)_/.exec(card.querySelector("img").alt)[1]) - 1, checked: card.querySelector("input").checked,
        sharpness: Number(/sharpness (\d+)%/.exec(card.textContent)[1])
      })));
      assert.equal(cards.length, 25);
      assert.deepEqual(cards.slice(0, 5).map((c) => c.frame).sort((a, b) => a - b), [15, 16, 17, 18, 19]);
      assert.equal(cards[0].sharpness, 100);
      assert.deepEqual(cards.map((c) => c.sharpness), cards.map((c) => c.sharpness).sort((a, b) => b - a));
      assert.deepEqual(cards.filter((c) => c.checked).map((c) => c.frame), [0], "only the frame that the user added is selected");
      assert.ok(await page.locator("#results").isVisible());

      await page.locator("#grid .card").first().getByRole("button", { name: "View large" }).click();
      await atFrame(page, cards[0].frame + 1);
      await page.selectOption("#sort", "time");
      const times = await page.locator("#grid .card p").evaluateAll((all) => all.map((p) => parseFloat(p.textContent)));
      assert.deepEqual(times, [...times].sort((a, b) => a - b));

      // Around one frame only. The frame that is not selected goes away, the selected one stays.
      await page.selectOption("#findRange", "1");
      await page.click("#findBtn");
      await page.waitForFunction(() => /^Done\. Checked 1[56] of 1[56] frames/.test(document.querySelector("#status").textContent), null, { timeout: 60000 });
      assert.equal(await page.locator("#grid .card.selected").count(), 1);
    });

    await test("Cancel stops the search and keeps the selected frames", {}, async (page) => {
      await load(page, slow);
      await openPicker(page);
      await page.click("#addFrameBtn");
      await finished(page);
      await page.selectOption("#findRange", "Infinity");
      await page.click("#findBtn");
      await page.waitForFunction(() => /^Checked [2-9]/.test(document.querySelector("#status").textContent), null, { timeout: 30000 });
      await page.click("#findBtn");
      await page.waitForFunction(() => /^Cancelled at/.test(document.querySelector("#status").textContent) &&
        document.querySelector("#findBtn").textContent === "Find the sharpest frames");
      assert.equal(await page.locator("#grid img").count(), 1);
      assert.ok(await page.locator("#downloadSelBtn").isVisible());
      await load(page, small);   // another video: the open picker follows it
      await page.waitForFunction(() => /^Frame 1 of 60 /.test(document.querySelector("#frameInfo").textContent), null, { timeout: 30000 });
      assert.equal(await page.locator("#grid img").count(), 0);
    });

    await test("the times of H.264 frames are the times that FFmpeg gives", {}, async (page) => {
      const source = path.join(tmp, "b-frames.mp4"), make = (name, ...args) => {
        const file = path.join(tmp, name);
        ffmpeg(...args, file);
        return file;
      };
      ffmpeg("-i", small, "-vf", "select='not(eq(mod(n,7),3))'", "-fps_mode", "vfr", "-c:v", "libx264", "-bf", "3", "-g", "20", source);
      const even = make("even.mp4", "-i", small, "-c:v", "libx264", "-bf", "3", "-g", "60");
      const files = [source, make("start.mp4", "-itsoffset", "0.5", "-i", source, "-c", "copy"), make("trim.mov", "-ss", "0.52", "-i", source, "-c", "copy"),
        make("cut.mov", "-ss", "0.52", "-i", even, "-c", "copy")];   // the cut is between two frames
      for (const file of files) {
        const rows = execFileSync("ffprobe", ["-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", file]).toString();
        const expected = rows.trim().split(/\s+/).map((row) => row.split(",")).filter(([, flags]) => !flags.includes("D")).map(([t]) => Number(t)).sort((a, b) => a - b);
        await page.setInputFiles("#fileInput", file);
        const times = await page.evaluate(() => FrameMetadata.frameTimes(document.querySelector("#fileInput").files[0]));
        assert.equal(times.length, expected.length, path.basename(file));
        times.forEach((t, i) => assert.ok(Math.abs(t - expected[i]) < 0.002, `${path.basename(file)} ${i}: ${t} ${expected[i]}`));
      }
    });

    await test("a fragmented movie also has exact frames", {}, async (page) => {
      const file = path.join(tmp, "parts.mp4");
      ffmpeg("-i", uneven, "-c", "copy", "-movflags", "frag_keyframe+empty_moov", file);
      await load(page, file);
      await openPicker(page);
      await page.click("#nextSecondBtn");
      await atFrame(page, 51);
      assert.equal(await previewed(page), 58);
    });

    await test("Cancel stops during a slow seek and saves no wrong frame", {}, async (page) => {
      await load(page, slow);
      await page.evaluate(() => {   // a seek that never completes
        Object.defineProperty(__fe.video, "currentTime", { set() { window.asked = true; }, configurable: true });
      });
      await page.click("#extractBtn");
      await page.waitForFunction(() => window.asked);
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

    await test("the universal decoder starts from a local file and converts HEVC", {}, async (page) => {
      // Chromium test builds cannot play H.264, so read the converted file itself.
      await page.evaluate(() => {
        const real = URL.createObjectURL;
        URL.createObjectURL = (blob) => { if (blob.type === "video/mp4") window.converted = blob; return real(blob); };
      });
      await page.setInputFiles("#fileInput", hevc);
      await notice(page, /Detected codec: HEVC/);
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
      await notice(page, /Transcoding .*[0-9]%/);   // progress shows, and the page responds
      await load(page, small);
      const dimensions = () => page.evaluate(() => __fe.video.videoWidth);
      await page.waitForTimeout(1500);
      assert.equal(await dimensions(), 320);
      assert.ok(await page.locator("#notice").isHidden());
    });

    const extract = async (page, file, format, interval = "0.7") => {
      await load(page, file);
      await page.fill("#interval", interval);
      await page.selectOption("#format", "image/" + format);
      await page.click("#extractBtn");
      await page.waitForFunction(() => /^(Done|Error)/.test(document.querySelector("#status").textContent), null, { timeout: 60000 });
      const download = page.waitForEvent("download");
      await page.click("#downloadZipBtn");
      const folder = fs.mkdtempSync(path.join(tmp, "out-"));
      await (await download).saveAs(path.join(folder, "frames.zip"));
      unzip(folder, "frames.zip");
      const files = fs.readdirSync(folder).filter((name) => name !== "frames.zip").sort().map((name) => path.join(folder, name));
      return { files, tags: JSON.parse(exiftool("-j", "-b", "-n", "-q", "-G1", "-s", "-struct", "-a", "-All", "-Validate", "-Warning", ...files)) };
    };

    for (const format of ["jpeg", "png", "webp"]) {
      await test(`${format} frames have all metadata of the movie`, {}, async (page) => {
        const { files, tags } = await extract(page, tagged.file, format);
        assert.ok(await page.locator("#notice").isHidden());
        assert.equal(files.length, 2);
        assert.match(path.basename(files[0]), /^IMG 1234 é_frame_1_0\.00s\./);
        for (const [index, tag] of tags.entries()) {
          const fraction = index ? "700" : "000";   // the second frame is 0.7 s later
          assert.equal(tag["ExifTool:Warning"], undefined);
          const expected = {
            "ExifIFD:DateTimeOriginal": "2024:05:01 12:34:56", "ExifIFD:OffsetTimeOriginal": "+02:00",
            "ExifIFD:CreateDate": "2024:05:01 12:34:56", "IFD0:ModifyDate": "2024:05:02 10:35:00", "ExifIFD:OffsetTime": "+00:00",
            "XMP-xmp:CreateDate": `2024:05:01 12:34:56.${fraction}+02:00`, "XMP-movie:CaptureDate": "2024:05:01 12:34:56.000+02:00",
            "XMP-photoshop:DateCreated": index ? "2024:05:01 12:35:00.200+02:00" : "2024:05:01 12:34:59.500+02:00",
            "IFD0:Make": "Apple", "IFD0:Model": "iPhone 15 Pro", "IFD0:ImageDescription": "Tïtle", "GPS:GPSAltitude": 12.345,
            "GPS:GPSLatitudeRef": "N", "GPS:GPSLongitudeRef": "W", "GPS:GPSHPositioningError": 4.5, "XMP-xmp:Rating": 4,
            "XMP-movie:FileName": path.basename(tagged.file), "XMP-movie:FileModifyDate": "2024:05:03 08:09:10.000Z",
            "XMP-movie:CreateDate": "2024:05:01 10:34:56Z", "XMP-movie:FrameTime": index * 0.7
          };
          for (const [name, value] of Object.entries(expected)) assert.equal(tag[name], value, name);
          for (const name of ["SubSecTime", "SubSecTimeOriginal", "SubSecTimeDigitized"])
            assert.equal(String(tag["ExifIFD:" + name]).padStart(3, "0"), fraction, name);
          assert.equal(String(tag["IFD0:Software"]), "17.4.1");
          assert.deepEqual([tag["XMP-dc:Creator"]].flat(), ["Jane"]);
          assert.ok(Math.abs(tag["GPS:GPSLatitude"] - 52.3702) < 1e-6 && Math.abs(tag["GPS:GPSLongitude"] - 4.8952) < 1e-6);
          assert.ok(tag["XMP-movie:Tags"].includes("vendor.unknown.tag=kept as is"));
          assert.ok(tag["XMP-movie:Tags"].includes("vendor.large=" + tagged.large));
          const [, sample] = /^track 2 sbtl\/tx3g: base64:(.*)$/.exec([tag["XMP-movie:TimedMetadata"]].flat()[0]);
          assert.equal(Buffer.from(sample, "base64").subarray(2).toString(), ["first", "second"][index]);
          const header = gunzipSync(Buffer.from(tag["XMP-movie:Header"], "base64"));
          const source = metadataBoxes(fs.readFileSync(tagged.file));
          assert.ok(source.length > 8);
          for (const bytes of source) assert.ok(header.includes(bytes), "missing box " + bytes.toString("latin1", 4, 8));
          const seconds = fs.statSync(files[index]).mtimeMs / 1000;
          assert.equal(seconds, Date.parse("2024-05-03T08:09:10Z") / 1000, "file date in the ZIP");
        }
        ffmpeg("-i", files[1], "-f", "null", "-");   // the picture is still readable
      });
    }

    await test("pictures inside the metadata of the movie do not go into the frames", {}, async (page) => {
      const box = (type, ...parts) => {
        const body = Buffer.concat(parts), head = Buffer.alloc(8);
        head.writeUInt32BE(body.length + 8); head.write(type, 4, "latin1");
        return Buffer.concat([head, body]);
      };
      const picture = path.join(tmp, "face.jpg");
      ffmpeg("-f", "lavfi", "-i", "testsrc=s=64x48", "-frames:v", "1", picture);
      const face = fs.readFileSync(picture), png = Buffer.concat([Buffer.from("89504e470d0a1a0a", "hex"), randomBytes(200)]);
      const mark = Buffer.from("this text stays"), secret = "SECRETFACE".repeat(5);
      const hdlr = box("hdlr", Buffer.alloc(8), Buffer.from("mdirappl"), Buffer.alloc(9));
      const value = (kind, bytes) => box("data", Buffer.from([0, 0, 0, kind, 0, 0, 0, 0]), bytes);
      const xmp = Buffer.from(`<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">` +
        `<rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Rating="4"><xmp:Thumbnails>${secret}</xmp:Thumbnails></rdf:Description></rdf:RDF></x:xmpmeta>`);
      const udta = box("udta", box("thmb", face), box("CNTH", box("CNDA", Buffer.alloc(4), face)), box("mark", mark), box("XMP_", xmp),
        box("meta", Buffer.alloc(4), hdlr, box("ilst", box("covr", value(13, face)), box("\u00a9nam", value(1, Buffer.from("My title"))), box("odd1", value(0, png)))));
      const source = path.join(tmp, "pictures-source.mp4"), file = path.join(tmp, "pictures.mp4");
      ffmpeg("-i", small, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-map_metadata", "-1", "-fflags", "+bitexact", source);
      const movie = fs.readFileSync(source), at = movie.lastIndexOf("moov") - 4, size = movie.readUInt32BE(at);
      assert.equal(at + size, movie.length);   // the header is last, so that no position in the file changes
      movie.writeUInt32BE(size + udta.length, at);
      fs.writeFileSync(file, Buffer.concat([movie, udta]));

      const { tags } = await extract(page, file, "jpeg");
      const [tag] = tags, header = gunzipSync(Buffer.from(tag["XMP-movie:Header"], "base64"));
      for (const bytes of [face.subarray(0, 40), face.subarray(-40), png, Buffer.from(secret)]) assert.ok(!header.includes(bytes));
      for (const bytes of [mark, Buffer.from("My title"), Buffer.from('xmp:Rating="4"')]) assert.ok(header.includes(bytes), String(bytes));
      const all = JSON.stringify(tag);
      assert.ok(!all.includes("base64:/9j/") && !all.includes("base64:iVBOR") && !all.includes(secret));
      assert.equal(tag["XMP-xmp:Rating"], 4);
      assert.ok(tag["XMP-movie:Tags"].includes("\u00a9nam=My title"));
    });

    await test("the dates of the frames follow the time in the movie", {}, async (page) => {
      const file = path.join(tmp, "late.mp4");
      ffmpeg("-i", slow, "-vf", "scale=320:-2", "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", file);
      exiftool("-q", "-q", "-overwrite_original", "-Keys:CreationDate=2024:12:31 23:59:57+01:00", file);
      fs.utimesSync(file, new Date("2024-12-31T22:59:58Z"), new Date("2024-12-31T22:59:58Z"));
      const { files, tags } = await extract(page, file, "jpeg", "1.5");
      assert.deepEqual(tags.map((tag) => tag["ExifIFD:DateTimeOriginal"] + "." + String(tag["ExifIFD:SubSecTimeOriginal"]).padStart(3, "0")),
        ["2024:12:31 23:59:57.000", "2024:12:31 23:59:58.500", "2025:01:01 00:00:00.000", "2025:01:01 00:00:01.500"]);
      assert.ok(tags.every((tag) => tag["ExifIFD:OffsetTimeOriginal"] === "+01:00"));
      const dates = files.map((name) => fs.statSync(name).mtimeMs / 1000 - Date.parse("2024-12-31T22:59:58Z") / 1000);
      assert.deepEqual(dates, [0, 0, 2, 4]);   // a ZIP keeps dates in steps of 2 seconds
    });

    await test("metadata that is only in the XMP goes into the EXIF", {}, async (page) => {
      const file = path.join(tmp, "xmp-only.mp4");
      ffmpeg("-i", small, "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", file);   // no date in the header
      exiftool("-q", "-q", "-overwrite_original", "-XMP-xmp:CreateDate=2024:05:03 00:00:00Z", "-XMP-photoshop:DateCreated=2024:05:01 12:34:56+02:00",
        "-XMP-tiff:Make=Canon", "-XMP-exif:FocalLengthIn35mmFormat=50", "-XMP-tiff:Model=EOS R5", "-XMP-exifEX:LensModel=RF 50mm", "-XMP-xmp:CreatorTool=Editor 1", "-XMP-dc:Title=Tïtle",
        "-XMP-dc:Creator=Jane", "-XMP-dc:Creator=Joe", "-XMP-dc:Rights=Free", "-XMP-exif:GPSLatitude=-33.8568", "-XMP-exif:GPSLongitude=151.2153",
        "-XMP-exif:GPSAltitude=12.5", "-XMP-exif:GPSHPositioningError=4.5", "-XMP-xmp:ModifyDate=2024:05:03 01:02:03Z", "-XMP-exif:GPSAltitudeRef=Below Sea Level", file);
      const { tags } = await extract(page, file, "jpeg");
      assert.deepEqual(tags.map((tag) => tag["ExifIFD:DateTimeOriginal"] + "." + String(tag["ExifIFD:SubSecTimeOriginal"]).padStart(3, "0") + tag["ExifIFD:OffsetTimeOriginal"]),
        ["2024:05:01 12:34:56.000+02:00", "2024:05:01 12:34:56.700+02:00"]);
      const expected = { "IFD0:Make": "Canon", "IFD0:ModifyDate": "2024:05:03 01:02:03", "ExifIFD:OffsetTime": "+00:00", "GPS:GPSHPositioningError": 4.5, "ExifIFD:FocalLengthIn35mmFormat": 50, "IFD0:Model": "EOS R5", "ExifIFD:LensModel": "RF 50mm", "IFD0:Software": "Editor 1", "IFD0:ImageDescription": "Tïtle",
        "IFD0:Artist": "Jane; Joe", "IFD0:Copyright": "Free", "GPS:GPSLatitudeRef": "S", "GPS:GPSLongitudeRef": "E", "GPS:GPSAltitude": 12.5, "GPS:GPSAltitudeRef": 1 };
      for (const [name, value] of Object.entries(expected)) assert.equal(tags[0][name], value, name);
      assert.ok(Math.abs(tags[0]["GPS:GPSLatitude"] - 33.8568) < 1e-5 && Math.abs(tags[0]["GPS:GPSLongitude"] - 151.2153) < 1e-5);
    });

    await test("WebM tags go into the frames", {}, async (page) => {
      const webm = path.join(tmp, "tagged.webm");
      ffmpeg("-i", small, "-c", "copy", "-metadata", "title=Wëbm", "-metadata", "creation_time=2024-05-01T10:34:56Z", "-metadata", "odd=1=2", webm);
      const { tags: [tag] } = await extract(page, webm, "jpeg");
      assert.equal(tag["ExifIFD:DateTimeOriginal"], "2024:05:01 10:34:56");
      assert.equal(tag["ExifIFD:OffsetTimeOriginal"], "+00:00");
      assert.equal(tag["IFD0:ImageDescription"], "Wëbm");
      assert.ok(tag["XMP-movie:Tags"].some((text) => /^odd=1=2$/i.test(text)));
      assert.equal(JSON.parse(tag["XMP-movie:Technical"]).streams[0].codec_name, "vp8");
    });

    await test("subtitles in a WebM movie give a message", {}, async (page) => {
      const file = path.join(tmp, "subtitles.webm");
      ffmpeg("-i", small, "-i", path.join(tmp, "timed.srt"), "-map", "0:v", "-map", "1:s", "-c:v", "copy", "-c:s", "webvtt", file);
      await load(page, file);
      await page.click("#extractBtn");
      await page.waitForFunction(() => /^Done/.test(document.querySelector("#status").textContent), null, { timeout: 20000 });
      assert.match(await page.textContent("#noticeMsg"), /do not have all metadata of the movie: subtitle data in this file type/);
    });

    await test("a timed track with an unknown index gives a message", {}, async (page) => {
      const file = path.join(tmp, "compact.mp4"), bytes = fs.readFileSync(tagged.file);
      const at = bytes.lastIndexOf("stsz");   // the timed track is the last track
      assert.ok(at > bytes.lastIndexOf("sbtl"));
      const sizes = Array.from({ length: bytes.readUInt32BE(at + 12) }, (_, i) => bytes.readUInt32BE(at + 16 + i * 4));
      bytes.write("stz2", at, "latin1");   // the compact form, with 16-bit sizes
      bytes[at + 11] = 16;
      sizes.forEach((size, i) => bytes.writeUInt16BE(size, at + 16 + i * 2));
      fs.writeFileSync(file, bytes);
      await load(page, file);
      await page.click("#extractBtn");
      await page.waitForFunction(() => /^Done/.test(document.querySelector("#status").textContent), null, { timeout: 20000 });
      assert.match(await page.textContent("#noticeMsg"), /do not have all metadata of the movie: a timed metadata track cannot be read/);
    });

    await test("a timed track that ends early gives nothing to later frames", {}, async (page) => {
      const file = path.join(tmp, "trimmed.mp4"), bytes = fs.readFileSync(tagged.file);
      const mvhd = bytes.lastIndexOf("mvhd"), elst = bytes.lastIndexOf("elst");   // the timed track is the last track
      assert.ok(elst > bytes.lastIndexOf("vmhd"));
      assert.equal(bytes.readUInt32BE(elst + 8), 1, "one edit");
      bytes.writeUInt32BE(bytes.readUInt32BE(mvhd + 16) / 4, elst + 12);   // 0.25 s, the samples stay in the file
      fs.writeFileSync(file, bytes);
      const { tags } = await extract(page, file, "jpeg");
      assert.equal(tags.length, 2);
      assert.ok(tags[0]["XMP-movie:TimedMetadata"]);
      assert.equal(tags[1]["XMP-movie:TimedMetadata"], undefined);
    });

    const unsupportedTiming = {
      "another speed": (bytes) => {
        const elst = bytes.lastIndexOf("elst");   // the timed track is the last track
        assert.equal(bytes.readUInt32BE(elst + 20), 0x10000, "normal speed");
        bytes.writeUInt32BE(0x20000, elst + 20);
        return bytes;
      },
      "composition offsets": (bytes) => {
        const stbl = bytes.lastIndexOf("stbl") - 4, start = stbl - 36;
        assert.equal(bytes.toString("latin1", start + 4, start + 8), "dinf");   // use its space, so that no data moves
        const head = Buffer.alloc(44);   // stbl header, ctts with two samples, free
        head.writeUInt32BE(bytes.readUInt32BE(stbl) + 36, 0); head.write("stbl", 4, "latin1");
        head.writeUInt32BE(24, 8); head.write("ctts", 12, "latin1");
        head.writeUInt32BE(1, 20); head.writeUInt32BE(2, 24); head.writeUInt32BE(1000, 28);
        head.writeUInt32BE(12, 32); head.write("free", 36, "latin1");
        head.copy(bytes, start);
        return bytes;
      }
    };
    for (const [name, change] of Object.entries(unsupportedTiming)) {
      await test(`a timed track with ${name} gives a message and no wrong data`, {}, async (page) => {
        const file = path.join(tmp, name + ".mp4");
        fs.writeFileSync(file, change(fs.readFileSync(tagged.file)));
        const { tags } = await extract(page, file, "jpeg");
        assert.match(await page.textContent("#noticeMsg"), /do not have all metadata of the movie: a timed metadata track cannot be read/);
        assert.equal(tags.length, 2);
        for (const tag of tags) assert.equal(tag["XMP-movie:TimedMetadata"], undefined);
      });
    }

    await test("a failed capture does not hide a metadata message", {}, async (page) => {
      await load(page, small);
      await page.fill("#interval", "0.5");
      await page.evaluate(() => {
        FrameMetadata.readMovie = async () => { throw new Error("test failure"); };
        const real = HTMLCanvasElement.prototype.toBlob;
        let count = 0;
        HTMLCanvasElement.prototype.toBlob = function (done, ...rest) { if (count++) done(null); else real.call(this, done, ...rest); };
      });
      await page.click("#extractBtn");
      await page.waitForFunction(() => /^Error/.test(document.querySelector("#status").textContent), null, { timeout: 20000 });
      assert.equal(await page.locator("#grid img").count(), 1);
      assert.match(await page.textContent("#noticeMsg"), /do not have all metadata of the movie: test failure/);
    });

    await test("a stopped run cannot add frames to the run of a new file", {}, async (page) => {
      await load(page, slow);
      await page.evaluate(() => {   // hold the first metadata read until the second run works
        const real = FrameMetadata.readMovie;
        FrameMetadata.readMovie = async (file) => {
          if (file.name !== "slow.webm") return real(file);
          await new Promise((resolve) => { window.release = resolve; });
          return FrameMetadata.readProbe(file, {});
        };
      });
      await page.click("#extractBtn");
      await page.waitForFunction(() => window.release);
      await load(page, tagged.file);
      await page.fill("#interval", "0.05");
      await page.click("#extractBtn");
      await page.waitForFunction(() => document.querySelector("#grid img"));
      await page.evaluate(() => release());
      await page.waitForFunction(() => /^Done/.test(document.querySelector("#status").textContent), null, { timeout: 30000 });
      const names = await page.locator("#grid img").evaluateAll((all) => all.map((img) => img.alt));
      assert.equal(names.length, 20);
      assert.deepEqual(names.filter((name) => name.startsWith("slow")), []);
    });

    await test("timed metadata in a fragmented movie gives a message", {}, async (page) => {
      const file = path.join(tmp, "fragmented.mp4");
      ffmpeg("-i", tagged.file, "-map", "0", "-c", "copy", "-movflags", "frag_keyframe+empty_moov", file);
      await load(page, file);
      await page.click("#extractBtn");
      await notice(page, /do not have all metadata of the movie: .*fragmented/);
    });

    const lean = path.join(tmp, "lean.html");
    fs.copyFileSync(path.join(__dirname, "..", "index.html"), lean);
    await test("lean copy runs without a decoder folder", { page: pathToFileURL(lean).href }, async (page) => {
      assert.ok(await page.locator("#universalBtn").isHidden());
      assert.match(await page.textContent("#universalState"), /Browser codecs only/);
      await load(page, small);
      await page.click("#extractBtn");
      await page.locator("#grid img").first().waitFor();
    });

    const alone = path.join(tmp, "index.html");
    fs.copyFileSync(path.join(__dirname, "..", "index.html"), alone);
    await test("a missing decoder folder gives a clear error", { page: pathToFileURL(alone).href }, async (page) => {
      await page.click("#universalBtn");
      await notice(page, /Could not load the universal decoder: .*Keep the “decoder” folder/);
      assert.ok(await page.locator("#universalBtn").isEnabled());
      await load(page, small);   // the rest of the app still works, and tells what is missing
      await page.click("#extractBtn");
      await notice(page, /frames do not have all metadata of the movie: cannot open decoder/);
      await page.waitForSelector("#grid img");
    });
  } finally {
    await browser.close();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}

main().catch((e) => { console.error(e); process.exitCode = 1; });
