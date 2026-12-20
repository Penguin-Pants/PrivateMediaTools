// End-to-end test for bulk-speed-pixelator-index.html.
// Run: node tests/pixelator.e2e.cjs [screenshot.png]
// Needs Node, Python 3 and Playwright with Chromium. No repository dependencies.
// The folder picker cannot run headless, so the test replaces it with a folder in
// the browser's origin private file system. Reads and writes use the real
// File System Access handles (getFile, createWritable).
"use strict";

const path = require("path");
const { spawn } = require("child_process");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const APP = "bulk-speed-pixelator-index.html";   // fixed name; never index.html
const DIR = "pix-test";
const results = [];
const check = (ok, msg) => { results.push({ ok: !!ok, msg }); console.log(`${ok ? "PASS" : "FAIL"} ${msg}`); };

function startServer() {
  return new Promise((resolve, reject) => {
    const proc = spawn("python3", ["-u", "-m", "http.server", "0", "--bind", "127.0.0.1", "--directory", ROOT]);
    proc.stdout.on("data", (buf) => {
      const m = /port (\d+)/.exec(buf.toString());
      if (m) resolve({ proc, url: `http://127.0.0.1:${m[1]}/${APP}` });
    });
    proc.on("error", reject);
    setTimeout(() => reject(new Error("server did not start")), 10000);
  });
}

// Runs in the page: create synthetic fixtures in OPFS.
async function seedFixtures(dirName) {
  const root = await navigator.storage.getDirectory();
  await root.removeEntry(dirName, { recursive: true }).catch(() => {});
  const dir = await root.getDirectoryHandle(dirName, { create: true });

  let seed = 7;
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  function scene(w, h, marker, alpha = 255) {
    const c = document.createElement("canvas");
    c.width = w; c.height = h;
    const g = c.getContext("2d");
    const img = g.createImageData(w, h);
    for (let i = 0; i < img.data.length; i += 4) {   // high-detail noise texture
      img.data[i] = 60 + rand() * 160; img.data[i + 1] = 60 + rand() * 160;
      img.data[i + 2] = 60 + rand() * 160; img.data[i + 3] = alpha;
    }
    g.putImageData(img, 0, 0);
    g.fillStyle = alpha < 255 ? "rgba(224,176,144,0.5)" : "#e0b090";                          // a simple face shape
    g.beginPath(); g.ellipse(w / 2, h / 2, w / 6, h / 5, 0, 0, 7); g.fill();
    if (marker) { g.fillStyle = "#ff0000"; g.fillRect(0, 0, 60, 60); }
    return c;
  }
  const blob = (c, type) => new Promise((r) => c.toBlob(r, type, 0.92));
  async function put(name, data) {
    const fh = await dir.getFileHandle(name, { create: true });
    const w = await fh.createWritable();
    await w.write(data); await w.close();
  }
  // Phone-style EXIF: Orientation 6 (rotate 90 degrees clockwise), Make, date taken,
  // time zone and a GPS IFD. Big-endian TIFF.
  function phoneExif() {
    const ascii = (s) => [...s].map((ch) => ch.charCodeAt(0)).concat(0);
    const ifd0 = [[0x010F, 2, ascii("LEAKMAKE")], [0x0112, 3, 6], [0x0132, 2, ascii("2024:05:06 07:08:09")],
      [0x8769, 4, "exif"], [0x8825, 4, "gps"]];
    const exif = [[0x9003, 2, ascii("2024:05:06 07:08:09")], [0x9004, 2, ascii("2024:05:06 07:08:09")],
      [0x9011, 2, ascii("+02:00")]];
    const gps = [[0x0012, 2, ascii("LEAKGPS")]];
    const size = (l) => 2 + l.length * 12 + 4;
    const off = { ifd0: 8 };
    off.exif = off.ifd0 + size(ifd0); off.gps = off.exif + size(exif);
    let data = off.gps + size(gps);
    const bytes = new Uint8Array(1024); const v = new DataView(bytes.buffer);
    v.setUint16(0, 0x4D4D); v.setUint16(2, 42); v.setUint32(4, 8);
    for (const [at, list] of [[off.ifd0, ifd0], [off.exif, exif], [off.gps, gps]]) {
      v.setUint16(at, list.length);
      list.forEach(([tag, type, val], i) => {
        const e = at + 2 + i * 12;
        v.setUint16(e, tag); v.setUint16(e + 2, type);
        if (type === 3) { v.setUint32(e + 4, 1); v.setUint16(e + 8, val); }
        else if (type === 4) { v.setUint32(e + 4, 1); v.setUint32(e + 8, off[val]); }
        else {
          v.setUint32(e + 4, val.length);
          if (val.length <= 4) bytes.set(val, e + 8);
          else { v.setUint32(e + 8, data); bytes.set(val, data); data += val.length + (val.length & 1); }
        }
      });
      v.setUint32(at + 2 + list.length * 12, 0);
    }
    const tiff = bytes.subarray(0, data);
    const seg = new Uint8Array(10 + tiff.length);
    seg.set([0xFF, 0xE1, (seg.length - 2) >> 8, (seg.length - 2) & 255, 0x45, 0x78, 0x69, 0x66, 0, 0]);
    seg.set(tiff, 10);
    return seg;
  }
  function withPhoneExif(bytes) {
    const app1 = phoneExif();
    const out = new Uint8Array(bytes.length + app1.length);
    out.set(bytes.subarray(0, 2)); out.set(app1, 2); out.set(bytes.subarray(2), 2 + app1.length);
    return out;
  }

  await put("IMG_2.jpg", await blob(scene(640, 480), "image/jpeg"));
  await put("IMG_10.JPG", await blob(scene(640, 480), "image/jpeg"));
  const raw = new Uint8Array(await (await blob(scene(400, 300, true), "image/jpeg")).arrayBuffer());
  await put("rotated_phone.jpeg", withPhoneExif(raw));
  await put("screenshot.png", await blob(scene(500, 400, false, 128), "image/png"));   // semi-transparent
  await put("Zebra.PNG", await blob(scene(320, 240), "image/png"));
  await put("notes.txt", "not an image");
  const sub = await dir.getDirectoryHandle("sub", { create: true });
  const fh = await sub.getFileHandle("inner.jpg", { create: true });
  const w = await fh.createWritable(); await w.write(await blob(scene(50, 50), "image/jpeg")); await w.close();
}

