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

const jobId = params.get("job");
const jobBox = document.querySelector("#job");
const jobLabel = document.querySelector("#job-name");
const jobFile = document.querySelector("#job-file");

const folderRow = document.querySelector("#folder-row");
const folderLabel = document.querySelector("#folder-label");
const folderChange = document.querySelector("#folder-change");

const jobFiles = new Map(); // id -> { name, size, lastModified }
let result = null; // { name, blob, date, item } of the cutout on screen. item: the id of a photo in the job

function baseName(nameOrUrl) {
  const last = nameOrUrl.split("/").pop().split("?")[0].split("#")[0];
  return last.replace(/\.[^.]+$/, "") || "image";
}

function setStatus(text) {
  statusEl.textContent = text;
  statusEl.className = text.startsWith("failed") ? "note danger" : "";
}

function setBusy(busy) {
  fileInput.disabled = jobFile.disabled = folderChange.disabled = busy;
  dropzone.classList.toggle("disabled", busy);
  downloadBtn.disabled = saveBtn.disabled = busy || !result;
}

// source: a File, the address of an image, or a photo of the job.
async function process(source, name, item) {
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
    const query = new URLSearchParams({ ...(bgParam && { bg: bgParam }), ...(item && { job: jobId, item }) });
    const response = await fetch(`/cutout?${query}`, { method: "POST", body: item ? null : image }).catch(() => {
      throw new Error("BGremover is not running. Start it again, then retry");
    });
    if (!response.ok) throw new Error(await response.text());
    const blob = await response.blob();
    showCutout(await createImageBitmap(blob), (performance.now() - start) / 1000);
    result = { name, blob, item, date: response.headers.get("X-Date-Taken") || source.lastModified || Date.now() };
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

// The server opens a folder window on this computer. The page never sends a path.
function showFolder(folder) {
  folderLabel.textContent = folder ? `Save folder: ${folder}` : "Save folder: not chosen yet. BGremover asks at the first save.";
}

async function folderRequest(action) {
  const response = await fetch(`/api/folder${action}`, { method: "POST" }).catch(() => {
    throw new Error("BGremover is not running. Start it again, then retry");
  });
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

// Returns the folder, or null if the user closed the folder window.
async function chooseFolder() {
  const { folder } = await folderRequest("/choose");
  if (folder) showFolder(folder);
  return folder;
}

folderChange.addEventListener("click", async () => {
  setBusy(true);
  try {
    await chooseFolder();
  } catch (err) {
    setStatus(`failed: ${err.message}`);
  }
  setBusy(false);
});

saveBtn.addEventListener("click", async () => {
  const { name, blob, date, item } = result;
  setBusy(true);
  try {
    if (!item && !(await folderRequest("")).folder && !(await chooseFolder())) {
      setStatus("No folder chosen. Nothing was saved.");
      setBusy(false);
      return;
    }
    const response = await fetch(`/save?${new URLSearchParams({ name, date, ...(item && { job: jobId, item }) })}`, { method: "POST", body: blob });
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
  if (file) start(file);
});

function start(file) {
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
  const file = jobFiles.get(jobFile.value);
  if (file) process(file, baseName(file.name), jobFile.value);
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
  // A photo of a job saves in the job. Other images save in the folder that the user chooses.
  folderRow.hidden = false;
  folderRequest("").then(({ folder, fixed }) => {
    showFolder(folder);
    folderChange.hidden = fixed;
  }, () => showFolder(null));
}
if (srcParam) {
  setStatus("loading image…");
  process(srcParam, baseName(srcParam));
}
