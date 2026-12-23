#!/usr/bin/env node
import { mkdir, readFile, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import { loadModel, removeBackground, requireModel, withTimeout } from "../lib/remover.mjs";
import { setDates } from "../lib/save.mjs";
import { normalizeColor } from "../web/shared.mjs";

const MKDIR_TIMEOUT_MS = 10_000;

function printUsage() {
  console.log(`bgremover - remove image backgrounds locally. Nothing is uploaded.

Usage:
  bgremover <image...> [--bg <color>] [--out <dir>]

Options:
  --bg <color>   Fill the background with a solid color (name or hex) instead of alpha.
  --out <dir>    Write output files here instead of in the folder "bgremover" next to each input.
  -h, --help     Show this help.

Examples:
  bgremover photo.jpg
  bgremover a.jpg b.png --bg white --out ./cut

Run "npm run setup" one time first. After that, no network connection is necessary.`);
}

function requireValue(argv, i, flag) {
  const value = argv[i + 1];
  if (value === undefined || value.startsWith("--")) {
    throw new Error(`${flag} requires a value`);
  }
  return value;
}

function parseArgs(argv) {
  const inputs = [];
  let bg = null;
  let outDir = null;
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === "--bg") {
      bg = requireValue(argv, i, "--bg");
      i++;
    } else if (arg === "--out") {
      outDir = requireValue(argv, i, "--out");
      i++;
    } else if (arg === "-h" || arg === "--help") {
      return { help: true };
    } else if (arg.startsWith("--")) {
      throw new Error(`unknown option: ${arg}`);
    } else {
      inputs.push(arg);
    }
  }
  return { inputs, bg, outDir };
}

function outputPathFor(inputPath, outDir) {
  // The default is a new subfolder next to each input, so a result never mixes with the originals.
  const dir = outDir ?? path.join(path.dirname(inputPath), "bgremover");
  const base = path.basename(inputPath, path.extname(inputPath));
  return path.join(dir, `${base}-no-bg.png`);
}

function computeOutputs(inputs, outDir) {
  const inputSet = new Set(inputs.map((p) => path.resolve(p)));
  const outputs = [];
  const seenBy = new Map();

  for (const input of inputs) {
    const outPath = outputPathFor(input, outDir);
    const resolved = path.resolve(outPath);

    if (inputSet.has(resolved)) {
      throw new Error(`refusing to run: output for ${input} would overwrite an input file (${outPath})`);
    }
    if (seenBy.has(resolved)) {
      throw new Error(
        `refusing to run: ${seenBy.get(resolved)} and ${input} would both write to ${outPath}`,
      );
    }
    seenBy.set(resolved, input);
    outputs.push(outPath);
  }

  return outputs;
}

async function main() {
  let parsed;
  try {
    parsed = parseArgs(process.argv.slice(2));
  } catch (err) {
    console.error(err.message);
    printUsage();
    process.exitCode = 1;
    return;
  }

  const { inputs, bg, outDir, help } = parsed;

  if (help || inputs.length === 0) {
    printUsage();
    process.exitCode = help ? 0 : 1;
    return;
  }

  const bgColor = normalizeColor(bg);

  let outputs;
  try {
    outputs = computeOutputs(inputs, outDir);
  } catch (err) {
    console.error(err.message);
    process.exitCode = 1;
    return;
  }

  if (outDir) {
    await withTimeout(mkdir(outDir, { recursive: true }), MKDIR_TIMEOUT_MS, `creating ${outDir}`);
  }

  try {
    await requireModel();
    await loadModel();
  } catch (err) {
    console.error(`failed to load model: ${err.message}`);
    // process.exit: a timed-out load may still be running in the background.
    process.exit(1);
  }

  let failures = 0;
  for (let i = 0; i < inputs.length; i++) {
    const input = inputs[i];
    const outPath = outputs[i];
    const start = performance.now();
    try {
      const { mtimeMs, birthtimeMs } = await stat(input);
      const { png, taken } = await removeBackground(await readFile(input), bgColor);
      await mkdir(path.dirname(outPath), { recursive: true });
      await writeFile(outPath, png);
      await setDates(outPath, taken ?? mtimeMs, taken ?? birthtimeMs);
      const seconds = ((performance.now() - start) / 1000).toFixed(1);
      console.log(`${input} -> ${outPath} (${seconds}s)`);
    } catch (err) {
      failures++;
      console.error(`${input}: failed (${err.message})`);
    }
  }

  // process.exit: a timed-out per-image call may still be running in the background.
  process.exit(failures > 0 ? 1 : 0);
}

main().catch((err) => {
  console.error(`unexpected error: ${err.message}`);
  process.exit(1);
});
