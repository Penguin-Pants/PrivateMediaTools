// Browser test of the launcher page. Run: node tests/launcher.e2e.cjs [screenshot folder]
// Needs Node, Playwright with Chromium and Python 3.10 or later (set PYTHON to choose one).
// Dialogs cannot run headless, so the server gets fixed answers.
"use strict";
const fs = require("fs");
const os = require("os");
const path = require("path");
const assert = require("assert");
const { spawn } = require("child_process");
const { chromium } = require("playwright");

const SERVER = `
import json, sys, threading
import jobs, launcher_server, tools
answers = json.loads(sys.argv[1])
def start(tool, program, job=None, page=""):
    if tool == "video": raise jobs.JobError("Choose the program Local Video Pixelator.exe first.")
    report = tools.new_report(tool, job)
    if tool == "watermark":
        report.update(message="Batch Watermark stopped before its page opened. ValueError: <b>bad</b>", details="Traceback\\n  ValueError: <b>bad</b>")
        threading.Timer(1, report.update, [{"state": "stopped"}]).start()
    if tool == "photo": threading.Timer(1, report.update, [{"state": "open", "message": ""}]).start()
    with open(answers["started"], "a", newline="") as file: file.write(f"{tool} {job.name if job else '-'}\\n")
    return report
srv = launcher_server.make_server(answers["settings"], lambda kind: answers.get(kind, []), open_folder=lambda path: None, start=start)
print(f"http://127.0.0.1:{srv.server_address[1]}/#{srv.token}", flush=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
sys.stdin.read()
`;

