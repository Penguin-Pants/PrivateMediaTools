#!/usr/bin/env node
// One-time setup. This is the only part of BGremover that uses the network.
//
// 1. Copies the browser runtime from node_modules to web/vendor/. "npm ci"
//    already checked those packages against package-lock.json.
// 2. Downloads the model to web/models/ from one fixed revision and checks
//    the SHA-256 of every file. A file that does not match is not installed.
//
// It is safe to run again: files that are already correct are kept.

import { createHash } from "node:crypto";
import { createReadStream, createWriteStream } from "node:fs";
import { copyFile, mkdir, rename, rm } from "node:fs/promises";
import path from "node:path";
import { Readable, Transform } from "node:stream";
import { pipeline } from "node:stream/promises";
import { fileURLToPath, pathToFileURL } from "node:url";
import { MODEL_ID } from "../web/shared.mjs";

const rootDir = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const STALL_TIMEOUT_MS = 60_000;

// The library picks the plain build for Safari before version 26 and the asyncify build for all others.
const RUNTIME_FILES = [
  "@huggingface/transformers/dist/transformers.min.js",
  "onnxruntime-web/dist/ort-wasm-simd-threaded.asyncify.mjs",
  "onnxruntime-web/dist/ort-wasm-simd-threaded.asyncify.wasm",
  "onnxruntime-web/dist/ort-wasm-simd-threaded.mjs",
  "onnxruntime-web/dist/ort-wasm-simd-threaded.wasm",
];

const MODEL_REVISION = "de15b22ba131738a16dff04aab8bdf8dc32e3ac1";
const MODEL_FILES = [
  { file: "config.json", sha256: "50acd2d700ee3d5facdcf3aab2312bb586372726dce8bdd5741bdae0ca6eb84f" },
  { file: "preprocessor_config.json", sha256: "447d9ccb2c4129ab0ca045fc293e7d79dbc45e293ac1e94818d865db77f65a54" },
  // Browser app on the GPU
  { file: "onnx/model_fp16.onnx", sha256: "d39b897ceb16ae654c1731f3dba0cf9b368d9cae74b5a57459b455cc8bfec402" },
  // CLI, and browser app without WebGPU
  { file: "onnx/model.onnx", sha256: "5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333" },
];

export async function copyRuntime(root = rootDir) {
  const vendorDir = path.join(root, "web", "vendor");
  await mkdir(vendorDir, { recursive: true });
  for (const file of RUNTIME_FILES) {
    await copyFile(path.join(root, "node_modules", file), path.join(vendorDir, path.basename(file)));
  }
}

async function hashFile(file) {
  const hash = createHash("sha256");
  try {
    await pipeline(createReadStream(file), hash);
  } catch (err) {
    if (err.code === "ENOENT") return null;
    throw err;
  }
  return hash.digest("hex");
}

// Returns false if the correct file was already there.
export async function installFile(url, dest, sha256) {
  if ((await hashFile(dest)) === sha256) return false;

  await mkdir(path.dirname(dest), { recursive: true });
  const partial = `${dest}.part`;
  const hash = createHash("sha256");
  const abort = new AbortController();
  const stalled = () => abort.abort(new Error(`download of ${url} stalled`));
  let timer = setTimeout(stalled, STALL_TIMEOUT_MS);
  try {
    const response = await fetch(url, { signal: abort.signal });
    if (!response.ok) throw new Error(`download of ${url} failed: HTTP ${response.status}`);
    const check = new Transform({
      transform(chunk, _encoding, done) {
        clearTimeout(timer);
        timer = setTimeout(stalled, STALL_TIMEOUT_MS);
        hash.update(chunk);
        done(null, chunk);
      },
    });
    await pipeline(Readable.fromWeb(response.body), check, createWriteStream(partial), { signal: abort.signal });
    const actual = hash.digest("hex");
    if (actual !== sha256) {
      throw new Error(`integrity check failed for ${url}: expected ${sha256}, got ${actual}`);
    }
    await rename(partial, dest);
    return true;
  } catch (err) {
    await rm(partial, { force: true });
    throw abort.signal.aborted ? abort.signal.reason : err;
  } finally {
    clearTimeout(timer);
  }
}

async function main() {
  await copyRuntime();
  console.log("browser runtime: ready");
  for (const { file, sha256 } of MODEL_FILES) {
    console.log(`${file}: checking or downloading`);
    const url = `https://huggingface.co/${MODEL_ID}/resolve/${MODEL_REVISION}/${file}`;
    const downloaded = await installFile(url, path.join(rootDir, "web", "models", MODEL_ID, file), sha256);
    console.log(`${file}: ${downloaded ? "downloaded and verified" : "already installed"}`);
  }
  console.log("Setup is complete. BGremover now works without a network connection.");
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((err) => {
    console.error(`setup failed: ${err.message}${err.cause ? ` (${err.cause.message})` : ""}`);
    process.exitCode = 1;
  });
}
