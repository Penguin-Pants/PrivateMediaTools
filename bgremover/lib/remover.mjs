// Background removal for the CLI and the browser app. Uses only the model files that "npm run setup" installed.

import { env, pipeline, RawImage } from "@huggingface/transformers";
import { access } from "node:fs/promises";
import path from "node:path";
import sharp from "sharp";
import { copyMetadata } from "./metadata.mjs";
import { MODEL_FILES, MODEL_ID, MODELS_DIR } from "./model.mjs";

const MODEL_LOAD_TIMEOUT_MS = 120_000;
const INFERENCE_TIMEOUT_MS = 60_000;

env.allowRemoteModels = false;
env.localModelPath = MODELS_DIR;

let segmenterPromise = null;

export function withTimeout(promise, ms, label) {
  let timer;
  return Promise.race([
    promise,
    new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(`${label} timed out`)), ms);
    }),
  ]).finally(() => clearTimeout(timer));
}

export async function requireModel() {
  try {
    await Promise.all(MODEL_FILES.map(({ file }) => access(path.join(MODELS_DIR, MODEL_ID, file))));
  } catch {
    throw new Error("the model is not installed. Run: npm run setup");
  }
}

export function loadModel() {
  segmenterPromise ??= withTimeout(
    pipeline("background-removal", MODEL_ID, {
      device: "cpu",
      dtype: "fp32",
      // Gives the memory back after each photo. With the arena, the local server keeps several GB, and more after the second photo.
      session_options: { enableCpuMemArena: false },
    }),
    MODEL_LOAD_TIMEOUT_MS,
    "loading model",
  ).catch((err) => {
    segmenterPromise = null;
    throw err;
  });
  return segmenterPromise;
}

// source: the bytes of an image file. background: a color, or null for transparent.
// Returns the PNG file with the metadata of the source, and the time when the photo was taken in ms or null.
export async function removeBackground(source, background) {
  const segmenter = await loadModel();
  // Phones store the rotation of a photo in its metadata. Apply it to the pixels, because the output is stored upright.
  const { data, info } = await sharp(source).autoOrient().toColorspace("srgb").removeAlpha().raw().toBuffer({ resolveWithObject: true });
  const image = new RawImage(new Uint8ClampedArray(data), info.width, info.height, info.channels);
  const cutout = (await withTimeout(segmenter(image), INFERENCE_TIMEOUT_MS, "processing")).toSharp();
  const png = await (background ? cutout.flatten({ background }) : cutout).png().toBuffer();
  return copyMetadata(source, png);
}
