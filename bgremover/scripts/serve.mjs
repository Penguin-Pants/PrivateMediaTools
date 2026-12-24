#!/usr/bin/env node
// Runs the browser app on this computer only. The page sends an image here and gets the cutout back.
// Use --open to open the page in the default browser.

import { spawn } from "node:child_process";
import { createReadStream } from "node:fs";
import { readFile, rm, stat, writeFile } from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { OpenJobs, saveNewItem, temporaryFile } from "../lib/jobfile.mjs";
import { removeBackground, requireModel } from "../lib/remover.mjs";
import { applyMask, photoForScreen } from "../lib/repair.mjs";
import { saveNew, setDates } from "../lib/save.mjs";
import { SaveFolder, validFile } from "../lib/savefolder.mjs";
import { normalizeColor } from "../web/shared.mjs";

const webDir = path.join(path.dirname(path.dirname(fileURLToPath(import.meta.url))), "web");

// Cutouts go in the new subfolder "bgremover" of the folder that holds the image. The user chooses that folder in a
// folder window. BGREMOVER_OUTPUT_DIR sets one folder with no window and no subfolder.
const saveFolder = new SaveFolder("bgremover", { subfolder: "bgremover", fixed: process.env.BGREMOVER_OUTPUT_DIR });

const MAX_IMAGE_BYTES = 50 * 1024 * 1024;
const MAX_CUTOUT_BYTES = 400 * 1024 * 1024;
const MAX_REPAIR_BYTES = MAX_IMAGE_BYTES + 2 * MAX_CUTOUT_BYTES;

const jobs = new OpenJobs();

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".woff2": "font/woff2",
  ".js": "text/javascript",
  ".mjs": "text/javascript",
};

async function readBody(req, limit) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > limit) throw new Error("the image is too large");
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

async function readJobPhoto(query) {
  const { path: file } = await jobs.item(query.get("job"), query.get("item"));
  if ((await stat(file)).size > MAX_IMAGE_BYTES) throw new Error("the image is too large");
  return readFile(file);
}

async function cutout(req, res, query) {
  const source = query.has("job") ? await readJobPhoto(query) : await readBody(req, MAX_IMAGE_BYTES);
  const { png, taken } = await removeBackground(source, normalizeColor(query.get("bg")));
  res.writeHead(200, { "Content-Type": "image/png", "Content-Length": png.length, "X-Date-Taken": taken ?? "" }).end(png);
}

// The page needs the photo to bring parts back. The cutout does not contain the removed background.
async function photo(req, res, query) {
  const source = query.has("job") ? await readJobPhoto(query) : await readBody(req, MAX_IMAGE_BYTES);
  const jpeg = await photoForScreen(source);
  res.writeHead(200, { "Content-Type": "image/jpeg", "Content-Length": jpeg.length }).end(jpeg);
}

// The body is the mask, the cutout and the photo. "mask" and "cutout" are sizes in bytes. The photo of a job is not in the body.
async function repair(req, res, query) {
  const body = await readBody(req, MAX_REPAIR_BYTES);
  const [mask, cutout] = [Number(query.get("mask")), Number(query.get("cutout"))];
  if (![mask, cutout].every((size) => Number.isInteger(size) && size > 0) || mask + cutout > body.length) throw new Error("the repair is not valid");
  const source = query.has("job") ? await readJobPhoto(query) : body.subarray(mask + cutout);
  const png = await applyMask(source, body.subarray(mask, mask + cutout), body.subarray(0, mask));
  res.writeHead(200, { "Content-Type": "image/png", "Content-Length": png.length }).end(png);
}

