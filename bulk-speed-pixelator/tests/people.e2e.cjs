// End-to-end test: people to cover in a job. No face is covered until the user covers it.
// Run: node tests/people.e2e.cjs [screenshot folder]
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

function startServer(home, job) {
  const env = { ...process.env, PRIVATE_MEDIA_JOB: job };
  const proc = spawn(PY, ["-u", "pixelator_server.py", "--no-browser", "--pick", job, "--boxes-dir", home], { cwd: ROOT, env });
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
  const work = fs.mkdtempSync(path.join(os.tmpdir(), "pix-people-"));
  const job = path.join(work, "Garden party");
  fs.mkdirSync(path.join(job, "originals"), { recursive: true });
  fs.mkdirSync(path.join(job, "covered"));
  const names = ["IMG_1.jpg", "IMG_2.jpg", "IMG_3.jpg", "IMG_4.jpg"];
  for (const n of names) execFileSync(PY, ["-c", "from make_fixtures import cartoon; import sys; cartoon().resize((640, 520)).save(sys.argv[1], quality=95)",
    path.join(job, "originals", n)], { cwd: path.join(ROOT, "tests") });
  // Photo 4 has the same face twice, side by side. The copy must cover only the one that the user covers.
  execFileSync(PY, ["-c", "from make_fixtures import cartoon; from PIL import Image; import sys; im = Image.new('RGB', (1400, 520), (120, 130, 140)); " +
    "im.paste(cartoon().resize((640, 520)), (20, 0)); im.paste(cartoon().resize((640, 520)), (740, 0)); im.save(sys.argv[1], quality=95)",
    path.join(job, "originals", "IMG_4.jpg")], { cwd: path.join(ROOT, "tests") });
  const item = (id, n) => ({ id, kind: "photo", original: null, made_from: null, current: `originals/${n}`,
    covered: null, selected: true, status: "new", boxes: null });
  fs.writeFileSync(path.join(job, "job.json"), JSON.stringify({ format: "private-media-tools-job", version: 1,
    name: "Garden party", created: "2026-12-22T12:00:00Z", state: "ready", problems: [],
    items: names.map((n, i) => item(`id${i + 1}`, n)) }));
  const items = () => JSON.parse(fs.readFileSync(path.join(job, "job.json"), "utf8")).items;
  const peopleFile = path.join(job, "people.json");

  const browser = await chromium.launch();
  const server = await startServer(path.join(work, "app-data"), job);
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2 })).newPage();
  page.on("pageerror", (e) => check(false, `page error: ${e.message}`));
  const ready = (pos) => page.waitForFunction((p) => document.getElementById("stage").dataset.state === "ready" &&
    document.getElementById("pos").textContent === p, pos, { timeout: 30000 });
  const stored = () => page.waitForFunction(() => !S.pending.size);
  const shot = async (name) => { if (shots) await page.screenshot({ path: path.join(shots, name) }); };
  // Point at the middle of the first outlined face, from left to right, or of the first box.
  const point = async (covered) => {
    const where = await page.evaluate((covered) => {
      const b = covered ? boxes()[0] : openFaces().sort((p, q) => p.x - q.x)[0], r = canvas.getBoundingClientRect();
      return { x: r.x + (b.x + b.w / 2) * scale, y: r.y + (b.y + b.h / 2) * scale };
    }, covered);
    await page.mouse.move(where.x, where.y);
  };
  const count = () => page.evaluate(() => [boxes().length, openFaces().length].join());
  const idle = () => page.waitForFunction(() => !S.marking);
  const people = () => page.evaluate(() => S.people);
  const suggested = () => page.waitForFunction(() => openFaces().length && openFaces().every((f) => S.match.has(f)), null, { timeout: 30000 });

  try {
    await page.goto(server.url);
    await ready("1 / 4");
    check(!(await page.isVisible("#people")), "nobody is marked at the start");
    check(await count() === "0,1", "photo 1: the face is outlined and not covered");

    // 1. K covers the face and remembers the person.
    await point(false);
    await page.keyboard.press("k");
    await page.waitForFunction(() => S.people.length === 1);
    await idle();
    check((await people())[0].examples === 1 && await count() === "1,0", "K covers the face and marks Person 1 with one example");
    check(await page.isVisible("#people") && (await page.textContent("#peopleList")).includes("Person 1"), "the strip names Person 1");
    check((await page.textContent("#peopleWhere")).includes("deleted with the job"), "the strip says where the face data is");
    await stored();
    check(items()[0].boxes.length === 1, "the job saves the box of photo 1");
    const data = JSON.parse(fs.readFileSync(peopleFile, "utf8"));
    check(data.people.length === 1 && data.people[0].examples[0].length === 128, "the vector is in the job folder");
    check(!fs.readFileSync(path.join(job, "job.json"), "utf8").includes("examples"), "job.json holds no face data");
    await shot("1-marked.png");

    // 2. K again over the covered face keeps the box and makes no second person.
    await point(true);
    await page.keyboard.press("k");
    await page.waitForFunction(() => document.getElementById("hint").textContent.includes("no new person"));
    check((await people()).length === 1 && await count() === "1,0", "K over the same face again changes nothing");

    // 3. The same face in the next photo gets a label. It is not covered until the user covers it.
    await page.keyboard.press("ArrowRight");
    await ready("2 / 4");
    await suggested();
    check(await count() === "0,1", "photo 2: the suggested face is not covered");
    await shot("2-suggestion.png");
    await point(false);
    await page.keyboard.press("k");
    check(await count() === "1,0" && (await people())[0].examples === 1, "K over a suggestion covers the face and adds no example");
    await stored();
    check(items()[1].boxes.length === 1, "the job saves the box of photo 2");

    // 4. A number key covers a face as that person and adds an example.
    await page.keyboard.press("ArrowRight");
    await ready("3 / 4");
    await suggested();
    await point(false);
    await page.keyboard.press("1");
    await page.waitForFunction(() => S.people[0].examples === 2);
    await idle();
    check(await count() === "1,0", "key 1 covers the face as Person 1 and adds an example");
    await page.keyboard.press("2");
    check(await page.evaluate(() => S.people.length) === 1, "a number without a person does nothing");

    // 5. Two faces: cover the right one only, with a click. A click stores no face data.
    await page.keyboard.press("ArrowRight");
    await ready("4 / 4");
    await suggested();
    check(await count() === "0,2", "photo 4: both faces are outlined with a label and none is covered");
    await page.mouse.click(...await page.evaluate(() => { const f = openFaces().sort((p, q) => q.x - p.x)[0], r = canvas.getBoundingClientRect();
      return [r.x + (f.x + f.w / 2) * scale, r.y + (f.y + f.h / 2) * scale]; }));
    check(await count() === "1,1" && await page.evaluate(() => boxes()[0].x > S.bitmap.width / 2), "a click covers the right face only");
    check((await people())[0].examples === 2, "a click adds no face data");
    await shot("3-two-faces.png");
    await page.mouse.click(...await page.evaluate(() => { const b = boxes()[0], r = canvas.getBoundingClientRect();
      return [r.x + (b.x + b.w / 2) * scale, r.y + (b.y + b.h / 2) * scale]; }), { button: "right" });
    check(await count() === "0,2", "a right-click uncovers the face");
    await page.keyboard.press("k");
    check(await count() === "1,1" && await page.evaluate(() => boxes()[0].x > S.bitmap.width / 2), "K covers it again without a mouse move");

    // 6. Remove the face data. The job folder keeps no vectors.
    await page.click("#peopleDelete");
    check((await page.textContent("#peopleDelete")).includes("again"), "the first click only asks");
    check(fs.existsSync(peopleFile), "nothing is deleted by one click");
    await page.click("#peopleDelete");
    await page.waitForFunction(() => S.people.length === 0);
    check(!fs.existsSync(peopleFile), "the second click deletes people.json");
    check(!(await page.isVisible("#people")), "the strip is gone");
    check(await count() === "1,1" && await page.evaluate(() => !openFaces().some((f) => S.match.has(f))), "the box stays and no suggestion is left");

    // 7. Save the copy.
    await page.keyboard.press("ArrowRight");
    await page.waitForSelector("#done", { state: "visible" });
    const copy = path.join(job, "covered", "IMG_4.jpg"), original = path.join(job, "originals", "IMG_4.jpg");
    check(fs.existsSync(copy), "photo 4 has a covered copy");
    const diff = JSON.parse(execFileSync(PY, ["-c", "import sys, json, numpy; from PIL import Image; a = numpy.asarray(Image.open(sys.argv[1]).convert('L'), float); b = numpy.asarray(Image.open(sys.argv[2]).convert('L'), float); " +
      "d = abs(a - b); print(json.dumps([d[:, :700].mean(), d[:, 700:].mean()]))", copy, original]).toString());
    check(diff[0] < 0.01, "the face that is not covered is exactly as in the original");
    check(diff[1] > 3, "the covered face is a mosaic");
    check(!fs.existsSync(peopleFile) && !fs.readdirSync(job).some((f) => f.includes("people")), "the job folder holds no face data now");
    await shot("3-deleted.png");
  } finally {
    await browser.close();
    server.proc.kill();
  }
  console.log(failed ? `${failed} FAILED` : "all passed");
  process.exit(failed ? 1 : 0);
}

main().catch((err) => { console.error(err); process.exit(1); });
