// End-to-end test of the page with a synthetic job.
// Run: node tests/check.e2e.cjs [screenshot folder]
// It needs Node.js, Playwright with Chromium and the Python packages (.venv/bin/python or PYTHON).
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

function startServer(folder) {
  const proc = spawn(PY, ["-u", "final_check_server.py", "--no-browser", "--folder", folder], { cwd: ROOT });
  let err = "";
  proc.stderr.on("data", (buf) => { err += buf; });
  return new Promise((resolve, reject) => {
    proc.stdout.on("data", (buf) => {
      const m = /(http:\/\/127\.0\.0\.1:\d+\/#\S+)/.exec(buf.toString());
      if (m) resolve({ proc, url: m[1] });
    });
    proc.on("exit", (code) => reject(new Error(`server exited (${code}): ${err}`)));
  });
}

async function main() {
  const work = fs.mkdtempSync(path.join(os.tmpdir(), "final-check-")), job = path.join(work, "Garden party");
  execFileSync(PY, ["tests/make_fixtures.py", job], { cwd: ROOT });
  const saved = (id) => JSON.parse(fs.readFileSync(path.join(job, "job.json"), "utf8")).items.find((i) => i.id === id);
  const { proc, url } = await startServer(job);
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: shots ? 2 : 1 });
    const problems = [], outside = [];
    page.on("pageerror", (e) => problems.push(e.message));
    page.on("console", (m) => { if (m.type() === "error") problems.push(m.text()); });
    page.on("request", (r) => { if (!r.url().startsWith("http://127.0.0.1:")) outside.push(r.url()); });
    const shot = (name) => shots && page.screenshot({ path: path.join(shots, name) });
    const file = (name) => page.locator("#files button", { hasText: name });
    const shown = () => page.waitForFunction(() => { const p = document.getElementById("picture"); return p.complete && p.naturalWidth > 0; });

    await page.goto(url);
    await file("IMG_1.jpg").getByText("1 visible face").waitFor({ timeout: 30000 });
    await file("IMG_1.jpg").click();
    await shown();
    check(await page.locator("#name").textContent() === "IMG_1.jpg", "the first checked photo is open");
    check(await page.locator(".box:not(.covered)").count() === 1, "the photo shows one box");
    const place = await page.evaluate(() => {
      const b = document.querySelector(".box").getBoundingClientRect(), p = document.getElementById("picture").getBoundingClientRect();
      return { x: (b.x + b.width / 2 - p.x) / p.width, y: (b.y + b.height / 2 - p.y) / p.height };
    });
    check(Math.abs(place.x - 0.68) < 0.03 && Math.abs(place.y - 0.44) < 0.04, `the box is on the face (${JSON.stringify(place)})`);
    check(await page.locator("#visible .finds img").evaluate((i) => i.decode().then(() => i.naturalWidth > 100)), "the find has a picture");
    await file("IMG_4.mov").getByText("1 visible face").waitFor({ timeout: 60000 });
    await shot("1-visible-face.png");

    await page.keyboard.press("f");
    await page.waitForFunction(() => document.getElementById("picture").naturalWidth === 1600 && document.getElementById("stage").classList.contains("full"));
    check(await page.locator("#picture").evaluate((p) => p.clientWidth) === 1600, "full size shows each pixel");
    await page.keyboard.press("f");

    await file("IMG_3.jpg").click();
    check(await page.locator("#approve").isHidden() && await page.locator("#back").isHidden(), "a file without covered faces has no decision");
    await file("IMG_5.jpg").click();
    check((await page.locator("#message").textContent()).includes("could not be read"), "a damaged file shows an error");

    await file("IMG_2.png").click();
    await page.locator("#message", { hasText: "This is not proof" }).waitFor();
    check(!(await page.locator("#message").getAttribute("class")).includes("success"), "a clean result does not look like a proof");
    await shown();
    await shot("2-no-visible-face.png");
    await page.keyboard.press("a");
    await file("IMG_2.png").getByText("Approved").waitFor();
    check(saved("two").status === "approved", "A approves the file");
    await page.waitForFunction(() => document.getElementById("name").textContent === "IMG_4.mov");
    check(true, "the next open file shows");
    await shown();
    check(await page.locator(".box").count() === 1, "the video shows the picture with the face");
    await shot("3-video.png");

    await page.locator("#seek").fill("0.4");
    await page.waitForFunction(() => document.querySelectorAll(".box").length === 0);
    check(await page.locator("#clock").textContent() === "0:00.4", "the slider moves to another picture");
    await page.locator("#visible .finds button").click();
    await page.locator(".box").waitFor();

    await page.locator("#play").click();
    // This Chromium has no H.264 decoder on some systems. The page must then keep its slider.
    await page.waitForFunction(() => !document.getElementById("error").hidden || document.getElementById("player").readyState > 1);
    const plays = await page.locator("#error").isHidden();
    check(plays || (await page.locator("#picture").isVisible()), plays ? "the video plays" : "without a decoder the pictures stay");
    if (plays) await page.locator("#play").click();

    await page.keyboard.press("s");
    await file("IMG_4.mov").getByText("Sent back").waitFor();
    check(saved("four").status === "new" && saved("four").check.faces.length === 1, "S sends the video back with its times");
    await page.keyboard.press("u");
    await file("IMG_4.mov").getByText("1 visible face").waitFor();
    check(saved("four").status === "covered", "U takes the decision back");

    await file("IMG_1.jpg").click();
    await page.getByLabel("Not a face").check();
    await page.waitForTimeout(1500);
    check(await page.getByLabel("Not a face").isChecked(), "a mark stays while the page updates");
    await page.locator("#back").click();
    await file("IMG_1.jpg").getByText("Sent back").waitFor();
    check(!saved("one").check.faces.some((f) => !f.covered), "a find that is not a face is not sent");
    await page.locator("#undo").click();
    await file("IMG_1.jpg").getByText("1 visible face").waitFor();
    await page.locator("#back").click();
    await file("IMG_1.jpg").getByText("Sent back").waitFor();
    check(saved("one").boxes.length === 1 && saved("one").check.faces.some((f) => !f.covered), "a visible face is sent, and no box is added");
    await file("IMG_1.jpg").click();
    await shown();
    await shot("4-sent-back.png");

    for (const width of [1440, 1000, 390]) {
      await page.setViewportSize({ width, height: 900 });
      check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `no sideways scroll at ${width} px`);
    }
    // A broken picture is a 404, which Chromium reports as an error.
    check(!problems.filter((p) => !/404/.test(p)).length, `no page errors ${problems.join(" | ")}`);
    check(!outside.length, "no request leaves the computer");
  } finally {
    await browser.close();
    proc.removeAllListeners("exit");
    proc.kill();
    fs.rmSync(work, { recursive: true, force: true, maxRetries: 5 });
  }
  if (failed) process.exitCode = 1;
}

main().catch((err) => { console.error(err); process.exitCode = 1; });
