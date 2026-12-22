import { env, pipeline } from "./vendor/transformers.min.js";
import { MODEL_ID } from "./shared.mjs";

const MODEL_LOAD_TIMEOUT_MS = 120_000;
const INFERENCE_TIMEOUT_MS = 60_000;

// Load everything from this folder. "npm run setup" puts the files there.
env.allowRemoteModels = false;
env.allowLocalModels = true;
// Use a path, not a full URL. The library does not find the processor file through an http: URL.
env.localModelPath = new URL("./models/", import.meta.url).pathname;
env.useBrowserCache = false;
env.useWasmCache = false;
// The library sets CDN addresses here. Keep its choice of build, but use the local copy.
const { wasmPaths } = env.backends.onnx.wasm;
for (const kind of ["mjs", "wasm"]) {
  wasmPaths[kind] = new URL(`./vendor/${wasmPaths[kind].split("/").pop()}`, import.meta.url).href;
}

let segmenterPromise = null;

function withTimeout(promise, ms, label) {
  return Promise.race([
    promise,
    new Promise((_, reject) => setTimeout(() => reject(new Error(`${label} timed out`)), ms)),
  ]);
}

function loadSegmenter() {
  if (!segmenterPromise) {
    segmenterPromise = withTimeout(createSegmenter(), MODEL_LOAD_TIMEOUT_MS, "loading model").catch((err) => {
      segmenterPromise = null;
      throw err;
    });
  }
  return segmenterPromise;
}

async function createSegmenter() {
  const progress_callback = (info) => {
    if (info.status === "progress") {
      postMessage({ type: "status", text: `loading model… ${Math.round(info.progress)}%` });
    }
  };

  if ("gpu" in navigator) {
    try {
      return await pipeline("background-removal", MODEL_ID, {
        device: "webgpu",
        dtype: "fp16",
        progress_callback,
      });
    } catch (err) {
      console.warn("WebGPU pipeline failed, falling back to WASM:", err);
    }
  }

  return pipeline("background-removal", MODEL_ID, {
    device: "wasm",
    dtype: "fp32",
    // WASM can use 4 GB at most. The memory arena reserves more than the model needs and goes over that limit.
    session_options: { enableCpuMemArena: false, enableMemPattern: false },
    progress_callback,
  });
}

self.onmessage = async (event) => {
  const { source } = event.data;
  try {
    postMessage({ type: "status", text: "loading model…" });
    const segmenter = await loadSegmenter();

    postMessage({ type: "status", text: "processing…" });
    const start = performance.now();
    const cutout = await withTimeout(segmenter(source), INFERENCE_TIMEOUT_MS, "processing");
    const seconds = (performance.now() - start) / 1000;

    const { data, width, height } = cutout;
    const buffer = data.buffer;
    postMessage({ type: "result", width, height, buffer, seconds }, [buffer]);
  } catch (err) {
    postMessage({ type: "error", message: err?.message ?? String(err) });
  }
};
