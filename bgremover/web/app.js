import { Repair } from "./repair.js";

const MAX_FILE_BYTES = 50 * 1024 * 1024;
const IMAGE_LOAD_TIMEOUT_MS = 60_000;

const params = new URLSearchParams(location.search);
const bgParam = params.get("bg");
const srcParam = params.get("src");

// The launcher gives its port and token. The link can lead to this computer only.
const LAUNCHER = /^(\d{1,5})\.([\w-]+)$/.exec(new URLSearchParams(location.search).get("launcher"));
if (LAUNCHER) for (const link of document.querySelectorAll(".back")) { link.href = `http://127.0.0.1:${LAUNCHER[1]}/#${LAUNCHER[2]}`; link.hidden = false; }

const canvas = document.querySelector("#cv");
const ctx = canvas.getContext("2d");
const statusEl = document.querySelector("#status");
const downloadBtn = document.querySelector("#dl");
const saveBtn = document.querySelector("#save");
const dropzone = document.querySelector("#dropzone");
const fileInput = document.querySelector("#file-input");
const fixBtn = document.querySelector("#fix");

const jobId = params.get("job");
const jobBox = document.querySelector("#job");
const jobLabel = document.querySelector("#job-name");
const jobFile = document.querySelector("#job-file");

const jobFiles = new Map(); // id -> { name, size, lastModified }
const NOT_RUNNING = "BGremover is not running. Start it again, then retry";
const repair = new Repair(canvas, () => { result.kept = false; });
let result = null; // { name, blob, image, date, item, file, kept } of the cutout on screen. image: the photo, or null for a photo of the job. item: its id in the job. file: name, size and date of the image. kept: saved or downloaded

function baseName(nameOrUrl) {
  const last = nameOrUrl.split("/").pop().split("?")[0].split("#")[0];
  return last.replace(/\.[^.]+$/, "") || "image";
}

function setStatus(text) {
  statusEl.textContent = text;
  statusEl.className = text.startsWith("failed") ? "note danger" : "";
}

function setBusy(busy) {
  fileInput.disabled = jobFile.disabled = busy;
  dropzone.classList.toggle("disabled", busy);
  downloadBtn.disabled = saveBtn.disabled = busy || !result;
  // With a filled background, the image has no transparent parts to repair.
  fixBtn.disabled = busy || !result || Boolean(bgParam);
  repair.setBusy(busy);
}

// source: a File, the address of an image, or a photo of the job.
async function process(source, name, item) {
  if (source.size > MAX_FILE_BYTES) {
    setStatus(`failed: file too large (max ${MAX_FILE_BYTES / (1024 * 1024)}MB)`);
    return;
  }
  result = null;
  repair.close();
  setBusy(true);
  try {
    let image = source;
    if (typeof source === "string") {
      const response = await fetch(source, { signal: AbortSignal.timeout(IMAGE_LOAD_TIMEOUT_MS) });
      if (!response.ok) throw new Error(`could not load the image (HTTP ${response.status})`);
      image = await response.blob();
    }
    // A copy in memory, because an edge repair needs the photo again and the file can move or change.
    if (!item) image = new Blob([await image.arrayBuffer()]);
    setStatus("processing…");
    const start = performance.now();
    const query = new URLSearchParams({ ...(bgParam && { bg: bgParam }), ...(item && { job: jobId, item }) });
    const response = await fetch(`/cutout?${query}`, { method: "POST", body: item ? null : image }).catch(() => {
      throw new Error(NOT_RUNNING);
    });
    if (!response.ok) throw new Error(await response.text());
    const blob = await response.blob();
    showCutout(await createImageBitmap(blob), (performance.now() - start) / 1000);
    const file = source instanceof File ? { name: source.name, size: source.size, modified: source.lastModified } : null;
    result = { name, blob, image: item ? null : image, item, file, date: response.headers.get("X-Date-Taken") || source.lastModified || Date.now() };
  } catch (err) {
    setStatus(`failed: ${err.message}`);
  }
  setBusy(false);
}

function showCutout(cutout, seconds) {
  const { width, height } = cutout;
  canvas.width = width;
  canvas.height = height;
  document.querySelector("#stage").classList.add("visible");
  ctx.drawImage(cutout, 0, 0);
  setStatus(`${width}x${height} · ${seconds.toFixed(1)}s`);
}

async function post(address, body) {
  const response = await fetch(address, { method: "POST", body }).catch(() => {
    throw new Error(NOT_RUNNING);
  });
  if (!response.ok) throw new Error(await response.text());
  return response.blob();
}

const jobQuery = () => (result.item ? { job: jobId, item: result.item } : {});

// Returns the PNG file with the repairs.
async function finishedCutout() {
  if (!repair.changed) return result.blob;
  if (repair.finished) return repair.finished;
  const status = statusEl.textContent;
  setStatus("processing…");
  const mask = await repair.mask();
  repair.finished = await post(
    `/repair?${new URLSearchParams({ mask: mask.size, cutout: result.blob.size, ...jobQuery() })}`,
    new Blob([mask, result.blob, ...(result.image ? [result.image] : [])]),
  );
  setStatus(status);
  return repair.finished;
}

