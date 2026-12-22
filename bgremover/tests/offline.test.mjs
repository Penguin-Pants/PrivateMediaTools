// Checks that both parts of BGremover work with no network access.
//
// By default this uses a stub model, so it needs no download. Set
// BGREMOVER_REAL_MODEL=1 to use the model that "npm run setup" installed.
// Playwright must be on NODE_PATH.

import assert from "node:assert/strict";
import { execFile, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { access, copyFile, cp, mkdir, mkdtemp, readFile, rm, symlink, writeFile } from "node:fs/promises";
import http from "node:http";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { promisify } from "node:util";
import sharp from "sharp";
import { MODEL_ID } from "../lib/model.mjs";
import { installFile } from "../scripts/setup.mjs";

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

test("the browser app makes a cutout with no network", { timeout: 180_000 }, async () => {
  await installModel();
  const server = spawn(process.execPath, ["--import", pathToFileURL(blocker).href, path.join(app, "scripts", "serve.mjs")], {
    env: { ...process.env, PORT: String(PORT) },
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

    browser = await chromium.launch();
    const context = await browser.newContext();
    const outside = [];
    await context.route(
      (url) => /^https?:$/.test(url.protocol) && url.origin !== origin,
      (route) => {
        outside.push(route.request().url());
        return route.abort();
      },
    );
    const page = await context.newPage();
    await page.goto(origin);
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
