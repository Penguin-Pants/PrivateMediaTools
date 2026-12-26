// End-to-end test of the page with the real server.
// Run: node tests/watermark.e2e.cjs [screenshot folder]
// It needs Playwright with Chromium. PYTHON is the Python with the packages of requirements.txt.
"use strict";
const fs = require("fs"), os = require("os"), path = require("path");
const { spawn, execFileSync } = require("child_process");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const PY = process.env.PYTHON || path.join(ROOT, ".venv/bin/python");
const shots = process.argv[2];
let failed = 0;
const check = (ok, text) => { if (!ok) failed++; console.log(`${ok ? "PASS" : "FAIL"} ${text}`); };
const python = (code, ...args) => execFileSync(PY, ["-W", "ignore", "-c", code, ...args], { cwd: path.join(ROOT, "tests"), encoding: "utf8" }).trim();

const servers = [];
function start(data, args, job) {
  const env = { ...process.env, PRIVATE_MEDIA_JOB: job || "" };
  const proc = spawn(PY, ["-u", "-W", "ignore", "watermark_server.py", "--no-browser", "--data", data, ...args], { cwd: ROOT, env });
  servers.push(proc);
  let err = "";
  proc.stderr.on("data", (text) => { err += text; });
  return new Promise((resolve, reject) => {
    proc.stdout.on("data", (text) => { const m = /http:\S+/.exec(text); if (m) resolve(m[0]); });
    proc.on("exit", (code) => reject(new Error(`server exit ${code}: ${err}`)));
  });
}

