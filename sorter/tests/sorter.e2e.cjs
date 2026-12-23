// Browser test of the page. Run: node tests/sorter.e2e.cjs [screenshot folder]
// Needs Node, Playwright with Chromium, FFmpeg and Python with requirements.txt (set PYTHON to choose one).
"use strict";
const assert = require("assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawn, execFileSync } = require("child_process");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const PYTHON = process.env.PYTHON || "python3";

async function main() {
  const shots = process.argv[2];
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sorter-e2e-"));
  const [source, job] = JSON.parse(execFileSync(PYTHON, [path.join(__dirname, "fixtures.py"), dir], { encoding: "utf8" }));
  const items = () => Object.fromEntries(JSON.parse(fs.readFileSync(path.join(job, "job.json"), "utf8")).items
    .map((i) => [path.basename(i.current), i.sorted ? (i.selected ? "keep" : "reject") : "open"]));
  const browser = await chromium.launch();
  let server, url;
  const open = async (jobFolder) => {
    server?.kill();
    const env = { ...process.env };
    delete env.PRIVATE_MEDIA_JOB;
    if (jobFolder) env.PRIVATE_MEDIA_JOB = jobFolder;
    server = spawn(PYTHON, ["-u", "sorter_server.py", "--no-browser", "--pick", source, "--choices-dir", path.join(dir, "store")],
      { cwd: ROOT, env, stdio: ["ignore", "pipe", "inherit"] });
    url = await new Promise((resolve, reject) => {
      let text = "";   // the line can arrive in more than one part
      server.stdout.on("data", (data) => { text += data; const line = /(http:\S+)\s/.exec(text); if (line) resolve(line[1]); });
      server.on("exit", (code) => reject(new Error(`server stopped: ${code}`)));
    });
    const page = await (await browser.newContext({ viewport: { width: 1280, height: 860 }, deviceScaleFactor: 2 })).newPage();
    page.setDefaultTimeout(8000);
    page.on("pageerror", (err) => { console.error(err); process.exitCode = 1; });
    page.on("console", (m) => { if (m.type() === "error") console.log("console:", m.text()); });
    await page.goto(url);
    return page;
  };
  const at = (page, name) => page.waitForFunction((n) => document.getElementById("name").textContent === n, name);
  const saved = async (wanted) => {
    for (let i = 0; i < 100; i++) {
      if (Object.entries(wanted).every(([k, v]) => items()[k] === v)) return;
      await new Promise((r) => setTimeout(r, 50));
    }
    assert.fail(`job.json: ${JSON.stringify(items())}, wanted ${JSON.stringify(wanted)}`);
  };
  const shot = (page, name) => shots && page.screenshot({ path: path.join(shots, name) });

  try {
    // ---------- A job ----------
    let page = await open(job);
    await at(page, "IMG_2.jpg");
    await page.getByText("Similar photos: 1 of 3, sharpest").waitFor();
    await page.waitForFunction(() => document.querySelector("#stage > img")?.naturalWidth === 1600);
    await page.getByText("0 kept · 0 rejected · 7 not decided", { exact: true }).waitFor();
    await shot(page, "1-burst.png");

    // The zoom stays on the same detail in a burst.
    await page.mouse.click(400, 300);
    const zoom = () => page.locator("#stage > img").evaluate((img) => [img.width, img.style.transform]);
    const before = await zoom();
    assert.equal(before[0], 800, "one picture pixel is one screen pixel");
    await page.keyboard.press("ArrowRight");
    await at(page, "IMG_3.jpg");
    await page.waitForFunction(() => document.querySelector("#stage > img")?.naturalWidth);
    assert.deepEqual(await zoom(), before);
    await page.keyboard.press("Space");
    await page.keyboard.press("ArrowLeft");

    // One key keeps this photo and rejects the others of the burst. One undo takes it all back.
    await page.keyboard.press("o");
    await at(page, "IMG_4.jpg");
    await saved({ "IMG_1.jpg": "reject", "IMG_2.jpg": "keep", "IMG_3.jpg": "reject" });
    await page.keyboard.press("Control+z");
    await at(page, "IMG_2.jpg");
    await saved({ "IMG_1.jpg": "open", "IMG_2.jpg": "open", "IMG_3.jpg": "open" });

    await page.keyboard.press("k");
    await at(page, "IMG_3.jpg");
    await page.keyboard.press("x");
    await at(page, "IMG_1.jpg");
    // A click must not leave the focus on Reject, or Space would reject the next file.
    await page.getByRole("button", { name: "Reject X" }).click();
    await at(page, "IMG_4.jpg");
    await page.keyboard.press("Space");
    assert.ok(await page.locator("#stage.zoomed").count());
    await page.keyboard.press("k");
    await at(page, "IMG_5.HEIC");
    await page.waitForFunction(() => document.querySelector("#stage > img")?.naturalWidth === 1600);
    await saved({ "IMG_2.jpg": "keep", "IMG_3.jpg": "reject", "IMG_1.jpg": "reject", "IMG_4.jpg": "keep", "IMG_5.HEIC": "open" });
    await page.keyboard.press("k");
    await at(page, "clip.mov");
    await page.waitForFunction(() => document.querySelector("#stage > video")?.currentTime > 0);
    await shot(page, "2-video.png");
    await page.keyboard.press("Space");
    assert.ok(await page.locator("#stage > video").evaluate((v) => v.paused));

    // ---------- Continue later ----------
    page = await open(job);
    await at(page, "clip.mov");
    await page.keyboard.press("k");
    await at(page, "IMG_6.jpg");
    await page.getByText("The photo could not be read.").waitFor();
    await page.keyboard.press("x");
    await page.getByRole("heading", { name: "Done" }).waitFor();
    await page.getByText("4 kept · 3 rejected", { exact: true }).waitFor();
    await saved({ "clip.mov": "keep", "IMG_6.jpg": "reject" });
    assert.ok(await page.getByRole("button", { name: "Copy kept files" }).isHidden());
    await shot(page, "3-done.png");
    await page.getByRole("button", { name: "Look at rejected files" }).click();
    await at(page, "IMG_3.jpg");
    await page.keyboard.press("k");
    await at(page, "IMG_1.jpg");
    await saved({ "IMG_3.jpg": "keep" });

    // A choice that cannot be saved is shown and taken back.
    fs.renameSync(path.join(job, "job.json"), path.join(job, "away.json"));
    await page.keyboard.press("k");
    await page.getByText("The choice was not saved. The job file could not be read.").waitFor();
    await at(page, "IMG_1.jpg");
    assert.equal(await page.locator("#choice").textContent(), "Reject");
    // The same for a choice and its undo that both fail: the page shows the saved choice.
    await page.evaluate(() => { decide("keep"); undo(); return S.queue; });
    assert.equal(await page.locator("#choice").textContent(), "Reject");
    fs.renameSync(path.join(job, "away.json"), path.join(job, "job.json"));

    // ---------- A folder without a job ----------
    page = await open();
    // The start screen also tells the server that the page is open. If not, the tool stops after 5 minutes.
    const waiting = await page.context().newPage();
    await waiting.clock.install();
    await waiting.goto(url);
    const ping = waiting.waitForResponse(/\/api\/ping$/);
    await waiting.clock.runFor(21000);
    assert.equal((await ping).status(), 200);
    await waiting.close();
    await page.getByRole("button", { name: "Open folder" }).click();
    await at(page, "IMG_2.jpg");
    // Two status requests at the same time must not add the same files again.
    const twice = await page.evaluate(async () => {
      S.files = []; S.groups = 0; S.index = -1; $("strip").replaceChildren();
      await Promise.all([poll(), poll()]);
      show(0);
      return [S.files.length, S.groups, document.querySelectorAll(".tile").length];
    });
    assert.deepEqual(twice, [7, 5, 7]);
    await page.keyboard.press("o");
    await at(page, "IMG_4.jpg");
    await page.getByRole("button", { name: "Stop and see the result" }).click();
    await page.getByRole("heading", { name: "Not finished yet" }).waitFor();
    await page.getByRole("button", { name: "Copy kept files" }).click();
    await page.getByText("Done: 1 file copied and checked.").waitFor();
    assert.deepEqual(fs.readdirSync(path.join(source, "kept")), ["IMG_2.jpg"]);
    await shot(page, "4-folder.png");
    await page.getByRole("button", { name: "Go to the files that are not decided" }).click();
    await at(page, "IMG_4.jpg");
    console.log("PASS");
  } finally {
    server?.removeAllListeners("exit");
    server?.kill();
    await browser.close();
    fs.rmSync(dir, { recursive: true, force: true, maxRetries: 5 });
  }
}

main().catch((err) => { console.error(err); process.exit(1); });
