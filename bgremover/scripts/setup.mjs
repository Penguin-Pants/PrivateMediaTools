#!/usr/bin/env node
// One-time setup. After "npm ci", this is the only part of BGremover that uses the network.
//
// Downloads the model to models/ from one fixed revision and checks the
// SHA-256 of every file. A file that does not match is not installed. It is
// safe to run again: files that are already correct are kept.
//
// "node scripts/setup.mjs --check" changes nothing. It ends with exit code 1 if the setup is
// necessary: after an interrupted setup, a damaged file or an update of BGremover.

import { createHash } from "node:crypto";
import { createReadStream, createWriteStream } from "node:fs";
import { mkdir, readFile, rename, rm, stat } from "node:fs/promises";
import path from "node:path";
import { Readable, Transform } from "node:stream";
import { pipeline } from "node:stream/promises";
import { fileURLToPath, pathToFileURL } from "node:url";
import { MODEL_FILES, MODEL_ID, MODEL_REVISION, MODELS_DIR } from "../lib/model.mjs";

const STALL_TIMEOUT_MS = 60_000;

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

// npm writes node_modules/.package-lock.json as the last step of an installation.
export async function packagesAreInstalled(folder) {
  let wanted, installed;
  try {
    [wanted, installed] = await Promise.all(["package-lock.json", "node_modules/.package-lock.json"]
      .map(async (file) => JSON.parse(await readFile(path.join(folder, file), "utf8")).packages));
  } catch {
    return false;
  }
  const names = Object.keys(wanted).filter((name) => name);
  // Packages for other systems are optional and not installed.
  return names.every((name) => (installed[name] ? installed[name].version === wanted[name].version : wanted[name].optional))
    && Object.keys(installed).every((name) => wanted[name]);
}

export async function modelIsInstalled(folder = path.join(MODELS_DIR, MODEL_ID)) {
  const found = await Promise.all(MODEL_FILES.map(async ({ file, sha256 }) => (await hashFile(path.join(folder, file))) === sha256));
  return found.every(Boolean);
}

async function main() {
  if (process.argv.includes("--check")) {
    const root = fileURLToPath(new URL("../", import.meta.url));
    process.exitCode = (await packagesAreInstalled(root)) && (await modelIsInstalled()) ? 0 : 1;
    return;
  }
  for (const { file, sha256 } of MODEL_FILES) {
    console.log(`${file}: checking or downloading`);
    const url = `https://huggingface.co/${MODEL_ID}/resolve/${MODEL_REVISION}/${file}`;
    const downloaded = await installFile(url, path.join(MODELS_DIR, MODEL_ID, file), sha256);
    const { size } = await stat(path.join(MODELS_DIR, MODEL_ID, file));
    console.log(`${file} (${size} bytes): ${downloaded ? "downloaded and verified" : "already installed"}`);
  }
  console.log("Setup is complete. BGremover now works without a network connection.");
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((err) => {
    console.error(`setup failed: ${err.message}${err.cause ? ` (${err.cause.message})` : ""}`);
    process.exitCode = 1;
  });
}
