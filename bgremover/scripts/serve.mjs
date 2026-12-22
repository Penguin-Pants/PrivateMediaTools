#!/usr/bin/env node
// Serves web/ on this computer only. Use --open to open the page in the default browser.

import { spawn } from "node:child_process";
import { createReadStream } from "node:fs";
import { access, stat } from "node:fs/promises";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { MODEL_ID } from "../web/shared.mjs";

const webDir = path.join(path.dirname(path.dirname(fileURLToPath(import.meta.url))), "web");

const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript",
  ".mjs": "text/javascript",
  ".json": "application/json",
  ".wasm": "application/wasm",
};

async function handle(req, res) {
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
const url = `http://localhost:${port}/`;

try {
  await access(path.join(webDir, "vendor", "transformers.min.js"));
  await access(path.join(webDir, "models", MODEL_ID, "onnx", "model.onnx"));
} catch {
  console.error("BGremover is not set up. Run: npm ci && npm run setup");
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
