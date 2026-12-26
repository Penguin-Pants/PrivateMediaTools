// Browser test: Frame Extractor opens a video of a job and saves frames in the job.
// Run: node tests/frames.e2e.cjs. Needs Node, Playwright with Chromium, FFmpeg and Python 3.10 or later (set PYTHON to choose one).
"use strict";
const fs = require("fs");
const os = require("os");
const path = require("path");
const assert = require("assert");
const { execFileSync, spawn } = require("child_process");
const { chromium } = require("playwright");

const SERVER = `
import json, sys, threading
from pathlib import Path
import jobs, launcher_server, tools
source, root, settings = sys.argv[1:]
files, problems = jobs.scan([source], root)
folder, job = jobs.create_job(root, "Garden & party", files, problems)
Path(settings).write_text(json.dumps({"jobs": root}))
srv = launcher_server.make_server(settings, None)
tools.open_page = lambda url: print(url, flush=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
tools.start("frames", job=folder, page=srv.launcher.address)
sys.stdin.read()
`;
const TAKEN = Date.parse("2024-05-06T05:08:09Z");

async function main() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "frames-e2e-"));
  const source = path.join(dir, "Import"), root = path.join(dir, "Jobs");
  fs.mkdirSync(source);
  const make = (name, ...codec) => execFileSync("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x192:r=10:d=2",
    "-metadata", "creation_time=2024-05-06T05:08:09Z", ...codec, path.join(source, name)]);
  make("a clip.mp4", "-c:v", "libvpx-vp9", "-deadline", "realtime");   // the test browser has no H.264
  make("b.mov", "-c:v", "libx264", "-pix_fmt", "yuv420p");
  const server = spawn(process.env.PYTHON || "python3", ["-c", SERVER, source, root, path.join(dir, "settings.json")],
    { cwd: path.resolve(__dirname, ".."), stdio: ["pipe", "pipe", "inherit"] });
  const url = await new Promise((resolve, reject) => {
    server.stdout.once("data", (data) => resolve(data.toString().trim()));
    server.once("exit", (code) => reject(new Error(`server stopped (${code})`)));
  });
  const job = path.join(root, "Garden & party");
  const items = () => JSON.parse(fs.readFileSync(path.join(job, "job.json"), "utf8")).items;
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    const problems = [];
    page.on("pageerror", (err) => problems.push(String(err)));
    page.on("console", (m) => { if (m.type() === "error" && !m.text().includes("favicon")) problems.push(m.text() + m.location().url); });
    page.on("request", (r) => { if (/^https?:/.test(r.url()) && new URL(r.url()).origin !== new URL(url).origin) problems.push(r.url()); });
    await page.goto(url);
    const movie = page.getByLabel("Video from the job Garden & party");
    await movie.selectOption({ label: "a clip.mp4" });
    await page.waitForFunction(() => __fe.loaded);
    if (!await page.locator('#format option[value="image/webp"]').isDisabled()) throw Error("WebP available in job");
    await page.getByRole("button", { name: "Extract frames" }).click();
    await page.getByText("Done. 2 frames ready").waitFor();
    // A changed selection during the save must not start a second save of the same frames.
    const save = page.getByRole("button", { name: "Save selected to job" });
    let release;
    const held = new Promise((resolve) => { release = resolve; });
    await page.route("**/api/frame?*", async (route) => { await held; await route.continue(); });
    await save.click();
    await page.getByText("Saving 1 / 2").waitFor();
    for (let i = 0; i < 2; i++) await page.locator("#grid input[type=checkbox]").first().click();
    assert(await save.isDisabled());
    release();
    await page.getByText("Saved 2 frames in the job.").waitFor();
    await page.unroute("**/api/frame?*");
    await page.getByRole("button", { name: "Save selected to job" }).click();
    await page.getByText("All selected frames are in the job.").waitFor();
    const [clip, , ...frames] = items();
    assert.deepEqual(frames.map((f) => [f.made_from, f.kind, f.status, f.current]), [
      [clip.id, "photo", "new", "edited/a clip_frame_1_0.00s.jpg"], [clip.id, "photo", "new", "edited/a clip_frame_2_1.00s.jpg"]]);
    // The file dates and the dates in the image are the capture date plus the time of the frame.
    assert.deepEqual(frames.map((f) => Math.round(fs.statSync(path.join(job, f.current)).mtimeMs)), [TAKEN, TAKEN + 1000]);
    assert(fs.readFileSync(path.join(job, frames[1].current)).includes("2024:05:06 05:08:10"));

    // The included decoder also works from the launcher.
    const before = await page.evaluate(() => __fe.url);
    await page.getByRole("button", { name: "Enable universal decoder" }).click();
    await page.getByText("Universal decoder ready.").waitFor();
    await page.waitForFunction((old) => __fe.url !== old && !__fe.video.error && __fe.video.videoWidth === 320, before, { timeout: 60000 });
    assert.deepEqual(problems, []);

    // A file that is not in the job cannot be saved there.
    await page.setInputFiles("#fileInput", path.join(source, "a clip.mp4"));
    await page.waitForFunction(() => __fe.loaded);
    assert.equal(await page.getByRole("button", { name: "Save selected to job" }).count(), 0);
    assert.deepEqual(fs.readdirSync(path.join(job, "originals")).sort(), ["a clip.mp4", "b.mov"]);

    server.removeAllListeners("exit");
    server.stdin.end();
    await new Promise((resolve) => server.once("exit", resolve));
    await movie.selectOption({ label: "b.mov" });
    await page.getByText("The launcher is closed.").waitFor();
    console.log("PASS frames of a job");
  } finally {
    await browser.close();
    server.kill();
    fs.rmSync(dir, { recursive: true, force: true, maxRetries: 5 });
  }
}

main().catch((err) => { console.error(err); process.exit(1); });