async function main() {
  const work = fs.mkdtempSync(path.join(os.tmpdir(), "watermark-"));
  const photos = path.join(work, "photos"), data = path.join(work, "data"), job = path.join(work, "Garden party");
  python("import fixtures, sys; fixtures.make_folder(sys.argv[1])", photos);
  fs.writeFileSync(path.join(photos, "broken.jpg"), "no photo");
  const svg = python("import fixtures; print(fixtures.SVG)");
  fs.mkdirSync(path.join(job, "originals"), { recursive: true });
  fs.copyFileSync(path.join(photos, "IMG_2.jpg"), path.join(job, "originals", "IMG_2.jpg"));
  const revision = python("import os,sys; s=os.stat(sys.argv[1]); print(f'{s.st_size}-{s.st_mtime_ns}-{s.st_ino}')", path.join(job, "originals", "IMG_2.jpg"));
  fs.writeFileSync(path.join(job, "job.json"), JSON.stringify({ format: "private-media-tools-job", version: 1, name: "Garden party",
    state: "ready", items: [{ id: "a", kind: "photo", current: "originals/IMG_2.jpg", covered: null, selected: true, status: "approved",
      check: { file: "originals/IMG_2.jpg", stamp: revision, faces: [] } },
      { id: "b", kind: "photo", current: "originals/other.jpg", status: "new" }] }));

  const browser = await chromium.launch();
  const open = async (url) => {
    const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2, colorScheme: "light" })).newPage();
    page.on("pageerror", (e) => check(false, `page error: ${e.message}`));
    page.on("console", (m) => { if (/Content Security Policy/.test(m.text())) check(false, m.text()); });
    page.on("request", (r) => { if (!/^(http:\/\/127\.0\.0\.1:|blob:|data:)/.test(r.url())) check(false, `outside request ${r.url()}`); });
    await page.goto(url);
    return page;
  };
  const shot = async (page, name) => { if (shots) await page.screenshot({ path: path.join(shots, name) }); };
  const text = (page, id) => page.locator(id).innerText();
  // Color of the preview at a part of its width and height.
  const color = (page, x, y) => page.evaluate(([x, y]) => {
    const c = document.getElementById("canvas");
    return [...c.getContext("2d").getImageData(Math.floor(c.width * x), Math.floor(c.height * y), 1, 1).data].slice(0, 3);
  }, [x, y]);
  const isPink = (c) => c[0] > 200 && c[1] < 80 && c[2] > 100 && c[2] < 170;
  const slide = (page, id, value) => page.locator(id).evaluate((el, v) => { el.value = v; el.dispatchEvent(new Event("input", { bubbles: true })); }, value);

  const page = await open(await start(data, ["--pick", photos]));
  await page.waitForFunction(() => !document.getElementById("logoButton").disabled);
  check(await page.evaluate(() => getComputedStyle(document.body).colorScheme) === "dark", "the page is dark in a light browser");
  check(await page.locator("#run").isDisabled(), "a run needs a logo and photos");
  await shot(page, "1-start.png");

  await page.setInputFiles("#logoFile", { name: "bad.svg", mimeType: "image/svg+xml", buffer: Buffer.from("<svg") });
  await page.waitForSelector("#error:not([hidden])");
  check((await text(page, "#error")).includes("cannot be read"), "a damaged SVG has a clear message");
  // An SVG with a script, a link and a size in percent.
  const wild = svg.replace("<svg ", '<svg width="100%" height="100%" ').replace("</svg>",
    '<script>parent.hacked = 1</script><image href="https://example.com/x.png" width="1" height="1"/></svg>');
  await page.setInputFiles("#logoFile", { name: "logo.svg", mimeType: "image/svg+xml", buffer: Buffer.from(wild) });
  await page.waitForSelector("#logoView:not([hidden])");
  check(await page.locator("#logoView").evaluate((i) => i.naturalWidth === 3000 && i.naturalHeight === 1500), "the SVG becomes a large picture with the correct shape");
  check(!(await page.evaluate(() => window.hacked)), "a script in the SVG does not run");

  await page.click("#pick");
  await page.waitForFunction(() => document.getElementById("stageText").hidden === false && /cannot be shown/.test(document.getElementById("stageText").textContent));
  check((await text(page, "#folder")).endsWith("5 photos"), "the folder shows its photos");
  check((await text(page, "#skipped summary")).startsWith("1 other file"), "other files are named");
  const ready = (name) => page.waitForFunction((n) => document.getElementById("name").textContent === n && document.getElementById("stageText").hidden, name);
  await page.click("#next");
  await ready("IMG_2.jpg");
  await slide(page, "#opacity", 100);
  check(isPink(await color(page, 0.93, 0.93)), "the logo starts at the bottom right");
  await page.locator('#grid input[value="0,0"]').focus();
  await page.keyboard.press("ArrowRight");
  check(await page.locator('#grid input[value="0.5,0"]').isChecked(), "the position works with the keyboard");
  check(isPink(await color(page, 0.55, 0.08)), "the logo moves to the top center");
  await slide(page, "#size", 50);

  // Drag the logo to the left edge, outside the photo. It stops at the margin.
  const box = await page.locator("#canvas").boundingBox();
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.1);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.3, box.y + box.height * 0.5, { steps: 4 });
  await page.mouse.move(box.x - 50, box.y + box.height * 0.5, { steps: 4 });
  await page.mouse.up();
  const at = await page.evaluate(() => S.settings);
  check(at.x === 0 && at.y > 0.45 && at.y < 0.7, `the logo can be dragged and stays inside (${at.x}, ${at.y.toFixed(2)})`);
  await page.locator("#canvas").focus();
  await page.keyboard.press("ArrowRight");
  check((await page.evaluate(() => S.settings.x)) === 0.01, "the arrow keys move the logo");

  const cases = [];
  for (const [w, h] of [[4032, 3024], [3024, 4032], [777, 333]]) for (const size of [1, 33, 100]) for (const x of [0, 0.37, 1])
    cases.push([w, h, 300, 151, { size, margin: 3.5, opacity: 70, x, y: 1 - x }]);
  const same = python("import json, sys, fixtures, watermark; print(json.dumps([watermark.place(*c) for c in json.loads(sys.argv[1])]))", JSON.stringify(cases));
  check(JSON.stringify(await page.evaluate((all) => all.map((c) => place(...c)), cases)) === JSON.stringify(JSON.parse(same)), "the page and the program use the same position");

  await page.click('#grid label:has(input[value="1,1"])');
  await slide(page, "#size", 30);
  await slide(page, "#opacity", 100);
  await shot(page, "2-landscape.png");
  await page.click("#next");
  await ready("IMG_10.JPG");
  check(isPink(await color(page, 0.93, 0.93)), "a portrait photo gets the logo at the same position");
  await shot(page, "3-portrait.png");
  await page.click("#run");
  await page.waitForSelector("#result:not([hidden])", { timeout: 60000 });
  const result = await text(page, "#result");
  check(result.includes("4 photos have a watermarked copy") && result.includes("broken.jpg"), `the result shows the copies and the photo that failed: ${result.replace(/\s+/g, " ")}`);
  check((await text(page, "#runText")).includes("4 earlier copies will be replaced"), "the next run tells that it replaces copies");
  await shot(page, "4-done.png");
  // The saved copies look as the preview.
  const saved = JSON.parse(python(`
import json, sys, pathlib, fixtures
from PIL import Image, ImageOps
out = {}
for p in pathlib.Path(sys.argv[1]).iterdir():
    im = ImageOps.exif_transpose(Image.open(p)).convert("RGB")
    out[p.name] = im.getpixel((int(im.width * 0.93), int(im.height * 0.93)))
print(json.dumps(out))`, path.join(photos, "watermarked")));
  check(Object.keys(saved).length === 4 && Object.values(saved).every(isPink), `each copy has the logo at the bottom right ${JSON.stringify(saved)}`);

  const second = await open(await start(data, ["--pick", photos], job));
  await second.waitForFunction(() => document.getElementById("name").textContent === "IMG_2.jpg" && document.getElementById("stageText").hidden);
  check((await text(second, "#folder")).startsWith("Job: Garden party"), "a job opens at once");
  check((await text(second, "#note")).includes("without current approval"), "the job warns about unchecked faces");
  check(await second.evaluate(() => S.settings.size === 30 && S.logo.width === 3000), "the last logo and settings are ready");
  await second.click("#run");
  await second.waitForSelector("#result:not([hidden])");
  check(JSON.parse(fs.readFileSync(path.join(job, "job.json"))).items[0].watermarked === "watermarked/IMG_2.jpg", "the job names the copy");
  await shot(second, "5-job.png");
  await second.setViewportSize({ width: 400, height: 800 });
  check(await second.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "a narrow window has no sideways scroll");

  await browser.close();
  servers.forEach((s) => s.kill());
  await new Promise((resolve) => setTimeout(resolve, 300));
  fs.rmSync(work, { recursive: true, force: true, maxRetries: 5 });
  console.log(failed ? `${failed} checks failed` : "All checks passed");
  process.exit(failed ? 1 : 0);
}
main().catch((err) => { console.error(err); servers.forEach((s) => s.kill()); process.exit(1); });
