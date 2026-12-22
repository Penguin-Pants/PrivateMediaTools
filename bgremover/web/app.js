const MAX_FILE_BYTES = 50 * 1024 * 1024;
const IMAGE_LOAD_TIMEOUT_MS = 60_000;

const params = new URLSearchParams(location.search);
const bgParam = params.get("bg");
const srcParam = params.get("src");

const canvas = document.querySelector("#cv");
const ctx = canvas.getContext("2d");
const statusEl = document.querySelector("#status");
const downloadBtn = document.querySelector("#dl");
const saveBtn = document.querySelector("#save");
const dropzone = document.querySelector("#dropzone");
const fileInput = document.querySelector("#file-input");

let result = null; // { name, blob, date } of the cutout on screen

function baseName(nameOrUrl) {
  const last = nameOrUrl.split("/").pop().split("?")[0].split("#")[0];
  return last.replace(/\.[^.]+$/, "") || "image";
}

function setStatus(text) {
  statusEl.textContent = text;
  statusEl.className = text.startsWith("failed") ? "note danger" : "";
}

function setBusy(busy) {
  fileInput.disabled = busy;
  dropzone.classList.toggle("disabled", busy);
  downloadBtn.disabled = saveBtn.disabled = busy || !result;
}

// source: a File, or the address of an image.
async function process(source, name) {
  if (source.size > MAX_FILE_BYTES) {
    setStatus(`failed: file too large (max ${MAX_FILE_BYTES / (1024 * 1024)}MB)`);
    return;
  }
  result = null;
  setBusy(true);
  try {
    let image = source;
    if (typeof source === "string") {
      const response = await fetch(source, { signal: AbortSignal.timeout(IMAGE_LOAD_TIMEOUT_MS) });
      if (!response.ok) throw new Error(`could not load the image (HTTP ${response.status})`);
      image = await response.blob();
    }
    setStatus("processing…");
    const start = performance.now();
    const response = await fetch(`/cutout${bgParam ? `?bg=${encodeURIComponent(bgParam)}` : ""}`, { method: "POST", body: image }).catch(() => {
      throw new Error("BGremover is not running. Start it again, then retry");
    });
    if (!response.ok) throw new Error(await response.text());
    const blob = await response.blob();
    showCutout(await createImageBitmap(blob), (performance.now() - start) / 1000);
    result = { name, blob, date: response.headers.get("X-Date-Taken") || source.lastModified || Date.now() };
  } catch (err) {
    setStatus(`failed: ${err.message}`);
  }
  setBusy(false);
}

function showCutout(cutout, seconds) {
  const { width, height } = cutout;
  canvas.width = width;
  canvas.height = height;
  canvas.classList.add("visible");
  ctx.drawImage(cutout, 0, 0);
  setStatus(`${width}x${height} · ${seconds.toFixed(1)}s`);
}

downloadBtn.addEventListener("click", () => {
  const link = document.createElement("a");
  link.download = `${result.name}-no-bg.png`;
  link.href = URL.createObjectURL(result.blob);
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30_000);
});

saveBtn.addEventListener("click", async () => {
  const { name, blob, date } = result;
  setBusy(true);
  try {
    const response = await fetch(`/save?${new URLSearchParams({ name, date })}`, { method: "POST", body: blob });
    const text = await response.text();
    if (!response.ok) throw new Error(text);
    setStatus(`Saved: ${text}`);
  } catch (err) {
    setStatus(`failed: ${err.message}`);
  }
  setBusy(false);
});

dropzone.addEventListener("click", () => fileInput.click());
dropzone.addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    fileInput.click();
  }
});
fileInput.addEventListener("change", () => {
  const file = fileInput.files[0];
  if (file) process(file, baseName(file.name));
});

for (const evt of ["dragover", "dragleave", "drop"]) {
  dropzone.addEventListener(evt, (e) => e.preventDefault());
}
dropzone.addEventListener("dragover", () => dropzone.classList.add("dragover"));
dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
dropzone.addEventListener("drop", (e) => {
  dropzone.classList.remove("dragover");
  const file = e.dataTransfer.files[0];
  if (file) process(file, baseName(file.name));
});

if (srcParam) {
  setStatus("loading image…");
  process(srcParam, baseName(srcParam));
}