async function main() {
  const shots = process.argv[2];
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "launcher-e2e-"));
  const source = path.join(dir, "Import");
  fs.mkdirSync(source);
  const jpeg = Buffer.concat([Buffer.from([0xff, 0xd8, 0xff, 0xe0]), Buffer.alloc(3e6, 1)]);
  for (const name of ["IMG_1.jpg", "IMG_2.jpg", "<img src=x onerror=alert(1)>.jpg"]) {
    if (process.platform !== "win32" || !name.includes("<")) fs.writeFileSync(path.join(source, name), jpeg);
  }
  fs.writeFileSync(path.join(source, "clip.mov"), Buffer.concat([Buffer.from("\0\0\0\x14ftypqt  "), Buffer.alloc(4e7, 2)]));
  fs.writeFileSync(path.join(source, "notes.txt"), "x");
  fs.writeFileSync(path.join(source, "edit.AAE"), "x");
  const answers = { settings: path.join(dir, "settings.json"), folder: [source], jobs: [path.join(dir, "Jobs")], started: path.join(dir, "started.txt") };
  const server = spawn(process.env.PYTHON || "python3", ["-c", SERVER, JSON.stringify(answers)],
    { cwd: path.resolve(__dirname, ".."), stdio: ["pipe", "pipe", "inherit"] });
  const url = await new Promise((resolve, reject) => {
    server.stdout.once("data", (data) => resolve(data.toString().trim()));
    server.once("exit", (code) => reject(new Error(`server stopped (${code})`)));
  });
  const browser = await chromium.launch();
  // The logo file is optional. The page then shows the name as text.
  const hasLogo = fs.existsSync(path.resolve(__dirname, "../../design/logo.svg"));
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 2, colorScheme: "light" });
    const problems = [];
    page.on("pageerror", (err) => problems.push(String(err)));
    page.on("console", (m) => { if (m.type() === "error" && !m.text().includes("409")
      && (hasLogo || !m.location().url.endsWith("/design/logo.svg"))) problems.push(m.text()); });
    page.on("dialog", (d) => { problems.push("dialog"); d.dismiss(); });
    page.on("request", (r) => { if (!r.url().startsWith(new URL(url).origin) && !r.url().startsWith("data:")) problems.push(r.url()); });
    const shot = (name) => shots && page.screenshot({ path: path.join(shots, name), fullPage: true });
    const button = (name) => page.getByRole("button", { name, exact: true });

    await page.goto(url);
    await page.getByText("No jobs yet.").waitFor();
    const look = await page.evaluate(async () => {
      await document.fonts.ready;
      const box = (document.querySelector(".brand img") || document.querySelector(".brand")).getBoundingClientRect();
      return { background: getComputedStyle(document.documentElement).backgroundColor, center: box.x + box.width / 2 - innerWidth / 2, top: box.y,
        fonts: [...document.fonts].filter((f) => f.status === "loaded").map((f) => f.family.replaceAll('"', "")) };
    });
    assert.equal(look.background, "rgb(21, 16, 25)", "dark also when the browser asks for light");
    assert(Math.abs(look.center) < 2 && look.top < 60, "logo at the top center");
    assert(look.fonts.includes("Inter") && look.fonts.includes("Rajdhani"), "local fonts");
    const tops = await page.evaluate(() => ["newTitle", "toolsTitle"].map((id) => document.getElementById(id).getBoundingClientRect().top));
    assert.equal(tops[0], tops[1], "the two columns start at the same height");
    await page.getByRole("heading", { level: 1, name: "Private Media Tools" }).waitFor();
    assert.equal(await page.locator(".brand img").count(), hasLogo ? 1 : 0);
    await button("Change folder").click();
    await page.getByText(answers.jobs[0]).waitFor();
    assert(await button("Create job").isDisabled(), "no files and no name");

    await button("Add folder").click();
    const photos = process.platform === "win32" ? 2 : 3;
    await page.getByText(`Ready to copy: ${photos} photos, 1 video`).waitFor();
    assert.equal(await page.evaluate(() => document.activeElement.id), "addFolder", "focus stays after a dialog");
    await page.getByText("2 files not in the job").click();
    await page.getByText("notes.txt: This file type is not supported.").waitFor();
    assert(await button("Create job").isDisabled(), "no name");
    await page.getByLabel("Job name").fill("bad/name");
    await page.keyboard.press("Enter");
    await page.getByRole("alert").getByText("Do not start or end").waitFor();
    assert.equal(await page.evaluate(() => document.activeElement.id), "name", "focus goes to the wrong field");
    await shot("name-error.png");
    await page.getByLabel("Job name").fill("Garden party");
    assert.equal(await page.getByRole("alert").count(), 0, "the error goes away during typing");
    await shot("new-job.png");
    await button("Create job").click();
    await page.getByText(`Garden party: ${photos + 1} files copied and checked. 2 unsupported files not copied.`).waitFor();
    await page.getByText(`0 of ${photos + 1} checked for faces`).waitFor();
    assert.equal(await page.getByRole("alert").isVisible(), false, "the old error is gone");
    assert.equal(await page.getByLabel("Job name").inputValue(), "");
    await button("Open folder of Garden party").click();
    assert.equal(fs.readdirSync(path.join(answers.jobs[0], "Garden party", "originals")).length, photos + 1);

    const files = page.getByLabel("Files for the tools");
    const chosen = () => files.evaluate((list) => list.selectedOptions[0].text);
    const noJob = "No job. I choose files in the tool.";
    assert.equal(await chosen(), noJob, "a new job is not chosen");
    await files.selectOption("Garden party");
    await button("Open Local Video Pixelator").click();
    await page.getByRole("alert").getByText("Choose the program").waitFor();
    // Show the rejected files, also if no other file is left.
    const jobPath = path.join(answers.jobs[0], "Garden party", "job.json"), jobText = fs.readFileSync(jobPath, "utf8");
    fs.writeFileSync(jobPath, jobText.replaceAll('"selected": true', '"selected": false'));
    await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
    await page.getByText(`${photos + 1} rejected`).waitFor();
    assert.equal(await files.inputValue(), "Garden party", "the choice stays while the page is open");
    assert(await page.getByRole("alert").getByText("Choose the program").isVisible(), "a refresh keeps the error");
    fs.writeFileSync(jobPath, jobText);
    await button("Open Frame Extractor").click();
    await page.getByText("Frame Extractor is starting with the job Garden party.").waitFor();
    await page.goto("about:blank");
    await page.goto(url);
    await page.getByText("Garden party", { exact: true }).waitFor();
    assert.equal(await chosen(), noJob, "the job of the last tool is not chosen");
    await button("Open BGremover").click();
    await page.getByText("BGremover is starting. The first").waitFor();
    await files.selectOption("Garden party");
    assert.equal(fs.readFileSync(answers.started, "utf8"), "frames Garden party\nbackground -\n", "the tool gets the chosen job");
    assert.equal(await page.getByRole("alert").isVisible(), false);
    await shot("jobs-and-tools.png");

    // A tool that stops shows its error next to its button. The page finds this without a click.
    const row = (name) => page.locator("#tools > li", { has: page.getByRole("heading", { name, exact: true }) });
    await button("Open Bulk Speed Pixelator").click();
    await row("Bulk Speed Pixelator").getByText("Bulk Speed Pixelator is starting").waitFor();
    await button("Open Batch Watermark").click();
    await row("Batch Watermark").getByText("Error: Batch Watermark stopped before its page opened. ValueError: <b>bad</b>").waitFor();
    await row("Bulk Speed Pixelator").getByText("is starting").waitFor({ state: "hidden" });
    await page.getByText("Show the full error").click();
    assert.equal(await page.locator("#tools pre").innerText(), "Traceback\n  ValueError: <b>bad</b>");
    await page.waitForTimeout(1500);
    assert(await page.locator("#tools pre").isVisible(), "the open error stays open");
    await shot("tool-error.png");
    for (const width of [320, 768, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `no sideways scroll at ${width}`);
      await shot(`width-${width}.png`);
    }

    server.removeAllListeners("exit");
    server.stdin.end();
    await page.getByRole("alert").getByText("The launcher is closed").waitFor({ timeout: 15000 });
    assert.deepEqual(problems.filter((p) => !p.includes("ERR_CONNECTION_REFUSED")), []);
    console.log("PASS launcher page");
  } finally {
    await browser.close();
    server.kill();
    fs.rmSync(dir, { recursive: true, force: true, maxRetries: 5 });
  }
}

main().catch((err) => { console.error(err); process.exit(1); });
