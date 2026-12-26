// End-to-end test: boxes survive a closed browser, and the tool works on a job folder.
// Run: node tests/resume.e2e.cjs [screenshot folder]
// It needs the same setup as pixelator.e2e.cjs.
"use strict";

const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawn, execFileSync } = require("child_process");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const PY = process.env.PYTHON || path.join(ROOT, ".venv/bin/python");
const shots = process.argv[2];
let failed = 0;
const check = (ok, msg) => { if (!ok) failed++; console.log(`${ok ? "PASS" : "FAIL"} ${msg}`); };

function startServer(home, args, job) {
  const env = { ...process.env };
  delete env.PRIVATE_MEDIA_JOB;
  if (job) env.PRIVATE_MEDIA_JOB = job;
  const proc = spawn(PY, ["-u", "pixelator_server.py", "--no-browser", "--boxes-dir", home, ...args], { cwd: ROOT, env });
  let err = "";
  proc.stderr.on("data", (buf) => { err += buf; });
  return new Promise((resolve, reject) => {
    proc.stdout.on("data", (buf) => {
      const m = /(http:\/\/127\.0\.0\.1:\d+\/#t=[0-9a-f]+)/.exec(buf.toString());
      if (m) resolve({ proc, url: m[1] });
    });
    proc.on("exit", (code) => reject(new Error(`server exited (${code}): ${err}`)));
  });
}

async function main() {
  const work = fs.mkdtempSync(path.join(os.tmpdir(), "pix-resume-"));
  const home = path.join(work, "photo-boxes"), folder = path.join(work, "photos"), job = path.join(work, "Garden party");
  // Synthetic portraits: the real detector finds one face in each.
  const names = ["IMG_1.jpg", "IMG_2.jpg", "IMG_3.jpg"];
  for (const dir of [folder, path.join(job, "originals")]) {
    fs.mkdirSync(dir, { recursive: true });
    for (const n of names) execFileSync(PY, ["-c", "from make_fixtures import cartoon; import sys; cartoon().save(sys.argv[1], quality=92)",
      path.join(dir, n)], { cwd: path.join(ROOT, "tests") });
  }
  fs.mkdirSync(path.join(job, "covered"));
  const item = (id, n) => ({ id, kind: "photo", original: null, made_from: null, current: `originals/${n}`,
    covered: null, selected: true, status: "new", boxes: null });
  fs.writeFileSync(path.join(job, "job.json"), JSON.stringify({ format: "private-media-tools-job", version: 1,
    name: "Garden party", created: "2026-12-22T12:00:00Z", state: "ready", problems: [],
    items: names.map((n, i) => item(`id${i + 1}`, n)) }));
  const items = () => JSON.parse(fs.readFileSync(path.join(job, "job.json"), "utf8")).items;

  const browser = await chromium.launch();
  let server;
  // A new start of the program with a new browser window.
  const open = async (args, jobFolder) => {
    server?.proc.kill();
    server = await startServer(home, args, jobFolder);
    const page = await (await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2 })).newPage();
    page.on("pageerror", (e) => check(false, `page error: ${e.message}`));
    await page.goto(server.url);
    return page;
  };
  const ready = (page, pos) => page.waitForFunction((p) => document.getElementById("stage").dataset.state === "ready" &&
    document.getElementById("pos").textContent === p, pos, { timeout: 20000 });
  const drag = async (page, x0, y0, x1, y1) => {
    const r = await page.locator("#canvas").boundingBox();
    await page.mouse.move(r.x + x0 / 320 * r.width, r.y + y0 / 260 * r.height);
    await page.mouse.down();
    await page.mouse.move(r.x + x1 / 320 * r.width, r.y + y1 / 260 * r.height, { steps: 4 });
    await page.mouse.up();
  };
  const FACE = [160, 130, 160, 130];   // a click in the middle of the drawn face
  const cover = (page) => drag(page, ...FACE);
  const list = (page) => page.evaluate(() => boxes());
  const stored = (page) => page.waitForFunction(() => !S.pending.size);
  const shot = async (page, name) => { if (shots) await page.screenshot({ path: path.join(shots, name) }); };

  try {
    // 1. Folder: stop on photo 2 with a box that is drawn but not saved as a copy.
    let page = await open(["--pick", folder]);
    await page.waitForFunction(() => document.getElementById("boxesDir").textContent);
    check((await page.textContent("#boxesDir")).includes(home), "start screen names the folder of the boxes");
    await shot(page, "1-start.png");
    await page.click("#openBtn");
    await ready(page, "1 / 3");
    await cover(page);
    await page.keyboard.press("ArrowRight");
    await ready(page, "2 / 3");
    await cover(page);
    await drag(page, 10, 200, 60, 250);
    const before = await list(page);
    check(before.length === 2, "photo 2 has a clicked face and a drawn box");
    await stored(page);
    await page.context().close();

    page = await open(["--pick", folder]);
    await page.click("#openBtn");
    await ready(page, "2 / 3");
    check(JSON.stringify(await list(page)) === JSON.stringify(before), "after a restart photo 2 opens with the same boxes");
    check((await page.textContent("#resumed")).includes("photo 2 of 3") && await page.isVisible("#resumed"), "a note says where the work continues");
    check(await page.evaluate(() => S.found.get(current().id).length === 1 && openFaces().length === 0), "the covered face has no second outline");
    await shot(page, "2-continued.png");

    // 2. Cleared boxes stay cleared, and an unwritten change blocks nothing.
    await page.keyboard.press("Escape");
    await page.keyboard.press("ArrowRight");
    await ready(page, "3 / 3");
    check(!(await page.isVisible("#resumed")), "the note goes away on the next photo");
    await page.context().close();
    page = await open(["--pick", folder]);
    await page.click("#openBtn");
    await ready(page, "3 / 3");
    await page.keyboard.press("ArrowLeft");
    await ready(page, "2 / 3");
    check((await list(page)).length === 0, "cleared boxes stay cleared after a restart");

    // 3. The boxes cannot be stored: the user sees it, and closing the tab warns.
    await page.route("**/api/boxes*", (r) => r.fulfill({ status: 500, contentType: "application/json", body: '{"error":"disk full"}' }));
    await drag(page, 10, 200, 60, 250);
    await page.waitForSelector("#error", { state: "visible" });
    check((await page.textContent("#errorText")).includes("Could not save the boxes: disk full"), "a storage failure is visible");
    check(await page.evaluate(() => !window.dispatchEvent(new Event("beforeunload", { cancelable: true }))), "closing the tab then warns");
    await page.unroute("**/api/boxes*");
    await drag(page, 80, 200, 130, 250);
    await stored(page);
    await page.waitForSelector("#error", { state: "hidden" });
    check(await page.evaluate(() => window.dispatchEvent(new Event("beforeunload", { cancelable: true }))), "no warning when the boxes are stored");

    // A folder must work without storage: a photo without boxes does not block Right Arrow.
    await page.route("**/api/boxes*", (r) => r.fulfill({ status: 500, contentType: "application/json", body: '{"error":"disk full"}' }));
    await page.keyboard.press("Escape");
    await page.keyboard.press("ArrowRight");
    await ready(page, "3 / 3");
    check(await page.isVisible("#error"), "without storage the work continues and the message stays");
    // A click selects a box and does not make a saved copy out of date.
    await page.unroute("**/api/boxes*");
    await page.keyboard.press("Escape");
    await drag(page, 10, 10, 60, 60);
    await drag(page, 100, 10, 150, 60);
    await stored(page);
    await drag(page, 30, 30, 30, 30);
    check((await list(page))[1].x < 50 && await page.evaluate(() => S.pending.size === 1), "a click that changes the order of the boxes is a change");
    await stored(page);
    await drag(page, 30, 30, 30, 30);
    check(await page.evaluate(() => !S.pending.size), "a click on the current box changes nothing");
    // The copy of the last photo is saved, but its boxes are not.
    await page.route("**/api/save*", (r) => r.fulfill({ contentType: "application/json", body: '{"ok":true,"warning":"its boxes are not"}' }));
    await page.keyboard.press("ArrowRight");
    await page.waitForSelector("#done", { state: "visible" });
    check(await page.isVisible("#leftText") && (await page.textContent("#leftText")).includes("its boxes are not"), "the Done screen shows a storage problem");
    await page.context().close();

    // The saved boxes cannot be read: the folder opens with a message.
    const file = fs.readdirSync(home).find(name => name.endsWith(".json"));
    fs.renameSync(path.join(home, file), path.join(work, "kept.json"));
    fs.mkdirSync(path.join(home, file));
    page = await open(["--pick", folder]);
    await page.click("#openBtn");
    await page.waitForFunction(() => document.getElementById("stage").dataset.state === "ready");
    check(await page.isVisible("#error") && (await page.textContent("#errorText")).includes("could not be read"), "the folder opens if the boxes cannot be read");
    await page.context().close();

    // 4. Job: opens at once, saves to covered/, marks each photo.
    page = await open(["--pick", folder], job);
    await ready(page, "1 / 3");
    check(await page.textContent("#folder") === "Job: Garden party", "the job opens without a click");
    await cover(page);
    await shot(page, "3-job.png");
    await page.keyboard.press("ArrowRight");
    await ready(page, "2 / 3");
    let [one] = items();
    check(one.status === "covered" && one.covered === "covered/IMG_1.jpg" && one.boxes.length === 1 &&
      fs.existsSync(path.join(job, "covered/IMG_1.jpg")), "Right Arrow covers the item in the job");
    check((await list(page)).length === 0, "in a job no face is covered at the start");
    await page.keyboard.press("ArrowRight");
    await ready(page, "3 / 3");
    check(items()[1].status === "clear" && items()[1].boxes.length === 0, "a photo without boxes is marked clear");

    // 5. A photo whose copy failed must not become clear.
    await page.route("**/api/save*", (r) => r.fulfill({ status: 500, contentType: "application/json", body: '{"error":"not supported"}' }));
    await cover(page);
    await page.keyboard.press("ArrowRight");
    await page.waitForSelector("#error", { state: "visible" });
    await page.keyboard.press("Escape");
    await page.keyboard.press("ArrowRight");
    await page.waitForSelector("#done", { state: "visible" });
    check(items()[2].status === "new", "a photo whose copy failed stays unchecked in the job");
    check((await page.textContent("#leftText")).includes("IMG_3.jpg") && await page.isVisible("#leftText"), "the Done screen names it");
    check(await page.textContent("#outName") === "covered", "the button names the covered folder");
    await shot(page, "4-job-done.png");
    await page.unroute("**/api/save*");

    // 6. Changed boxes after a save make the item new again.
    for (const pos of ["3 / 3", "2 / 3", "1 / 3"]) { await page.keyboard.press("ArrowLeft"); await ready(page, pos); }
    await drag(page, 10, 200, 60, 250);
    await stored(page);
    check(items()[0].status === "new" && (await page.textContent("#warn")).includes("changed after the last save"), "changed boxes make the copy out of date");
    await page.context().close();
    page = await open(["--pick", folder], job);
    await ready(page, "1 / 3");
    check((await list(page)).length === 2, "the job continues at the changed photo with its boxes");
    check(JSON.stringify(fs.readdirSync(path.join(job, "originals")).sort()) === JSON.stringify(names), "nothing is added to originals");
    await page.context().close();

    // Final Check sends photo 1 back: its finds are outlines, and the boxes do not change.
    const data = JSON.parse(fs.readFileSync(path.join(job, "job.json"), "utf8"));
    data.items[0].boxes = [];
    data.items[0].check = { file: data.items[0].covered, stamp: "x", width: 320, height: 260, sent: true,
      faces: [{ box: [0.4, 0.35, 0.2, 0.3], covered: false }, { box: [0.02, 0.75, 0.1, 0.15], covered: false }] };
    fs.writeFileSync(path.join(job, "job.json"), JSON.stringify(data));
    page = await open(["--pick", folder], job);
    await ready(page, "1 / 3");
    check((await list(page)).length === 0 && await page.evaluate(() => openFaces().length) === 2,
      "a photo that was sent back has outlines for both finds, one for each face, and no box");
    await drag(page, 22, 214, 22, 214);
    check((await list(page)).length === 1, "a click covers a face that only Final Check found");
    await page.context().close();

    // 7. A job that cannot open says why.
    page = await open(["--pick", folder], path.join(work, "missing"));
    await page.waitForFunction(() => document.getElementById("startMsg").textContent);
    check((await page.textContent("#startMsg")).includes("The job could not be opened."), "a missing job shows a message");
  } catch (err) {
    check(false, `test aborted: ${err.stack || err}`);
  } finally {
    await browser.close();
    server?.proc.removeAllListeners("exit");
    server?.proc.kill();
    fs.rmSync(work, { recursive: true, force: true });
  }
  console.log(failed ? `\n${failed} failed` : "\nAll passed");
  process.exit(failed ? 1 : 0);
}

main().catch((err) => { console.error(err); process.exit(1); });
