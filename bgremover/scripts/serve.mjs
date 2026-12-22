#!/usr/bin/env node
// Runs the browser app on this computer only. The page sends an image here and gets the cutout back.
// Use --open to open the page in the default browser.

import { spawn } from "node:child_process";
import { createReadStream } from "node:fs";
import { stat } from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { removeBackground, requireModel } from "../lib/remover.mjs";

const webDir = path.join(path.dirname(path.dirname(fileURLToPath(import.meta.url))), "web");

const MAX_IMAGE_BYTES = 50 * 1024 * 1024;

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".woff2": "font/woff2",
  ".js": "text/javascript",
  ".mjs": "text/javascript",
};

async function cutout(req, res) {
  // Other websites must not be able to use this server.
  if (req.headers.origin !== origin) {
    res.writeHead(403).end("not allowed");
    return;
  }
  try {
    const chunks = [];
    let size = 0;
    for await (const chunk of req) {
      size += chunk.length;
      if (size > MAX_IMAGE_BYTES) throw new Error("the image is too large");
      chunks.push(chunk);
    }
    const image = await removeBackground(Buffer.concat(chunks));
    const png = await image.toSharp().png().toBuffer();
    res.writeHead(200, { "Content-Type": "image/png", "Content-Length": png.length }).end(png);
  } catch (err) {
    console.error(err);
    if (!res.headersSent) res.writeHead(422, { "Content-Type": "text/plain; charset=utf-8", Connection: "close" });
    res.end(err.message);
  }
}

async function handle(req, res) {
  if (req.method === "POST" && req.url === "/cutout") {
    await cutout(req, res);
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
const url = `${origin}/`;

try {
  await requireModel();
} catch (err) {
  console.error(err.message);
  process.exit(1);
}

const server = http.createServer(handle);
server.on("error", (err) => {
  console.error(
    err.code === "EADDRINUSE"
      ? `Port ${port} is in use. BGremover may already be open at ${url}. To use a different port, set PORT.`
      : err.message,
  );
  process.exitCode = 1;
});
server.listen(port, "localhost", () => {
  console.log(`BGremover is at ${url}. Press Ctrl+C to stop it.`);
  if (process.argv.includes("--open")) openBrowser(url);
});