async function save(req, res, query) {
  const name = (query.get("name") ?? "").replace(/[<>:"/\\|?*\x00-\x1f]/g, "_").slice(0, 150);
  const date = Number(query.get("date"));
  if (!name || !Number.isFinite(date)) throw new Error("the name or the date is not valid");
  const folder = query.has("job") ? null : await saveFolder.outputFor(sourceFile(query));
  if (!query.has("job") && !folder) {
    res.writeHead(409, { "Content-Type": "text/plain; charset=utf-8", Connection: "close" }).end("Choose the folder that holds the image first.");
    return;
  }
  const data = await readBody(req, MAX_CUTOUT_BYTES);
  const output = `${name}-no-bg.png`;
  const file = folder ? await saveNew(folder, output, data, date) : await saveInJob(query, output, data, date);
  res.writeHead(200, { "Content-Type": "text/plain; charset=utf-8" }).end(file);
}

// A cutout is a new photo of the job. The next tool can open it.
async function saveInJob(query, name, data, date) {
  const { folder, item } = await jobs.item(query.get("job"), query.get("item"));
  const temp = await temporaryFile(folder, "edited", ".png");
  try {
    await writeFile(temp, data, { flag: "wx" });
    await setDates(temp, date);
    const { current } = await saveNewItem(folder, item.id, temp, name, "photo");
    return path.join(folder, ...current.split("/"));
  } finally {
    await rm(temp, { force: true });
  }
}

const sendJson = (res, value) => res.writeHead(200, { "Content-Type": "application/json" }).end(JSON.stringify(value));

// The launcher sends the folder of a job. The page then uses the id only.
async function openJob(req, res) {
  sendJson(res, { job: await jobs.open(JSON.parse(await readBody(req, 100_000)).folder) });
}

async function listJob(req, res, query) {
  sendJson(res, await jobs.list(query.get("job"), "photo"));
}

// The image that the user works on: its name, size and date. The server checks them against the folder.
function sourceFile(query) {
  const file = { name: query.get("from"), size: Number(query.get("size")), modified: Number(query.get("modified")) };
  return validFile(file) ? file : null;
}

// The page only asks. The folder window opens on this computer, so a page cannot set a path.
async function showFolder(req, res, query) {
  sendJson(res, { folder: await saveFolder.outputFor(sourceFile(query)), fixed: saveFolder.fixed });
}

async function chooseFolder(req, res, query) {
  const controller = new AbortController();
  res.once("close", () => controller.abort()); // the page was closed
  sendJson(res, await saveFolder.choose(sourceFile(query), controller.signal));
}

const actions = {
  "/cutout": cutout, "/photo": photo, "/repair": repair, "/save": save, "/api/job": openJob, "/api/job/files": listJob,
  "/api/folder": showFolder, "/api/folder/choose": chooseFolder,
};

async function act(action, req, res, query) {
  // Other websites must not be able to use this server.
  if (req.headers.origin !== origin) {
    res.writeHead(403).end("not allowed");
    return;
  }
  try {
    await action(req, res, query);
  } catch (err) {
    console.error(err);
    if (!res.headersSent) res.writeHead(422, { "Content-Type": "text/plain; charset=utf-8", Connection: "close" });
    res.end(err.message);
  }
}

async function handle(req, res) {
  const [route, query] = req.url.split("?", 2);
  if (req.method === "POST" && Object.hasOwn(actions, route)) {
    await act(actions[route], req, res, new URLSearchParams(query));
    return;
  }
  let file;
  let info;
  try {
    const pathname = decodeURIComponent(new URL(req.url, "http://localhost").pathname);
    file = path.join(webDir, pathname === "/" ? "index.html" : pathname);
    if (!file.startsWith(webDir + path.sep)) throw new Error("outside web/");
    info = await stat(file);
    if (!info.isFile()) throw new Error("not a file");
  } catch {
    res.writeHead(404).end("not found");
    return;
  }
  res.writeHead(200, {
    "Content-Type": TYPES[path.extname(file)] ?? "application/octet-stream",
    "Content-Length": info.size,
    "Cache-Control": "no-cache",
  });
  if (req.method === "HEAD") {
    res.end();
    return;
  }
  createReadStream(file).on("error", () => res.destroy()).pipe(res);
}

function openBrowser(url) {
  const [command, args] =
    process.platform === "win32"
      ? ["cmd", ["/c", "start", "", url]]
      : [process.platform === "darwin" ? "open" : "xdg-open", [url]];
  spawn(command, args, { stdio: "ignore", detached: true })
    .on("error", () => {}) // The address is printed, so the user can open it.
    .unref();
}

const port = Number(process.env.PORT || 3000);
const origin = `http://localhost:${port}`;
const query = new URLSearchParams();

try {
  await requireModel();
  if (process.env.PRIVATE_MEDIA_JOB) query.set("job", await jobs.open(process.env.PRIVATE_MEDIA_JOB));
  if (process.env.PRIVATE_MEDIA_LAUNCHER) query.set("launcher", process.env.PRIVATE_MEDIA_LAUNCHER); // shows the link back
} catch (err) {
  console.error(err.message);
  process.exit(1);
}

const server = http.createServer(handle);
server.on("error", (err) => {
  console.error(
    err.code === "EADDRINUSE"
      ? `Port ${port} is in use. BGremover may already be open at ${origin}/. To use a different port, set PORT.`
      : err.message,
  );
  process.exitCode = 1;
});
server.listen(port, "localhost", () => {
  console.log(`BGremover is at ${origin}/. Press Ctrl+C to stop it.`);
  if (process.argv.includes("--open")) openBrowser(`${origin}/${query.size ? `?${query}` : ""}`);
});
