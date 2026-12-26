// Checks that both parts of BGremover work with no network access.
//
// By default this uses a stub model, so it needs no download. Set
// BGREMOVER_REAL_MODEL=1 to use the model that "npm run setup" installed.
// Playwright must be on NODE_PATH.

import assert from "node:assert/strict";
import { execFile, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { access, copyFile, cp, mkdir, mkdtemp, readdir, readFile, rm, stat, symlink, utimes, writeFile } from "node:fs/promises";
import http from "node:http";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { promisify } from "node:util";
import { crc32, deflateSync } from "node:zlib";
import sharp from "sharp";
import { copyMetadata } from "../lib/metadata.mjs";
import { MODEL_ID } from "../lib/model.mjs";
import { dropHiddenColors } from "../lib/pixels.mjs";
import { applyMask } from "../lib/repair.mjs";
import { installFile, modelIsInstalled, packagesAreInstalled } from "../scripts/setup.mjs";

const { chromium } = createRequire(import.meta.url)("playwright");
const run = promisify(execFile);
const rootDir = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const realModel = process.env.BGREMOVER_REAL_MODEL === "1";
const PORT = 18751;

let tmp;
let app;
let photo;
let blocker;

before(async () => {
  tmp = await mkdtemp(path.join(os.tmpdir(), "bgremover-"));
  app = path.join(tmp, "app");
  for (const dir of ["bin", "lib", "scripts", "web", ...(realModel ? ["models"] : [])]) {
    await cp(path.join(rootDir, dir), path.join(app, dir), { recursive: true });
  }
  await symlink(path.join(rootDir, "node_modules"), path.join(app, "node_modules"), "junction");

  // A white disc on black.
  photo = path.join(tmp, "disc.png");
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="240"><rect width="320" height="240"/><circle cx="160" cy="120" r="70" fill="#fff"/></svg>';
  await sharp(Buffer.from(svg)).png().toFile(photo);

  // Stops the CLI and the local server if they open an outgoing connection.
  blocker = path.join(tmp, "no-network.mjs");
  await writeFile(
    blocker,
    `import dns from "node:dns"; import net from "node:net";
const block = () => { console.error("NETWORK USED"); process.exit(99); };
const { lookup } = dns;
globalThis.fetch = block; dns.lookup = (host, ...rest) => (host === "localhost" ? lookup(host, ...rest) : block()); net.Socket.prototype.connect = block;`,
  );
});

after(() => rm(tmp, { recursive: true, force: true }));

const runCli = (...args) => run(process.execPath, ["--import", pathToFileURL(blocker).href, path.join(app, "bin", "bgremover.mjs"), ...args]);

async function installModel() {
  if (realModel) return;
  const modelDir = path.join(app, "models", MODEL_ID);
  await mkdir(path.join(modelDir, "onnx"), { recursive: true });
  await writeFile(path.join(modelDir, "config.json"), '{"model_type":"swin","transformers.js_config":{"dtype":"fp32"}}');
  await writeFile(
    path.join(modelDir, "preprocessor_config.json"),
    JSON.stringify({
      do_normalize: true, do_rescale: true, do_resize: true,
      feature_extractor_type: "ViTFeatureExtractor", image_processor_type: "ViTFeatureExtractor",
      image_mean: [0.485, 0.456, 0.406], image_std: [0.229, 0.224, 0.225],
      resample: 2, rescale_factor: 1 / 255, size: { height: 256, width: 256 },
    }),
  );
  await copyFile(path.join(rootDir, "tests", "stub-model.onnx"), path.join(modelDir, "onnx", "model.onnx"));
}

async function assertCutout(png) {
  const { data, info } = await sharp(png).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  assert.deepEqual([info.width, info.height], [320, 240]);
  const alphaAt = (x, y) => data[(y * info.width + x) * 4 + 3];
  assert.ok(alphaAt(160, 120) > 200, `disc must stay, alpha is ${alphaAt(160, 120)}`);
  assert.ok(alphaAt(5, 5) < 50, `background must go, alpha is ${alphaAt(5, 5)}`);
}

// The background of this photo has a color. Transparent pixels must not keep it.
async function colorPhoto(name) {
  const file = path.join(tmp, name);
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="240"><rect width="320" height="240" fill="#4a3060"/><circle cx="160" cy="120" r="70" fill="#fff"/></svg>';
  await sharp(Buffer.from(svg)).png().toFile(file);
  return file;
}

async function assertNoHiddenBackground(png) {
  const { data, info } = await sharp(png).raw().toBuffer({ resolveWithObject: true });
  assert.equal(info.channels, 4);
  let transparent = 0;
  for (let i = 0; i < data.length; i += 4) {
    if (data[i + 3] !== 0) continue;
    transparent++;
    if (data[i] || data[i + 1] || data[i + 2]) assert.fail(`pixel ${i / 4} is transparent but has the color ${data.subarray(i, i + 3).join()}`);
  }
  assert.ok(transparent > 1000, `the cutout has ${transparent} transparent pixels`);
}

test("setup keeps only files that match their SHA-256", async () => {
  const body = Buffer.from("model bytes");
  const good = createHash("sha256").update(body).digest("hex");
  let requests = 0;
  const server = http.createServer((req, res) => {
    requests++;
    res.writeHead(req.url === "/missing" ? 404 : 200).end(body);
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    const dest = path.join(tmp, "setup", "model.onnx");
    await assert.rejects(installFile(`${base}/bad`, dest, "0".repeat(64)), /integrity check failed/);
    await assert.rejects(access(dest));
    await assert.rejects(access(`${dest}.part`));
    await assert.rejects(installFile(`${base}/missing`, dest, good), /HTTP 404/);

    assert.equal(await installFile(`${base}/good`, dest, good), true);
    assert.deepEqual(await readFile(dest), body);
    const before = requests;
    assert.equal(await installFile(`${base}/good`, dest, good), false);
    assert.equal(requests, before, "a correct file must not be downloaded again");

    await writeFile(dest, "damaged");
    assert.equal(await installFile(`${base}/good`, dest, good), true);
  } finally {
    server.close();
  }
});

test("the start finds an interrupted or old installation", async () => {
  assert.equal(await packagesAreInstalled(rootDir), true, "the real installation of npm ci");
  const folder = path.join(tmp, "packages");
  const save = (file, packages) => writeFile(path.join(folder, file), JSON.stringify({ packages }));
  await mkdir(path.join(folder, "node_modules"), { recursive: true });
  const a = { version: "1.0.0" };
  await save("package-lock.json", { "": { name: "x" }, "node_modules/a": a, "node_modules/mac": { version: "1.0.0", optional: true } });
  assert.equal(await packagesAreInstalled(folder), false, "npm did not finish");
  const installed = "node_modules/.package-lock.json";
  await save(installed, { "node_modules/a": a });
  assert.equal(await packagesAreInstalled(folder), true);
  await save(installed, { "node_modules/a": { version: "0.9.0" } });
  assert.equal(await packagesAreInstalled(folder), false, "old version");
  await save(installed, {});
  assert.equal(await packagesAreInstalled(folder), false, "missing package");
  assert.equal(await modelIsInstalled(folder), false);
  if (realModel) assert.equal(await modelIsInstalled(), true);
  const check = run(process.execPath, [path.join(app, "scripts", "setup.mjs"), "--check"]);
  await assert.rejects(check, (err) => err.code === 1);   // the test copy has no package-lock.json
});

test("the CLI tells the user to run setup when the model is missing", { skip: realModel }, async () => {
  await assert.rejects(runCli(photo), (err) => err.code === 1 && /npm run setup/.test(err.stderr));
});

test("the CLI makes a cutout with no network", async () => {
  await installModel();
  await runCli(photo, "--out", path.join(tmp, "out"));
  await assertCutout(path.join(tmp, "out", "disc-no-bg.png"));
});

test("the CLI applies the rotation that a phone stores in the photo", async () => {
  await installModel();
  // Orientation 6: the stored pixels are on their side, 240x320, and a viewer shows 320x240.
  const phonePhoto = path.join(tmp, "phone.jpg");
  await sharp(await sharp(photo).rotate(270).toBuffer()).withMetadata({ orientation: 6 }).jpeg().toFile(phonePhoto);
  await runCli(phonePhoto, "--out", path.join(tmp, "out"));
  await assertCutout(path.join(tmp, "out", "phone-no-bg.png"));
});

// A little-endian TIFF block with the fields of a phone photo. Returns the block and the place of the maker note.
function phoneExif(preview) {
  const parts = [];
  let end = 8;
  const put = (bytes) => {
    const at = end;
    parts.push(bytes);
    end += bytes.length;
    return at;
  };
  const u16 = (...values) => Buffer.from(new Uint16Array(values).buffer);
  const u32 = (...values) => Buffer.from(new Uint32Array(values).buffer);
  const ascii = (tag, text) => [tag, 2, text.length + 1, put(Buffer.from(`${text}\0`))];
  const directory = (fields, next = 0) =>
    put(Buffer.concat([u16(fields.length), ...fields.sort((a, b) => a[0] - b[0]).map(([tag, type, count, value]) => Buffer.concat([u16(tag, type), u32(count, value)])), u32(next)]));
  const note = Buffer.from("Apple iOS\0maker note bytes");
  const noteAt = put(note);
  const exif = directory([
    ascii(0x9003, "2024:05:06 07:08:09"), ascii(0x9011, "+02:00"), [0x9291, 2, 4, Buffer.from("123\0").readUInt32LE()],
    [0x927c, 7, note.length, noteAt], [0xa001, 3, 1, 0xffff], [0xa002, 4, 1, 999], [0xa003, 4, 1, 999],
  ]);
  const gps = directory([[1, 2, 2, "N".charCodeAt(0)], [2, 5, 3, put(u32(52, 1, 5, 1, 6, 1))]]);
  const second = directory([[0x0201, 4, 1, put(preview)], [0x0202, 4, 1, preview.length]]);
  const root = directory([ascii(0x010f, "Apple"), [0x0112, 3, 1, 6], [0x8769, 4, 1, exif], [0x8825, 4, 1, gps]], second);
  return { tiff: Buffer.concat([Buffer.from("II*\0"), u32(root), ...parts]), note, noteAt };
}

function jpegWith(jpeg, segments) {
  const encoded = segments.map(([marker, ...parts]) => {
    const body = Buffer.concat(parts.map((part) => Buffer.from(part)));
    const head = Buffer.from([0xff, marker, 0, 0]);
    head.writeUInt16BE(body.length + 2, 2);
    return Buffer.concat([head, body]);
  });
  return Buffer.concat([jpeg.subarray(0, 2), ...encoded, jpeg.subarray(2)]);
}

const TAKEN = Date.parse("2024-05-06T07:08:09.123+02:00");
const PREVIEW = Buffer.from("PREVIEW WITH THE BACKGROUND");

async function phonePhotoWithMetadata() {
  const { tiff, note, noteAt } = phoneExif(PREVIEW);
  const xmp = `<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" xmlns:tiff="http://ns.adobe.com/tiff/1.0/" xmlns:xmp="http://ns.adobe.com/xap/1.0/" tiff:Orientation="6" xmp:Rating="4"><xmp:Thumbnails><rdf:Alt>${PREVIEW}</rdf:Alt></xmp:Thumbnails></rdf:Description></rdf:RDF></x:xmpmeta>`;
  const caption = Buffer.concat([Buffer.from("8BIM\x04\x04\0\0\0\0\0\x0a\x1c\x02\x78\0\x05Disc!", "latin1")]);
  const pixels = await sharp(await sharp(photo).rotate(270).toBuffer()).jpeg().toBuffer();
  const jpeg = jpegWith(pixels, [
    [0xe1, "Exif\0\0", tiff],
    [0xe1, "http://ns.adobe.com/xap/1.0/\0", xmp],
    [0xed, "Photoshop 3.0\0", caption],
    [0xfe, "A comment"],
  ]);
  return { jpeg, note, noteAt };
}

test("an uncompressed preview does not show the background", async () => {
  const cutout = await sharp({ create: { width: 2, height: 2, channels: 4, background: "#fff" } }).png().toBuffer();
  const u16 = (...values) => Buffer.from(new Uint16Array(values).buffer);
  const u32 = (...values) => Buffer.from(new Uint32Array(values).buffer);
  // IFD0 is empty. IFD1 holds two strips, with SHORT sizes and LONG offsets.
  const second = 14;
  const lists = second + 2 + 2 * 12 + 4;
  const tiff = Buffer.concat([
    Buffer.from("II*\0"), u32(8), u16(0), u32(second),
    u16(2), u16(0x0111, 4), u32(2, lists), u16(0x0117, 3), u32(2), u16(8, 7), u32(0),
    u32(lists + 8, lists + 16), Buffer.from("STRIP-01STRIP02"),
  ]);
  const source = jpegWith(await sharp(cutout).jpeg().toBuffer(), [[0xe1, "Exif\0\0", tiff]]);
  const { png } = await copyMetadata(source, cutout);
  assert.ok((await sharp(png).metadata()).exif, "the EXIF data must stay");
  assert.ok(!png.includes("STRIP"), "the preview pixels must go");
});

test("a PNG profile loses its preview, and XMP can give the capture date", async () => {
  const cutout = await sharp({ create: { width: 2, height: 2, channels: 4, background: "#fff" } }).png().toBuffer();
  const caption = "3842494d04040000000000061c0278000141";
  const hex = `3842494d040c00000000000401020304${caption}`;
  const profile = Buffer.from(`\niptc\n      ${hex.length / 2}\n${hex}\n`);
  const chunk = (type, ...parts) => {
    const body = Buffer.concat([Buffer.from(type), ...parts]);
    const [size, check] = [Buffer.alloc(4), Buffer.alloc(4)];
    size.writeUInt32BE(body.length - 4);
    check.writeUInt32BE(crc32(body));
    return Buffer.concat([size, body, check]);
  };
  const xmp = '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description exif:DateTimeOriginal="2024-05-06T07:08:09+02:00" GImage:Data="OLD+/="><GDepth:Data>OLD</GDepth:Data></rdf:Description></rdf:RDF>';
  const title = Buffer.from("Raw profile type iptc\0");
  for (const added of [chunk("tEXt", title, profile), chunk("zTXt", title, Buffer.from([0]), deflateSync(profile))]) {
    const source = Buffer.concat([
      cutout.subarray(0, 33), chunk("iTXt", Buffer.from("XML:com.adobe.xmp\0\0\0\0\0"), Buffer.from(xmp)), added, cutout.subarray(33),
    ]);
    const { png, taken } = await copyMetadata(source, cutout);
    const profiles = (await sharp(png).metadata()).comments.filter(({ keyword }) => keyword === "Raw profile type iptc");
    assert.deepEqual(profiles.map(({ text }) => text.trim().split("\n").slice(2).join("")), [caption]);
    assert.equal(taken, Date.parse("2024-05-06T07:08:09+02:00"));
    assert.doesNotMatch((await sharp(png).metadata()).xmp.toString(), /GImage|GDepth|OLD/);
  }
});

test("XMP with renamed fields is left out", async () => {
  const cutout = await sharp({ create: { width: 2, height: 2, channels: 4, background: "#fff" } }).png().toBuffer();
  const xmp = '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description xmlns:im="http://ns.google.com/photos/1.0/image/" im:Data="OLD"/></rdf:RDF>';
  const source = await sharp(cutout).jpeg().withXmp(xmp).toBuffer();
  assert.ok((await sharp(source).metadata()).xmp);
  const { png } = await copyMetadata(source, cutout);
  assert.equal((await sharp(png).metadata()).xmp, undefined);
});

async function assertMetadata(png, { note, noteAt }) {
  const { exif, xmp, comments, orientation, width, height } = await sharp(png).metadata();
  assert.ok(exif, "the cutout must have EXIF data");
  const tiff = exif.toString("latin1", 0, 4) === "Exif" ? exif.subarray(6) : exif;
  assert.deepEqual([width, height, orientation], [320, 240, 1]);
  assert.deepEqual(tiff.subarray(noteAt, noteAt + note.length), note, "the maker note must stay in place");
  assert.ok(tiff.includes("2024:05:06 07:08:09"));
  assert.ok(tiff.includes(Buffer.from(new Uint32Array([52, 1, 5, 1, 6, 1]).buffer)), "the position must stay");
  assert.ok(!png.includes(PREVIEW), "a preview must not show the background");
  assert.match(xmp.toString(), /tiff:Orientation="1" xmp:Rating="4"/);
  assert.ok(comments.some(({ keyword, text }) => keyword === "Comment" && text === "A comment"));
  const iptc = comments.find(({ keyword }) => keyword === "Raw profile type iptc").text;
  assert.ok(Buffer.from(iptc.trim().split("\n").slice(2).join(""), "hex").includes("Disc!"));
}

test("the CLI keeps the metadata and the date of the photo", async () => {
  await installModel();
  const { jpeg, ...expected } = await phonePhotoWithMetadata();
  const input = path.join(tmp, "IMG_0001.jpg");
  await writeFile(input, jpeg);
  await runCli(input, "--out", path.join(tmp, "out"));
  const output = path.join(tmp, "out", "IMG_0001-no-bg.png");
  await assertCutout(output);
  await assertMetadata(await readFile(output), expected);
  assert.equal(Math.round((await stat(output)).mtimeMs), TAKEN);
});

test("the CLI uses the file date when the photo has no capture date", async () => {
  await installModel();
  await utimes(photo, 1_600_000_000, 1_600_000_000);
  await runCli(photo, "--out", path.join(tmp, "out-date"));
  assert.equal((await stat(path.join(tmp, "out-date", "disc-no-bg.png"))).mtimeMs, 1_600_000_000_000);
});

test("the CLI makes a cutout when the metadata is damaged", async () => {
  await installModel();
  const input = path.join(tmp, "damaged.jpg");
  const pixels = await sharp(photo).jpeg().toBuffer();
  await writeFile(input, jpegWith(pixels, [[0xe1, "Exif\0\0II*\0\xff\xff\0\0"], [0xed, "Photoshop 3.0\x008BIM\x04\x04\xff\0\0\0\0\0"]]));
  await runCli(input, "--out", path.join(tmp, "out"));
  await assertCutout(path.join(tmp, "out", "damaged-no-bg.png"));
});

test("the browser app makes a cutout with no network", { timeout: 300_000 }, async () => {
  await installModel();
  const server = spawn(process.execPath, ["--import", pathToFileURL(blocker).href, path.join(app, "scripts", "serve.mjs")], {
    env: { ...process.env, PORT: String(PORT), BGREMOVER_OUTPUT_DIR: path.join(tmp, "saved") },
    stdio: ["ignore", "pipe", "inherit"],
  });
  let browser;
  try {
    await new Promise((resolve, reject) => {
      server.stdout.once("data", resolve);
      server.once("exit", (code) => reject(new Error(`server stopped with code ${code}`)));
    });
    const origin = `http://localhost:${PORT}`;
    assert.equal((await fetch(`${origin}/..%2f..%2fdisc.png`)).status, 404, "files outside web/ must not be served");
    const foreign = await fetch(`${origin}/cutout`, { method: "POST", headers: { origin: "https://example.com" }, body: "x" });
    assert.equal(foreign.status, 403, "other websites must not use the server");
    const foreignSave = await fetch(`${origin}/save?name=x&date=1`, { method: "POST", headers: { origin: "https://example.com" }, body: "x" });
    assert.equal(foreignSave.status, 403, "other websites must not save files");

    browser = await chromium.launch();
    const context = await browser.newContext();
    // One cutout with the real model takes more than 20 s on a GitHub machine.
    context.setDefaultTimeout(120_000);
    const outside = [];
    await context.route(
      (url) => /^https?:$/.test(url.protocol) && url.origin !== origin,
      (route) => {
        outside.push(route.request().url());
        return route.abort();
      },
    );
    const page = await context.newPage();
    await page.goto(origin + "/?src=https://example.invalid/test.png");
    assert.deepEqual(outside, []);
    assert.equal(await page.evaluate(() => performance.getEntriesByType("resource").some(r => r.name.includes("/cutout"))), false);
    const look = await page.evaluate(async () => {
      await document.fonts.ready;
      const style = getComputedStyle(document.documentElement);
      return [style.colorScheme, style.backgroundColor, [...document.fonts].some((f) => f.status === "loaded" && f.family.includes("Inter"))];
    });
    assert.deepEqual(look, ["dark", "rgb(21, 16, 25)", true], "the page is dark in a light browser and uses the local font");
    await page.setInputFiles("#file-input", photo);
    await page.waitForFunction(() => /^(failed|\d+x\d+)/.test(document.querySelector("#status").textContent), null, {
      timeout: 170_000,
    });
    const status = await page.textContent("#status");
    console.log(`browser status: ${status}`);
    assert.match(status, /^320x240/);
    const dataUrl = await page.evaluate(() => document.querySelector("#cv").toDataURL("image/png"));
    await assertCutout(Buffer.from(dataUrl.split(",")[1], "base64"));

    const { jpeg, ...expected } = await phonePhotoWithMetadata();
    const phonePhoto = path.join(tmp, "My.Photo 1.jpg");
    await writeFile(phonePhoto, jpeg);
    await page.setInputFiles("#file-input", phonePhoto);
    await page.waitForFunction(() => !document.querySelector("#save").disabled);
    const [download] = await Promise.all([page.waitForEvent("download"), page.click("#dl")]);
    assert.equal(download.suggestedFilename(), "My.Photo 1-no-bg.png");
    await assertMetadata(await readFile(await download.path()), expected);
    for (const name of ["My.Photo 1-no-bg.png", "My.Photo 1-no-bg (2).png"]) {
      await page.click("#save");
      await page.waitForFunction((end) => document.querySelector("#status").textContent.endsWith(end), name);
      const saved = path.join(tmp, "saved", name);
      await assertMetadata(await readFile(saved), expected);
      assert.equal(Math.round((await stat(saved)).mtimeMs), TAKEN);
    }

    // A job: the launcher sends the folder, the page chooses a photo and saves the cutout in the job.
    const job = path.join(tmp, "Garden & party");
    await mkdir(path.join(job, "originals"), { recursive: true });
    await writeFile(path.join(job, "originals/IMG_1.jpg"), jpeg);
    const item = (id, file, extra) => ({ id, kind: "photo", current: `originals/${file}`, covered: null, selected: true, status: "covered", ...extra });
    await writeFile(path.join(job, "job.json"), JSON.stringify({
      format: "private-media-tools-job", version: 1, state: "ready",
      items: [item("one", "IMG_1.jpg"), item("gone", "IMG_2.jpg"), item("movie", "a.mov", { kind: "video" }), item("no", "no.jpg", { selected: false })],
    }));
    const opened = (from) => fetch(`${origin}/api/job`, { method: "POST", headers: { origin: from }, body: JSON.stringify({ folder: job }) });
    assert.equal((await opened("https://example.com")).status, 403, "other websites must not open a job");
    const { job: id } = await (await opened(origin)).json();
    await page.goto(`${origin}/?job=${id}`);
    await page.getByLabel("Photo from the job Garden & party").selectOption("one");
    assert.deepEqual(await page.locator("#job-file option").allTextContents(), ["Choose a photo", "IMG_1.jpg", "IMG_2.jpg (file not found)"]);
    await page.waitForFunction(() => !document.querySelector("#save").disabled);
    await page.click("#save");
    await page.waitForFunction(() => document.querySelector("#status").textContent.startsWith("Saved:"));
    const cutout = path.join(job, "edited/IMG_1-no-bg.png");
    await assertMetadata(await readFile(cutout), expected);
    assert.equal(Math.round((await stat(cutout)).mtimeMs), TAKEN);
    const { items } = JSON.parse(await readFile(path.join(job, "job.json"), "utf8"));
    assert.equal(items[0].status, "covered", "the photo itself does not change");
    assert.deepEqual([items[4].made_from, items[4].current, items[4].status], ["one", "edited/IMG_1-no-bg.png", "new"]);
    if (realModel && process.platform === "linux") {
      const memory = Number((await readFile(`/proc/${server.pid}/status`, "utf8")).match(/VmRSS:\s+(\d+)/)[1]) / 1024;
      console.log(`server memory after three cutouts: ${Math.round(memory)} MB`);
      assert.ok(memory < 2500, `the server must give back the memory of each photo, it keeps ${Math.round(memory)} MB`);
    }
    await page.goto(`${origin}/?job=closed`);
    await page.getByText("This job is not open.").waitFor();

    const notes = path.join(tmp, "notes.png");
    await writeFile(notes, "not an image");
    await page.setInputFiles("#file-input", notes);
    await page.waitForFunction(() => document.querySelector("#status").textContent.startsWith("failed"));
    assert.deepEqual(outside, [], "the page must not contact other servers");
  } finally {
    await browser?.close();
    server.kill();
  }
});

test("pixels keep only the color that is visible", () => {
  const pixels = [];
  for (let alpha = 0; alpha < 256; alpha++) for (const color of [0, 1, 77, 128, 200, 255]) pixels.push(color, 255 - color, 60, alpha);
  const data = Uint8ClampedArray.from(pixels);
  dropHiddenColors(data);
  for (let i = 0; i < data.length; i += 4) {
    const alpha = pixels[i + 3];
    assert.equal(data[i + 3], alpha);
    for (let c = i; c < i + 3; c++) {
      if (alpha === 0) assert.equal(data[c], 0);
      if (alpha === 255) assert.equal(data[c], pixels[c]);
      assert.ok(Math.abs(((data[c] - pixels[c]) * alpha) / 255) <= 1, "soft edges look the same on each background");
    }
  }
});

test("the CLI leaves no hidden background in a cutout", async () => {
  await installModel();
  await runCli(await colorPhoto("color-cli.png"), "--out", path.join(tmp, "out"));
  const output = path.join(tmp, "out", "color-cli-no-bg.png");
  await assertCutout(output);
  await assertNoHiddenBackground(output);
});

test("a repair uses the colors of the photo and keeps the metadata of the cutout", async () => {
  const { jpeg } = await phonePhotoWithMetadata();
  const cut = await sharp({ create: { width: 320, height: 240, channels: 4, background: "#0000" } }).png().toBuffer();
  const { png } = await copyMetadata(jpeg, cut);
  const mask = Buffer.alloc(320 * 240 * 4, 255);
  mask[3] = 0;
  const raw = { width: 320, height: 240, channels: 4 };
  const repaired = await applyMask(jpeg, png, await sharp(mask, { raw }).png().toBuffer());
  const data = await sharp(repaired).raw().toBuffer();
  assert.deepEqual([...data.subarray(0, 4)], [0, 0, 0, 0]);
  const center = (120 * 320 + 160) * 4;
  assert.ok(data[center] > 250 && data[center + 3] === 255, "the white disc is back");
  const [before, after] = [await sharp(png).metadata(), await sharp(repaired).metadata()];
  for (const field of ["exif", "xmp", "comments", "orientation", "width", "height"]) assert.deepEqual(after[field], before[field], field);
  assert.ok(after.exif && after.xmp && after.comments.length);
  await assert.rejects(applyMask(jpeg, png, await sharp(cut).resize(2, 1).png().toBuffer()), /size of the photo/);
});

test("the edge brush brings parts back, removes parts and takes back a stroke", { timeout: 300_000 }, async () => {
  await installModel();
  const { jpeg, ...expected } = await phonePhotoWithMetadata();
  const input = path.join(tmp, "brush.jpg");
  await writeFile(input, jpeg);
  const port = PORT + 2;
  const output = path.join(tmp, "brush-out");
  const server = spawn(process.execPath, ["--import", pathToFileURL(blocker).href, path.join(app, "scripts", "serve.mjs")], {
    env: { ...process.env, PORT: String(port), BGREMOVER_OUTPUT_DIR: output },
    stdio: ["ignore", "pipe", "inherit"],
  });
  let browser;
  try {
    await new Promise((resolve, reject) => {
      server.stdout.once("data", resolve);
      server.once("exit", (code) => reject(new Error(`server stopped with code ${code}`)));
    });
    const origin = `http://localhost:${port}`;
    for (const route of ["/photo", "/repair?mask=1"]) {
      const foreign = await fetch(`${origin}${route}`, { method: "POST", headers: { origin: "https://example.com" }, body: "xx" });
      assert.equal(foreign.status, 403, "other websites must not use the server");
    }
    browser = await chromium.launch();
    const page = await (await browser.newContext({ viewport: { width: 1280, height: 900 } })).newPage();
    page.setDefaultTimeout(120_000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(origin);
    const button = (name) => page.getByRole("button", { name, exact: true });
    assert.ok(await button("Fix edges").isDisabled(), "there is nothing to repair yet");
    await page.setInputFiles("#file-input", input);
    await page.waitForFunction(() => !document.querySelector("#fix").disabled);
    const alphas = () => page.evaluate(() => {
      const { data } = document.querySelector("#cv").getContext("2d").getImageData(0, 0, 320, 240);
      return Array.from({ length: 320 * 240 }, (_, i) => data[i * 4 + 3]);
    });
    const at = (list, x, y) => list[y * 320 + x];
    const original = await alphas();

    // Places are in pixels of the photo.
    const drag = async (from, to) => {
      const box = await page.locator("#cv").boundingBox();
      const place = ([x, y]) => [box.x + (x * box.width) / 320, box.y + (y * box.height) / 240];
      await page.mouse.move(...place(from));
      await page.mouse.down();
      await page.mouse.move(...place(to), { steps: 5 });
      await page.mouse.up();
    };
    await button("Fix edges").click();
    await button("Done").waitFor();
    assert.ok(await button("Undo").isDisabled());
    await drag([20, 30], [90, 30]); // "Bring back" is the first brush.
    const back = await alphas();
    assert.equal(at(back, 50, 30), 255, "the background is back below the stroke");
    assert.equal(at(back, 50, 200), at(original, 50, 200), "other parts do not change");
    await button("Remove").click();
    await drag([130, 120], [190, 120]);
    const removed = await alphas();
    assert.equal(at(removed, 160, 120), 0, "the center of the disc is gone");
    assert.equal(at(removed, 50, 30), 255);

    await page.keyboard.press("Control+z");
    assert.deepEqual(await alphas(), back, "undo takes back only the last stroke");
    await button("Undo").click();
    assert.deepEqual(await alphas(), original, "undo of all strokes gives the first cutout");
    assert.ok(await button("Undo").isDisabled());

    // The same places are correct when the photo is enlarged and moved.
    await page.locator("#zoom").fill("4");
    await page.evaluate(() => document.querySelector("#stage").scrollTo(0, 0));
    await button("Bring back").click();
    await drag([20, 20], [40, 20]);
    await page.locator("#zoom").fill("1");
    await button("Remove").click();
    await drag([130, 120], [190, 120]);
    const last = await alphas();
    assert.equal(at(last, 30, 20), 255);
    assert.equal(at(last, 30, 40), at(original, 30, 40), "a larger zoom gives a finer brush");

    await button("Save").click();
    await page.waitForFunction(() => document.querySelector("#status").textContent.startsWith("Saved:"));
    const saved = path.join(output, "brush-no-bg.png");
    await assertMetadata(await readFile(saved), expected);
    assert.equal(Math.round((await stat(saved)).mtimeMs), TAKEN);
    const { data } = await sharp(saved).raw().toBuffer({ resolveWithObject: true });
    assert.deepEqual(Array.from({ length: 320 * 240 }, (_, i) => data[i * 4 + 3]), last, "the file is the same as the screen");
    assert.ok(data[(120 * 320 + 160) * 4] === 0, "the removed white disc is not in the file");
    assert.ok(data[(20 * 320 + 30) * 4] < 10, "the black background is back in its own color");
    const [download] = await Promise.all([page.waitForEvent("download"), button("Download PNG").click()]);
    assert.deepEqual(await readFile(await download.path()), await readFile(saved));

    await assertNoHiddenBackground(saved);

    // Another photo needs a yes while a repair is not saved.
    await drag([100, 200], [120, 200]);
    await button("Done").click();
    let questions = 0;
    page.once("dialog", (dialog) => { questions++; return dialog.dismiss(); });
    await page.setInputFiles("#file-input", photo);
    assert.equal(questions, 1);
    assert.ok(await button("Save").isEnabled(), "the repair is still there");
    page.once("dialog", (dialog) => { questions++; return dialog.accept(); });
    await page.setInputFiles("#file-input", photo);
    await page.waitForFunction(() => /^\d+x\d+/.test(document.querySelector("#status").textContent));
    assert.equal(questions, 2);
    await button("Fix edges").click();
    assert.ok(await button("Undo").isDisabled(), "strokes do not go to the next photo");
    await button("Done").click(); // It waits until the photo is ready.

    // Without a repair, no way out of the page gives the background.
    await page.setInputFiles("#file-input", await colorPhoto("color-page.png"));
    await page.waitForFunction(() => !document.querySelector("#save").disabled);
    const [clean] = await Promise.all([page.waitForEvent("download"), button("Download PNG").click()]);
    await assertNoHiddenBackground(await readFile(await clean.path()));
    await button("Save").click();
    await page.waitForFunction(() => document.querySelector("#status").textContent.endsWith("color-page-no-bg.png"));
    await assertNoHiddenBackground(path.join(output, "color-page-no-bg.png"));

    // A photo of a job: the server reads the photo from the job.
    const job = path.join(tmp, "brush-job");
    await mkdir(path.join(job, "originals"), { recursive: true });
    await copyFile(await colorPhoto("color-job.png"), path.join(job, "originals/color-job.png"));
    await writeFile(path.join(job, "job.json"), JSON.stringify({
      format: "private-media-tools-job", version: 1, state: "ready",
      items: [{ id: "one", kind: "photo", current: "originals/color-job.png", covered: null, selected: true, status: "new" }],
    }));
    const { job: id } = await (await fetch(`${origin}/api/job`, { method: "POST", headers: { origin }, body: JSON.stringify({ folder: job }) })).json();
    await page.goto(`${origin}/?job=${id}`);
    await page.locator("#job-file").selectOption("one");
    await page.waitForFunction(() => !document.querySelector("#save").disabled);
    for (const name of ["color-job-no-bg.png", "color-job-no-bg (2).png"]) {
      await button("Save").click();
      await page.waitForFunction(() => /^(Saved|failed)/.test(document.querySelector("#status").textContent));
      const [file] = (await readdir(path.join(job, "edited"))).filter((found) => found === name);
      assert.ok(file, `${name} is not in ${await readdir(path.join(job, "edited"))}`);
      await assertNoHiddenBackground(path.join(job, "edited", name));
      if (name.includes("(2)")) break;
      await button("Fix edges").click();
      await button("Done").waitFor();
      await drag([20, 30], [90, 30]);
      await page.evaluate(() => { document.querySelector("#status").textContent = ""; });
    }
    const job2 = await sharp(path.join(job, "edited/color-job-no-bg (2).png")).raw().toBuffer();
    assert.deepEqual([...job2.subarray((30 * 320 + 50) * 4, (30 * 320 + 50) * 4 + 4)], [0x4a, 0x30, 0x60, 255], "the exact color of the photo is back");
    assert.deepEqual(errors, []);
  } finally {
    await browser?.close();
    server.kill();
  }
});

// The folder window is fake, because it cannot open in a test. It gives the folder in the answer file. If the file is
// empty, it closes: with no text on Windows, with code 1 on other systems.
test("the page saves in a new subfolder of the folder that holds the image", { timeout: 180_000 }, async () => {
  await installModel();
  const fake = path.join(tmp, "fake-window.mjs");
  const answer = path.join(tmp, "answer.txt");
  const calls = path.join(tmp, "calls.txt");
  const folderA = path.join(tmp, "folder-a");
  const folderB = path.join(tmp, "folder-b");
  await mkdir(folderA);
  await mkdir(folderB);
  await writeFile(answer, "");
  await writeFile(calls, "");
  await writeFile(
    fake,
    `import childProcess from "node:child_process"; import { appendFileSync, readFileSync } from "node:fs"; import { syncBuiltinESMExports } from "node:module";
const { execFile } = childProcess;
childProcess.execFile = (command, args, ...rest) => {
  // On Windows, PowerShell also sets the file dates. That call must run.
  if (!["osascript", "zenity"].includes(command) && !args.join().includes("FolderBrowserDialog")) return execFile(command, args, ...rest);
  appendFileSync(${JSON.stringify(calls)}, command + "\\n");
  const folder = readFileSync(${JSON.stringify(answer)}, "utf8");
  const closed = !folder && process.platform !== "win32" ? Object.assign(new Error("closed"), { code: 1 }) : null;
  setImmediate(rest.at(-1), closed, folder, "");
};
syncBuiltinESMExports();`,
  );
  const inA = path.join(folderA, "disc.png");
  const inB = path.join(folderB, "other.png");
  await copyFile(photo, inA);
  await copyFile(photo, inB);
  const port = PORT + 1;
  const env = { ...process.env, PORT: String(port), HOME: path.join(tmp, "home"), LOCALAPPDATA: path.join(tmp, "home") };
  delete env.BGREMOVER_OUTPUT_DIR;
  const server = spawn(process.execPath, ["--import", pathToFileURL(fake).href, path.join(app, "scripts", "serve.mjs")], { env, stdio: ["ignore", "pipe", "inherit"] });
  const windows = async () => (await readFile(calls, "utf8")).split("\n").filter(Boolean).length;
  let browser;
  try {
    await new Promise((resolve, reject) => {
      server.stdout.once("data", resolve);
      server.once("exit", (code) => reject(new Error(`server stopped with code ${code}`)));
    });
    const origin = `http://localhost:${port}`;
    const post = (route, from = origin) => fetch(`${origin}${route}`, { method: "POST", headers: { origin: from }, body: "x" });
    assert.equal((await post("/api/folder/choose", "https://example.com")).status, 403, "other websites must not open the window");
    assert.equal(await windows(), 0);
    assert.equal((await post("/save?name=x&date=1")).status, 409, "no save before the user chooses the folder of the image");

    browser = await chromium.launch();
    const page = await (await browser.newContext()).newPage();
    await page.goto(origin);
    await page.getByText("Save puts the cutout in the new folder bgremover").waitFor();
    const saved = async (name) => (await readdir(path.join(path.dirname(name), "bgremover"))).sort();

    await page.setInputFiles("#file-input", inA);
    await page.waitForFunction(() => !document.querySelector("#save").disabled, null, { timeout: 170_000 });
    await page.click("#save");
    await page.getByText("No folder chosen. Nothing was saved.").waitFor();
    assert.equal(await windows(), 1);

    await writeFile(answer, folderB);
    await page.click("#save");
    await page.getByText("That folder does not hold disc.png.").waitFor();
    assert.equal(await windows(), 2);
    await assert.rejects(stat(path.join(folderB, "bgremover")), "a wrong folder gets no subfolder");

    await writeFile(answer, folderA);
    await page.click("#save");
    await page.waitForFunction(() => document.querySelector("#status").textContent.startsWith("Saved:"));
    assert.equal(await page.textContent("#status"), `Saved: ${path.join(folderA, "bgremover", "disc-no-bg.png")}`);
    assert.deepEqual(await saved(inA), ["disc-no-bg.png"]);
    assert.deepEqual(await readdir(folderA), ["bgremover", "disc.png"], "the original stays and the result is in the subfolder");
    assert.equal(await windows(), 3);

    await page.click("#save");
    await page.waitForFunction(() => document.querySelector("#status").textContent.endsWith("disc-no-bg (2).png"));
    assert.equal(await windows(), 3, "the folder is remembered for the same folder");

    // An image from another folder asks again and saves there.
    await writeFile(answer, folderB);
    await page.setInputFiles("#file-input", inB);
    await page.waitForFunction(() => !document.querySelector("#save").disabled, null, { timeout: 170_000 });
    await page.click("#save");
    await page.waitForFunction(() => document.querySelector("#status").textContent.endsWith("other-no-bg.png"));
    assert.deepEqual(await saved(inB), ["other-no-bg.png"]);
    assert.equal(await windows(), 4);
    assert.deepEqual(await saved(inA), ["disc-no-bg (2).png", "disc-no-bg.png"], "nothing of the second image went to the first folder");
  } finally {
    await browser?.close();
    server.kill();
  }
});

test("the CLI saves in a new folder bgremover next to the input by default", { timeout: 180_000 }, async () => {
  await installModel();
  const folder = path.join(tmp, "cli-default");
  await mkdir(folder);
  await copyFile(photo, path.join(folder, "disc.png"));
  await runCli(path.join(folder, "disc.png"));
  await assertCutout(path.join(folder, "bgremover", "disc-no-bg.png"));
  assert.deepEqual((await readdir(folder)).sort(), ["bgremover", "disc.png"]);

  // A second run keeps the first cutout, for example one with repaired edges.
  const first = path.join(folder, "bgremover", "disc-no-bg.png");
  await writeFile(first, "repaired");
  const { stdout } = await runCli(path.join(folder, "disc.png"));
  assert.match(stdout, /disc-no-bg \(2\)\.png/);
  assert.equal(await readFile(first, "utf8"), "repaired");
  await assertCutout(path.join(folder, "bgremover", "disc-no-bg (2).png"));
});