async function main() {
  const screenshot = process.argv[2];
  const { proc, url } = await startServer();
  const browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2 });
  const page = await context.newPage();
  const requests = [];
  page.on("request", (r) => requests.push(r.url()));
  const pageErrors = [];
  page.on("pageerror", (e) => pageErrors.push(e.message));

  try {
    const fs = require("fs");
    check(fs.existsSync(path.join(ROOT, APP)) && !fs.existsSync(path.join(ROOT, "index.html")),
      `app file is named ${APP} and no index.html exists`);
    await page.goto(url);
    await page.evaluate(seedFixtures, DIR);

    // Page helpers.
    await page.evaluate((dirName) => {
      const dirP = navigator.storage.getDirectory().then((r) => r.getDirectoryHandle(dirName));
      window.showDirectoryPicker = async (opts) => { window.__pickerOpts = opts; return dirP; };
      // "pixelated/x.jpg" reads from the output subfolder.
      window.__file = async (name) => {
        let dir = await dirP;
        const parts = name.split("/");
        if (parts.length === 2) dir = await dir.getDirectoryHandle(parts[0]);
        return (await dir.getFileHandle(parts.at(-1))).getFile();
      };
      window.__outNames = async () => {
        try {
          const out = await (await dirP).getDirectoryHandle("pixelated");
          const names = [];
          for await (const h of out.values()) names.push(h.name);
          return names.sort();
        } catch (err) { return err.name; }
      };
      window.__hash = async (name) => {
        const buf = await (await window.__file(name)).arrayBuffer();
        return [...new Uint8Array(await crypto.subtle.digest("SHA-256", buf))]
          .map((b) => b.toString(16).padStart(2, "0")).join("");
      };
      window.__hashes = async () => {
        const out = {};
        for (const n of ["IMG_2.jpg", "IMG_10.JPG", "rotated_phone.jpeg", "screenshot.png", "Zebra.PNG"]) out[n] = await window.__hash(n);
        return out;
      };
      window.__pixels = async (name) => {
        const bmp = await createImageBitmap(await window.__file(name));
        const c = document.createElement("canvas"); c.width = bmp.width; c.height = bmp.height;
        const g = c.getContext("2d"); g.drawImage(bmp, 0, 0);
        return { w: bmp.width, h: bmp.height, d: g.getImageData(0, 0, bmp.width, bmp.height).data };
      };
      // Standard deviation of the red channel in a square.
      window.__std = async (name, x, y, s) => {
        const { w, d } = await window.__pixels(name);
        const v = [];
        for (let j = y; j < y + s; j++) for (let i = x; i < x + s; i++) v.push(d[(j * w + i) * 4]);
        const m = v.reduce((a, b) => a + b, 0) / v.length;
        return Math.sqrt(v.reduce((a, b) => a + (b - m) ** 2, 0) / v.length);
      };
      window.__px = async (name, x, y) => {
        const { w, d } = await window.__pixels(name);
        const k = (y * w + x) * 4; return [d[k], d[k + 1], d[k + 2], d[k + 3]];
      };
      window.__rowColors = async (name, y, x0, x1) => {
        const { w, d } = await window.__pixels(name);
        const set = new Set();
        for (let i = x0; i < x1; i++) { const k = (y * w + i) * 4; set.add(`${d[k]},${d[k + 1]},${d[k + 2]}`); }
        return set.size;
      };
      window.__head = async (name) => {
        const b = new Uint8Array(await (await window.__file(name)).arrayBuffer());
        const s = new TextDecoder("latin1").decode(b);
        return { first: [...b.subarray(0, 4)], hasExif: s.includes("Exif"), latin1: s.slice(0, 4096) };
      };
      const orig = FileSystemFileHandle.prototype.createWritable;
      window.__writes = 0;
      FileSystemFileHandle.prototype.createWritable = function (...a) {
        window.__writes++;
        if (window.__failNext) {
          window.__failNext = false;
          return Promise.reject(new DOMException("Simulated disk error", "NotReadableError"));
        }
        const delay = window.__delay || 0;
        return new Promise((r) => setTimeout(r, delay)).then(() => orig.apply(this, a));
      };
    }, DIR);

    const original = await page.evaluate(() => window.__hashes());
    const origStdImg2 = await page.evaluate(() => window.__std("IMG_2.jpg", 196, 196, 16));
    const origPngColors = await page.evaluate(() => window.__rowColors("screenshot.png", 130, 60, 240));
    const origPngCorner = await page.evaluate(() => window.__px("screenshot.png", 53, 53));
    await page.evaluate(() => { window.__writes = 0; });

    const text = (sel) => page.textContent(sel);
    const ready = async (pos) => {
      await page.waitForFunction((p) => document.getElementById("stage").dataset.state === "ready" &&
        document.getElementById("pos").textContent === p, pos, { timeout: 10000 });
    };
    const drag = async (iw, ih, x0, y0, x1, y1) => {
      const r = await page.locator("#canvas").boundingBox();
      const sx = (x) => r.x + x / iw * r.width, sy = (y) => r.y + y / ih * r.height;
      await page.mouse.move(sx(x0), sy(y0));
      await page.mouse.down();
      await page.mouse.move(sx((x0 + x1) / 2), sy((y0 + y1) / 2), { steps: 3 });
      await page.mouse.move(sx(x1), sy(y1), { steps: 3 });
      await page.mouse.up();
    };

    // 1. Open folder, listing and order.
    await page.click("#openBtn");
    await ready("1 / 5");
    check((await page.evaluate(() => window.__pickerOpts)).mode === "readwrite", "picker requested readwrite mode");
    check(await text("#fname") === "IMG_2.jpg", "first file in natural order is IMG_2.jpg");
    check(await page.isVisible("#legend"), "key legend is visible");

    // 2. Draw boxes, block size, ellipse toggle, undo, then save.
    await drag(640, 480, 100, 100, 340, 340);
    check((await text("#info")).startsWith("1 box"), "drag adds a box");
    check((await text("#info")).includes("side ÷ 12 (20 px)"), "default block is longest side / 12");
    await page.keyboard.press("ArrowUp");
    await page.keyboard.press("]");
    check((await text("#info")).includes("side ÷ 10 (24 px)"), "Up and ] make the current box blocks bigger");
    await page.keyboard.press("e");
    check((await text("#info")).includes("Next shape: Ellipse"), "E toggles to ellipse");
    await drag(640, 480, 400, 50, 600, 200);
    check((await text("#info")).startsWith("2 boxes"), "second box added");
    await page.keyboard.press("Control+z");
    check((await text("#info")).startsWith("1 box"), "Ctrl+Z removes the last box");
    await page.keyboard.press("e");
    check((await text("#info")).includes("Next shape: Rectangle"), "E toggles back to rectangle");
    if (screenshot) {
      await drag(640, 480, 420, 60, 600, 220);
      await page.keyboard.press("Control+z");
      await page.keyboard.press("e");
      await drag(640, 480, 420, 60, 600, 220);
      await page.keyboard.press("e");
      await page.screenshot({ path: screenshot });
      await page.keyboard.press("Control+z");
    }
    await page.keyboard.press("ArrowRight");
    await ready("2 / 5");
    check(await text("#fname") === "IMG_10.JPG", "Right Arrow moves to IMG_10.JPG (natural order)");
    const h1 = await page.evaluate(() => window.__head("pixelated/IMG_2.jpg"));
    check(h1.first[0] === 0xFF && h1.first[1] === 0xD8, "IMG_2.jpg saved as JPEG");
    check(!h1.hasExif, "JPEG without EXIF is saved without EXIF");
    check(await page.evaluate(() => window.__hash("IMG_2.jpg")) === original["IMG_2.jpg"], "original IMG_2.jpg is not changed by a save");
    const stdAfter = await page.evaluate(() => window.__std("pixelated/IMG_2.jpg", 196, 196, 16));
    check(origStdImg2 > 20 && stdAfter < 6, `box region is pixelated (std ${origStdImg2.toFixed(1)} -> ${stdAfter.toFixed(1)})`);
    const outside = await page.evaluate(() => window.__std("pixelated/IMG_2.jpg", 450, 380, 16));
    check(outside > 20, `region outside the box keeps detail (std ${outside.toFixed(1)})`);

    // 3. No boxes: skip without a write. Byte-identical.
    await page.keyboard.press("ArrowRight");
    await ready("3 / 5");
    check(await text("#fname") === "rotated_phone.jpeg", "third file is rotated_phone.jpeg");
    check(await page.evaluate(() => window.__hash("IMG_10.JPG")) === original["IMG_10.JPG"], "IMG_10.JPG (no boxes) is byte-identical");

    // 4. Rotation from EXIF.
    const dims = await page.evaluate(() => { const c = document.getElementById("canvas"); return [c.width, c.height]; });
    check(dims[0] < dims[1], `rotated photo shows as portrait (${dims[0]}x${dims[1]})`);

    // 5. Left Arrow writes nothing. Saved photo shows a warning.
    const writesBefore = await page.evaluate(() => window.__writes);
    await page.keyboard.press("ArrowLeft");
    await ready("2 / 5");
    await page.keyboard.press("ArrowLeft");
    await ready("1 / 5");
    check(await page.evaluate(() => window.__writes) === writesBefore, "Left Arrow does not write");
    check(await page.isVisible("#warn") && (await text("#warn")).includes("pixelated folder"), "saved photo shows the saved-copy warning");
    check(await page.isVisible("#savedBadge"), "saved badge is shown");
    check((await text("#info")).startsWith("1 box"), "boxes of a saved photo stay editable");
    const savedHash = await page.evaluate(() => window.__hash("pixelated/IMG_2.jpg"));
    await page.keyboard.press("ArrowRight");
    await ready("2 / 5");
    check(!(await page.isVisible("#warn")), "warning hidden on an unsaved photo");
    await page.keyboard.press("ArrowRight");
    await ready("3 / 5");
    check(await page.evaluate(() => window.__hash("pixelated/IMG_2.jpg")) === savedHash &&
      await page.evaluate(() => window.__writes) === writesBefore, "Right Arrow on a saved photo with unchanged boxes does not write");

    // 6. Esc clears, then save the rotated photo.
    await drag(300, 400, 20, 150, 120, 250);
    await drag(300, 400, 150, 150, 250, 250);
    await page.keyboard.press("Escape");
    check((await text("#info")).startsWith("0 boxes"), "Esc clears all boxes");
    await drag(300, 400, 40, 300, 200, 380);
    await page.keyboard.press("ArrowRight");
    await ready("4 / 5");
    const rot = await page.evaluate(async () => {
      const p = await window.__pixels("pixelated/rotated_phone.jpeg");
      return { w: p.w, h: p.h, red: await window.__px("pixelated/rotated_phone.jpeg", 270, 30), head: await window.__head("pixelated/rotated_phone.jpeg") };
    });
    check(rot.w === 300 && rot.h === 400, `rotated photo saved upright (${rot.w}x${rot.h})`);
    check(rot.red[0] > 200 && rot.red[1] < 60 && rot.red[2] < 60, "EXIF marker corner is at the top right after rotation");
    check(rot.head.latin1.split("2024:05:06 07:08:09").length - 1 === 3, "saved JPEG keeps the date taken (DateTime, DateTimeOriginal, DateTimeDigitized)");
    check(rot.head.latin1.includes("+02:00"), "saved JPEG keeps the time zone offset");
    check(!rot.head.latin1.includes("LEAKGPS") && !rot.head.latin1.includes("LEAKMAKE"), "saved JPEG drops GPS and other EXIF tags");
    check(await page.evaluate(() => window.__std("pixelated/rotated_phone.jpeg", 100, 330, 12)) < 6, "rotated photo box is pixelated in display coordinates");

    // 7. Write failure shows an error and keeps the photo. Right Arrow blocked while writing.
    await page.keyboard.press("e");
    await drag(500, 400, 50, 50, 250, 210);
    await page.evaluate(() => { window.__failNext = true; });
    await page.keyboard.press("ArrowRight");
    await page.waitForSelector("#error", { state: "visible" });
    check((await text("#errorText")).includes("Simulated disk error"), "write failure shows the error banner");
    check(await text("#pos") === "4 / 5", "photo stays open after a write failure");
    check(!(await page.evaluate(() => window.__outNames())).includes("screenshot.png"), "failed write leaves no copy");
    await page.evaluate(() => { window.__delay = 600; });
    await page.keyboard.press("ArrowRight");
    await page.waitForSelector("#busy", { state: "visible" });
    const infoBusy = await text("#info");
    await page.keyboard.press("ArrowUp");
    check(await text("#info") === infoBusy, "block size keys are ignored during a write");
    await page.keyboard.press("ArrowRight");
    await page.keyboard.press("ArrowRight");
    await ready("5 / 5");
    await page.evaluate(() => { window.__delay = 0; });
    check(await text("#fname") === "Zebra.PNG", "Right Arrow presses during a write are ignored (one step only)");
    check(!(await page.isVisible("#error")), "error banner clears after a successful save");
    const png = await page.evaluate(async () => ({
      head: await window.__head("pixelated/screenshot.png"),
      colors: await window.__rowColors("pixelated/screenshot.png", 130, 60, 240),
      corner: await window.__px("pixelated/screenshot.png", 53, 53),
    }));
    check(png.head.first.join() === "137,80,78,71", "PNG saved as PNG");
    check(origPngColors > 100 && png.colors <= 12, `ellipse center row is blocky (${origPngColors} -> ${png.colors} colors)`);
    check(png.corner.join() === origPngCorner.join(), "pixel outside the ellipse but inside its bounding box is unchanged");

    // 8. Last photo skipped, Done screen counts.
    await page.keyboard.press("ArrowRight");
    await page.waitForSelector("#done", { state: "visible" });
    check(await text("#savedCount") === "3", "Done screen: saved 3");
    check(await text("#skippedCount") === "2", "Done screen: skipped 2");
    check(await page.evaluate(() => window.__hash("Zebra.PNG")) === original["Zebra.PNG"], "Zebra.PNG (no boxes) is byte-identical");
    check(await page.evaluate(() => window.__hash("IMG_10.JPG")) === original["IMG_10.JPG"], "IMG_10.JPG still byte-identical at the end");
    check(JSON.stringify(await page.evaluate(() => window.__hashes())) === JSON.stringify(original), "all originals are byte-identical");
    const outNames = await page.evaluate(() => window.__outNames());
    check(JSON.stringify(outNames) === JSON.stringify(["IMG_2.jpg", "rotated_phone.jpeg", "screenshot.png"]),
      `pixelated folder holds only edited photos with original names (${outNames})`);
    await page.keyboard.press("ArrowLeft");
    await ready("5 / 5");
    check(true, "Left Arrow on the Done screen returns to the last photo");

    // 9. A new session marks copies saved earlier and does not write them again.
    await page.keyboard.press("ArrowRight");
    await page.waitForSelector("#done", { state: "visible" });
    const writesDone = await page.evaluate(() => window.__writes);
    await page.click("#againBtn");
    await ready("1 / 5");
    check(await page.isVisible("#savedBadge") && (await text("#info")).startsWith("0 boxes"), "new session marks an earlier copy as saved");
    await page.keyboard.press("ArrowRight");
    await ready("2 / 5");
    check(await page.evaluate(() => window.__writes) === writesDone, "new session does not rewrite an earlier copy without boxes");

    // 10. Privacy and errors.
    const foreign = requests.filter((u) => u !== url);
    check(foreign.length === 0, `no requests besides bulk-speed-pixelator-index.html (${foreign.join(", ") || "none"})`);
    check(pageErrors.length === 0, `no page errors (${pageErrors.join("; ") || "none"})`);
  } catch (err) {
    check(false, `test aborted: ${err.stack || err}`);
  } finally {
    await browser.close();
    proc.kill();
  }
  const failed = results.filter((r) => !r.ok).length;
  console.log(`\n${results.length - failed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
}

main();