fixBtn.addEventListener("click", async () => {
  if (repair.active) {
    repair.show(false);
    return;
  }
  setBusy(true);
  try {
    if (!repair.loaded) await repair.open(result.blob, await post(`/photo?${new URLSearchParams(jobQuery())}`, result.image));
    repair.show(true);
  } catch (err) {
    setStatus(`failed: ${err.message}`);
  }
  setBusy(false);
});

downloadBtn.addEventListener("click", async () => {
  setBusy(true);
  try {
    const link = document.createElement("a");
    link.download = `${result.name}-no-bg.png`;
    link.href = URL.createObjectURL(await finishedCutout());
    link.click();
    result.kept = true;
    setTimeout(() => URL.revokeObjectURL(link.href), 30_000);
  } catch (err) {
    setStatus(`failed: ${err.message}`);
  }
  setBusy(false);
});

// The server saves in the new folder "bgremover" of the folder that holds the image. A web page cannot see that
// folder, so the server opens a folder window on this computer at the first save. The page never sends a path.
const fileQuery = (file) => (file ? { from: file.name, size: file.size, modified: file.modified } : {});

async function folderRequest(action, file) {
  const response = await fetch(`/api/folder${action}?${new URLSearchParams(fileQuery(file))}`, { method: "POST" }).catch(() => {
    throw new Error(NOT_RUNNING);
  });
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

// Returns true if the folder is known. Otherwise the status line says why not.
async function ensureFolder(file) {
  if ((await folderRequest("", file)).folder) return true;
  setStatus(`Waiting for the folder window. Choose the folder that holds ${file?.name ?? "the image"}. If you do not see the window, press Alt+Tab.`);
  const { folder, reason } = await folderRequest("/choose", file);
  if (folder) return true;
  setStatus(reason === "wrong"
    ? `That folder does not hold ${file?.name ?? "the image"}. Choose the folder that holds the image. Nothing was saved.`
    : "No folder chosen. Nothing was saved.");
  return false;
}

saveBtn.addEventListener("click", async () => {
  const { name, date, item, file } = result;
  setBusy(true);
  try {
    if (!item && !(await ensureFolder(file))) {
      setBusy(false);
      return;
    }
    const blob = await finishedCutout();
    const response = await fetch(`/save?${new URLSearchParams({ name, date, ...fileQuery(file), ...(item && { job: jobId, item }) })}`, { method: "POST", body: blob });
    const text = await response.text();
    if (!response.ok) throw new Error(text);
    result.kept = true;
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
  fileInput.value = ""; // so that the user can choose the same file again
  if (file) start(file);
});

// Handwork is lost when another image opens, so ask first.
const mayLeave = () => !repair.changed || !result || result.kept || confirm("You did not save your edge repairs. Open the other image and lose them?");

function start(file) {
  if (!mayLeave()) return;
  jobFile.value = ""; // this file is not in the job
  process(file, baseName(file.name));
}

async function openJob() {
  jobBox.hidden = false;
  jobLabel.textContent = "Job";
  try {
    const response = await fetch(`/api/job/files?job=${encodeURIComponent(jobId)}`, { method: "POST" });
    if (!response.ok) throw new Error(await response.text());
    const { name, items } = await response.json();
    jobLabel.textContent = `Photo from the job ${name}`;
    jobFile.replaceChildren(new Option("Choose a photo", ""));
    for (const { id, name, size, modified, missing } of items) {
      const option = new Option(missing ? `${name} (file not found)` : name, id);
      option.disabled = missing;
      jobFile.append(option);
      if (!missing) jobFiles.set(id, { name, size, lastModified: modified });
    }
  } catch (err) {
    jobFile.disabled = true;
    setStatus(`failed: ${err.message}`);
  }
}

jobFile.addEventListener("change", () => {
  if (!mayLeave()) {
    jobFile.value = result.item ?? "";
    return;
  }
  const file = jobFiles.get(jobFile.value);
  if (file) process(file, baseName(file.name), jobFile.value);
});

addEventListener("beforeunload", (e) => {
  if (result && !result.kept) e.preventDefault();
});

for (const evt of ["dragover", "dragleave", "drop"]) {
  dropzone.addEventListener(evt, (e) => e.preventDefault());
}
dropzone.addEventListener("dragover", () => dropzone.classList.add("dragover"));
dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
dropzone.addEventListener("drop", (e) => {
  dropzone.classList.remove("dragover");
  const file = e.dataTransfer.files[0];
  if (file) start(file);
});

if (jobId) openJob();
else {
  const note = document.querySelector("#folder-note");
  note.textContent = "Save puts the cutout in the new folder bgremover, next to the image. BGremover asks for the folder of the image at the first save.";
  folderRequest("").then(({ fixed }) => {
    if (fixed) note.textContent = `Save puts the cutout in ${fixed}.`;
  }, () => {});
}
if (srcParam) {
  setStatus("loading image…");
  process(srcParam, baseName(srcParam));
}
