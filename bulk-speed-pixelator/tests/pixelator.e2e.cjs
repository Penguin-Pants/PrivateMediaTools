// End-to-end test for the Python launcher and bulk-speed-pixelator-index.html.
// Run: node tests/pixelator.e2e.cjs [screenshot.png]
// Needs Node, Playwright with Chromium and the Python packages in requirements.txt.
// Set PYTHON to a Python with those packages if you do not use .venv.
// The folder dialog cannot run headless, so the server runs with --pick <fixture folder>.
"use strict";

const fs = require("fs");
const os = require("os");
const path = require("path");
const crypto = require("crypto");
const { spawn, execFileSync } = require("child_process");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const APP = "bulk-speed-pixelator-index.html";   // fixed name; never index.html
const PY = process.env.PYTHON || path.join(ROOT, ".venv/bin/python");
const NAMES = ["IMG_2.jpg", "IMG_10.JPG", "phone.HEIC", "rotated_phone.jpeg", "screenshot.png", "Zebra.PNG"];
const results = [];
const check = (ok, msg) => { results.push({ ok: !!ok, msg }); console.log(`${ok ? "PASS" : "FAIL"} ${msg}`); };

function startServer(folder, home) {
  return new Promise((resolve, reject) => {
    const proc = spawn(PY, ["-u", "pixelator_server.py", "--no-browser", "--port", "0", "--pick", folder,
      "--idle-exit", "600", "--save-delay", "0.8", "--boxes-dir", home],
      { cwd: ROOT, env: { ...process.env, PRIVATE_MEDIA_JOB: "" } });
    let err = "";
    proc.stdout.on("data", (buf) => {
      const m = /(http:\/\/127\.0\.0\.1:\d+\/#t=[0-9a-f]+)/.exec(buf.toString());
      if (m) resolve({ proc, url: m[1] });
    });
    proc.stderr.on("data", (buf) => { err += buf; });
    proc.on("error", reject);
    proc.on("exit", (code) => reject(new Error(`server exited (${code}): ${err}`)));
    setTimeout(() => reject(new Error(`server did not start: ${err}`)), 15000);
  });
}

const sha = (file) => crypto.createHash("sha256").update(fs.readFileSync(file)).digest("hex");
const inspect = (file, x, y, size) =>
  JSON.parse(execFileSync(PY, [path.join(ROOT, "tests/inspect_output.py"), file, String(x), String(y), String(size)]).toString());

async function main() {
  const screenshot = process.argv[2];
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "pix-e2e-"));
  execFileSync(PY, [path.join(ROOT, "tests/make_fixtures.py"), folder]);
  const src = (n) => path.join(folder, n);
  const out = (n) => path.join(folder, "pixelated", n);
  const hashes = () => Object.fromEntries(NAMES.map((n) => [n, sha(src(n))]));
  const outNames = () => (fs.existsSync(out("")) ? fs.readdirSync(out("")).sort() : []);
  // Hash and modified time of every copy, to prove that nothing was written.
  const copies = () => JSON.stringify(outNames().map((n) => [n, sha(out(n)), fs.statSync(out(n)).mtimeMs]));
  const original = hashes();

  const home = fs.mkdtempSync(path.join(os.tmpdir(), "pix-home-"));
  const { proc, url } = await startServer(folder, home);
  const origin = new URL(url).origin + "/";
  const browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2 });
  const page = await context.newPage();
  const requests = [];
  page.on("request", (r) => requests.push(r.url()));
  const pageErrors = [];
  page.on("pageerror", (e) => pageErrors.push(e.message));

  try {
    check(fs.existsSync(path.join(ROOT, APP)) && !fs.existsSync(path.join(ROOT, "index.html")),
      `app file is named ${APP} and no index.html exists`);
    await page.goto(url);

    const text = (sel) => page.textContent(sel);
    const ready = async (pos) => {
      await page.waitForFunction((p) => document.getElementById("stage").dataset.state === "ready" &&
        document.getElementById("pos").textContent === p, pos, { timeout: 20000 });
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
    await ready("1 / 6");
    check(await text("#fname") === "IMG_2.jpg", "first file in natural order is IMG_2.jpg");
    check(await text("#folder") === folder, "status bar shows the folder");
    check(await page.isVisible("#legend"), "key legend is visible");
    const look = await page.evaluate(async () => { await document.fonts.ready; return {
      dark: getComputedStyle(document.documentElement).colorScheme, back: getComputedStyle(document.body.parentElement).backgroundColor,
      font: [...document.fonts].some((f) => f.status === "loaded" && f.family.includes("Inter")) }; });
    check(look.dark === "dark" && look.back === "rgb(21, 16, 25)" && look.font, "page is dark in a light browser and uses the local font");

    // Outlines must stand out from any photo: compare each line with flat photos of many colors.
    const weakest = await page.evaluate(async () => {
      const light = (d) => [0.2126, 0.7152, 0.0722].reduce((sum, part, i) => {
        const v = d[i] / 255; return sum + part * (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4); }, 0);
      const real = S.bitmap, name = current().id, levels = [0, 64, 128, 192, 255];
      const box = (x) => ({ x, y: 100, w: 200, h: 200, n: 12, shape: "rect" });
      S.boxesById.set(name, [box(50), box(350)]);   // the second box is the current one
      let least = 21;
      for (const r of levels) for (const g of levels) for (const b of levels) {
        const photo = new OffscreenCanvas(real.width, real.height), c = photo.getContext("2d");
        c.fillStyle = `rgb(${r},${g},${b})`; c.fillRect(0, 0, photo.width, photo.height);
        S.bitmap = photo; render();
        const k = canvas.width / photo.width, back = light([r, g, b]);
        for (const x of [50, 350]) {
          let best = 1;
          const line = ctx.getImageData((x - 10) * k, 180 * k, 20 * k, 30 * k).data;
          for (let i = 0; i < line.length; i += 4) {
            const l = light(line.subarray(i, i + 3));
            best = Math.max(best, (Math.max(l, back) + 0.05) / (Math.min(l, back) + 0.05));
          }
          least = Math.min(least, best);
        }
      }
      S.bitmap = real; S.boxesById.delete(name); render(); updateStatus();
      return least;
    });
    check(weakest >= 3, `box outlines have a contrast of 3:1 or more on 125 photo colors (least ${weakest.toFixed(2)})`);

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
      await page.keyboard.press("e");
      await drag(640, 480, 420, 60, 600, 220);
      await page.keyboard.press("e");
      await page.screenshot({ path: screenshot });
      await page.keyboard.press("Control+z");
    }
    await page.keyboard.press("ArrowRight");
    await ready("2 / 6");
    check(await text("#fname") === "IMG_10.JPG", "Right Arrow moves to IMG_10.JPG (natural order)");
    const j1 = inspect(out("IMG_2.jpg"), 196, 196, 16);
    check(j1.format === "JPEG", "IMG_2.jpg saved as JPEG");
    check(sha(src("IMG_2.jpg")) === original["IMG_2.jpg"], "original IMG_2.jpg is not changed by a save");
    const std0 = inspect(src("IMG_2.jpg"), 196, 196, 16).std;
    check(std0 > 20 && j1.std < 6, `box region is pixelated (std ${std0.toFixed(1)} -> ${j1.std.toFixed(1)})`);
    const outside = inspect(out("IMG_2.jpg"), 450, 380, 16).std;
    check(outside > 20, `region outside the box keeps detail (std ${outside.toFixed(1)})`);

    // 3. No boxes: skip without a write. Byte-identical.
    await page.keyboard.press("ArrowRight");
    await ready("3 / 6");
    check(await text("#fname") === "phone.HEIC", "third file is phone.HEIC");
    check(sha(src("IMG_10.JPG")) === original["IMG_10.JPG"] && !fs.existsSync(out("IMG_10.JPG")),
      "IMG_10.JPG (no boxes) is byte-identical and not copied");

    // 4. HEIC shows upright and saves as HEIC.
    let dims = await page.evaluate(() => { const c = document.getElementById("canvas"); return [c.width, c.height]; });
    check(dims[0] < dims[1], `HEIC photo shows as portrait (${dims[0]}x${dims[1]})`);
    await drag(300, 400, 230, 0, 300, 70);
    await page.keyboard.press("ArrowRight");
    await ready("4 / 6");
    const h = inspect(out("phone.HEIC"), 240, 0, 60);
    const h0 = inspect(src("phone.HEIC"), 240, 0, 60);
    check(h.format === "HEIF" && h.w === 300 && h.h === 400, `HEIC copy is HEIC and upright (${h.format} ${h.w}x${h.h})`);
    check(h.std < h0.std / 2, `HEIC face is pixelated (std ${h0.std.toFixed(1)} -> ${h.std.toFixed(1)})`);
    check(h.exif.make === "LEAKMAKE" && h.exif.gps && h.exif.date === "2024:05:06 07:08:09",
      "HEIC copy keeps Make, GPS and date taken");

    // 5. Left Arrow writes nothing. Saved photo shows a warning.
    const before = copies();
    await page.keyboard.press("ArrowLeft");
    await ready("3 / 6");
    check(await page.isVisible("#warn") && (await text("#warn")).includes("pixelated folder"), "saved photo shows the saved-copy warning");
    check(await page.isVisible("#savedBadge"), "saved badge is shown");
    check((await text("#info")).startsWith("1 box"), "boxes of a saved photo stay editable");
    await page.keyboard.press("ArrowLeft");
    await ready("2 / 6");
    check(!(await page.isVisible("#warn")), "warning hidden on an unsaved photo");
    check(copies() === before, "Left Arrow does not write");
    await page.keyboard.press("ArrowRight");
    await ready("3 / 6");
    await page.keyboard.press("ArrowRight");
    await ready("4 / 6");
    check(copies() === before, "Right Arrow on a saved photo with unchanged boxes does not write");

    // 6. Esc clears, then save the rotated JPEG.
    dims = await page.evaluate(() => { const c = document.getElementById("canvas"); return [c.width, c.height]; });
    check(dims[0] < dims[1], `rotated JPEG shows as portrait (${dims[0]}x${dims[1]})`);
    await drag(300, 400, 20, 150, 120, 250);
    await drag(300, 400, 150, 150, 250, 250);
    await page.keyboard.press("Escape");
    check((await text("#info")).startsWith("0 boxes"), "Esc clears all boxes");
    await drag(300, 400, 230, 0, 300, 70);
    await page.keyboard.press("ArrowRight");
    await ready("5 / 6");
    const r = inspect(out("rotated_phone.jpeg"), 240, 0, 60);
    const r0 = inspect(src("rotated_phone.jpeg"), 240, 0, 60);
    check(r.format === "JPEG" && r.w === 300 && r.h === 400, `rotated JPEG copy shows upright (${r.w}x${r.h})`);
    check(r.std < r0.std / 2, `rotated JPEG face is pixelated in display coordinates (std ${r0.std.toFixed(1)} -> ${r.std.toFixed(1)})`);
    check(r.exif.orientation === 6, "JPEG copy keeps the stored Orientation");
    check(r.exif.make === "LEAKMAKE" && r.exif.gps && r.exif.date === "2024:05:06 07:08:09",
      "JPEG copy keeps Make, GPS and date taken");

    // 7. Write failure shows an error and keeps the photo. Right Arrow blocked while writing.
    await page.keyboard.press("e");
    await drag(500, 400, 50, 50, 250, 210);
    fs.mkdirSync(out("screenshot.png"));
    await page.keyboard.press("ArrowRight");
    await page.waitForSelector("#error", { state: "visible", timeout: 20000 });
    check((await text("#errorText")).includes("Could not save screenshot.png:"), "write failure shows the error banner");
    check(await text("#pos") === "5 / 6", "photo stays open after a write failure");
    fs.rmdirSync(out("screenshot.png"));
    check(!outNames().includes("screenshot.png"), "failed write leaves no copy");
    await page.keyboard.press("ArrowRight");
    await page.waitForSelector("#busy", { state: "visible" });
    const infoBusy = await text("#info");
    await page.keyboard.press("ArrowUp");
    check(await text("#info") === infoBusy, "block size keys are ignored during a write");
    await page.keyboard.press("ArrowRight");
    await page.keyboard.press("ArrowRight");
    await ready("6 / 6");
    check(await text("#fname") === "Zebra.PNG", "Right Arrow presses during a write are ignored (one step only)");
    check(!(await page.isVisible("#error")), "error banner clears after a successful save");
    const p = inspect(out("screenshot.png"), 140, 120, 20);
    const p0 = inspect(src("screenshot.png"), 140, 120, 20);
    check(p.format === "PNG", "PNG saved as PNG");
    check(p.std < p0.std / 3, `ellipse center is blocky (std ${p0.std.toFixed(1)} -> ${p.std.toFixed(1)})`);
    check(inspect(out("screenshot.png"), 51, 51, 5).std === inspect(src("screenshot.png"), 51, 51, 5).std,
      "pixels outside the ellipse but inside its bounding box are unchanged");

    // 8. Last photo skipped, Done screen counts.
    await page.keyboard.press("ArrowRight");
    await page.waitForSelector("#done", { state: "visible" });
    check(await text("#savedCount") === "4", "Done screen: saved 4");
    check(await text("#skippedCount") === "2", "Done screen: skipped 2");
    check(await page.isVisible("#openOutBtn"), "Done screen shows Open pixelated folder");
    check(JSON.stringify(hashes()) === JSON.stringify(original), "all originals are byte-identical");
    const names = outNames();
    check(JSON.stringify(names) === JSON.stringify(["IMG_2.jpg", "phone.HEIC", "rotated_phone.jpeg", "screenshot.png"]),
      `pixelated folder holds only edited photos with original names (${names})`);
    await page.keyboard.press("ArrowLeft");
    await ready("6 / 6");
    check(true, "Left Arrow on the Done screen returns to the last photo");

    // 9. A new session marks copies saved earlier and does not write them again.
    await page.keyboard.press("ArrowRight");
    await page.waitForSelector("#done", { state: "visible" });
    const done = copies();
    await page.click("#againBtn");
    await ready("1 / 6");
    check(await page.isVisible("#savedBadge") && (await text("#info")).startsWith("1 box"), "new session marks an earlier copy as saved and shows its boxes");
    await page.keyboard.press("ArrowRight");
    await ready("2 / 6");
    check(copies() === done, "new session does not rewrite an earlier copy without boxes");

    // Real local inference. No photo is written just by preloading or going back.
    execFileSync(PY, ["-c", "from make_fixtures import cartoon; import sys; cartoon().save(sys.argv[1])",
      src("face1.png")], { cwd: path.join(ROOT, "tests") });
    fs.copyFileSync(src("face1.png"), src("face2.png"));
    await page.reload();
    const start = requests.length;
    await page.click("#openBtn");
    await ready("1 / 8");
    await page.waitForFunction(() => S.cache.get(1)?.bitmap != null);
    const previews = () => requests.slice(start).filter(u => u.includes("/api/image?"));
    check(previews().length === 2 && previews().every(u => u.includes("faces=1")),
      "only the current and next photos request local detection");
    check((await text("#info")).startsWith("0 boxes") && (await text("#info")).includes("1 face found, 1 not covered") &&
      !fs.existsSync(out("face1.png")) && !fs.existsSync(out("face2.png")), "a found face is outlined but not covered, and no photo is written");
    const face = () => page.evaluate(() => openFaces()[0]);
    const clean = await page.evaluate(() => { const f = openFaces()[0], k = canvas.width / S.bitmap.width, m = 8 / scale;
      const area = [(f.x + m) * k, (f.y + m) * k, (f.w - 2 * m) * k, (f.h - 2 * m) * k].map(Math.round);
      const shown = ctx.getImageData(...area).data, c = new OffscreenCanvas(canvas.width, canvas.height).getContext("2d");
      c.imageSmoothingQuality = "high"; c.setTransform(k, 0, 0, k, 0, 0); c.drawImage(S.bitmap, 0, 0);
      const real = c.getImageData(...area).data; return shown.every((v, i) => Math.abs(v - real[i]) < 3); });
    check(clean, "the picture inside the outline is sharp");
    // A click covers the face, also if the hand moves a little.
    const click = async (jitter = 0, button = "left") => {
      const p = await page.evaluate(() => { const f = openFaces()[0] || boxes()[0], r = canvas.getBoundingClientRect();
        return { x: r.x + (f.x + f.w / 2) * scale, y: r.y + (f.y + f.h / 2) * scale }; });
      await page.mouse.move(p.x, p.y);
      await page.mouse.down({ button });
      await page.mouse.move(p.x + jitter, p.y + jitter);
      await page.mouse.up({ button });
    };
    const found = await face();
    await click(3);
    const covers = await page.evaluate(() => boxes());
    check(covers.length === 1 && ["x", "y", "w", "h"].every((k) => covers[0][k] === found[k]) && !(await face()), "a click covers exactly the outlined face");
    await click(0, "right");
    check((await page.evaluate(() => boxes().length)) === 0 && !!(await face()), "a right-click uncovers it and the outline comes back");
    await click();
    await page.keyboard.press("Control+z");
    check(!!(await face()), "Ctrl+Z also brings the outline back");
    await click();
    await page.keyboard.press("ArrowRight");
    await ready("2 / 8");
    check(fs.existsSync(out("face1.png")) && sha(out("face1.png")) !== sha(src("face1.png")),
      "Right Arrow saves the covered face");
    check(previews().filter(u => u.includes("face2.png")).length === 1 &&
      (await text("#info")).includes("1 not covered"), "the faces of the next photo come from the prefetch");
    await click();
    const box = () => page.evaluate(() => boxes()[0]);
    const initial = await box();
    await drag(320, 260, 160, 130, 170, 130);
    const moved = await box();
    check(moved.x > initial.x && moved.w === initial.w, "drag inside moves the box");
    await drag(320, 260, moved.x, moved.y, moved.x + 25, moved.y + 25);
    check((await box()).w < moved.w, "drag a corner resizes the box");
    await page.keyboard.press("Escape");
    await page.keyboard.press("ArrowRight");
    await ready("3 / 8");
    await page.keyboard.press("ArrowLeft");
    await ready("2 / 8");
    check(!fs.existsSync(out("face2.png")) && !(await box()), "cleared boxes stay cleared on return");
    await page.reload();
    await page.uncheck("#autoFaces");
    await page.click("#openBtn");
    await ready("1 / 8");
    await page.keyboard.press("ArrowRight");
    await ready("2 / 8");
    check(!(await box()) && !(await face()), "manual mode finds no faces");

    // 10. Privacy and errors.
    const foreign = requests.filter((u) => !u.startsWith(origin));
    check(foreign.length === 0, `no requests outside ${origin} (${foreign.join(", ") || "none"})`);
    const paths = [...new Set(requests.map((u) => new URL(u).pathname))];
    check(paths.every((x) => x === "/" || x.startsWith("/api/") || x.startsWith("/design/")), `only the page, /design/* and /api/* are requested (${paths.join(", ")})`);
    check(pageErrors.length === 0, `no page errors (${pageErrors.join("; ") || "none"})`);
  } catch (err) {
    check(false, `test aborted: ${err.stack || err}`);
  } finally {
    await browser.close();
    proc.kill();
    fs.rmSync(folder, { recursive: true, force: true });
    fs.rmSync(home, { recursive: true, force: true });
  }
  const failed = results.filter((x) => !x.ok).length;
  console.log(`\n${results.length - failed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
}

main().catch((err) => { console.log(`FAIL test aborted: ${err.stack || err}`); console.log("\n0 passed, 1 failed"); process.exit(1); });
