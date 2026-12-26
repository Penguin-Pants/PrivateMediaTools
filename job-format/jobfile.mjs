// Read and change a job folder. See docs/job-format.md.
//
// The source is job-format/jobfile.mjs. Each tool has an exact copy, because each tool must work alone.
// Change the source, then run: python3 scripts/sync-design.py
import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdir, open, readdir, readFile, realpath, rename, rm, stat, writeFile } from 'node:fs/promises';
import { basename, isAbsolute, join, parse, relative, sep } from 'node:path';
import { setTimeout as wait } from 'node:timers/promises';

const FORMAT = 'private-media-tools-job';
const VERSION = 1;
const WORK = ['edited', 'covered']; // tools write in these folders only
const LOCK_STALE = 30_000;
const LOCK_WAIT = 40_000;
const random = (bytes) => randomBytes(bytes).toString('hex');

// A problem with a message for the user.
export class JobError extends Error {}

// Rename over the target. On Windows this fails while another program reads the target.
async function replace(source, target) {
  const deadline = Date.now() + 2000;
  for (;;) {
    try {
      return await rename(source, target);
    } catch (error) {
      if (!['EPERM', 'EACCES', 'EBUSY'].includes(error.code) || Date.now() > deadline) throw error;
      await wait(50);
    }
  }
}

export async function readJob(folder) {
  let text;
  try {
    text = await readFile(join(folder, 'job.json'), 'utf8');
  } catch {
    throw new JobError('The job file could not be read.');
  }
  let job;
  try {
    job = JSON.parse(text);
  } catch {
    job = null;
  }
  if (job?.format !== FORMAT || !Number.isInteger(job.version) || !Array.isArray(job.items)) {
    throw new JobError('The job file is damaged.');
  }
  if (job.version > VERSION) throw new JobError('A newer version of Private Media Tools made this job. Update the tools.');
  return job;
}

// Holds job.lock during work(check). check fails if another program took the lock.
// Node has no built-in Windows byte-range lock. Hold the same byte as
// msvcrt.locking in Python. EOF releases it even when the parent exits.
const guardScript = `
$ErrorActionPreference = 'Stop'
$file = [IO.File]::Open($env:PMT_GUARD, 'OpenOrCreate', 'ReadWrite', 'ReadWrite')
try {
  $clock = [Diagnostics.Stopwatch]::StartNew()
  while ($true) {
    try { $file.Lock(0, 1); break }
    catch [IO.IOException] {
      if ($clock.ElapsedMilliseconds -ge ${LOCK_WAIT}) { throw }
      Start-Sleep -Milliseconds 50
    }
  }
  [Console]::WriteLine('ready')
  [Console]::Out.Flush()
  [void][Console]::ReadLine()
} finally { $file.Dispose() }
`;

async function locked(folder, work) {
  if (process.platform !== 'win32') return tokenLock(folder, work);
  const exe = join(process.env.SystemRoot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
  const guard = spawn(exe, ['-NoProfile', '-NonInteractive', '-Command', guardScript], {
    windowsHide: true, env: { ...process.env, PMT_GUARD: join(folder, '.job.guard') },
    stdio: ['pipe', 'pipe', 'ignore'],
  });
  const closed = new Promise(resolve => guard.once('close', resolve));
  const failure = () => new JobError('Cannot lock this job. Close other tools and try again.');
  guard.stdin.on('error', () => {}); // exit is checked before the commit
  try {
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => { guard.kill(); reject(failure()); }, LOCK_WAIT + 10000);
      const fail = () => { clearTimeout(timer); reject(failure()); };
      guard.once('error', fail);
      guard.once('exit', fail);
      let output = '';
      guard.stdout.on('data', chunk => {
        output += chunk;
        if (output.includes('ready')) { clearTimeout(timer); resolve(); }
      });
    });
    return await tokenLock(folder, check => work(async () => {
      await check();
      if (guard.exitCode !== null || guard.signalCode !== null) throw failure();
    }));
  } finally {
    guard.stdin.end();
    await closed;
  }
}

async function tokenLock(folder, work) {
  const path = join(folder, 'job.lock');
  const owner = random(16);
  const deadline = Date.now() + LOCK_WAIT;
  for (;;) {
    try {
      await writeFile(path, owner, { flag: 'wx' });
      break;
    } catch (error) {
      // Windows: EPERM during a delete
      if (!['EEXIST', 'EPERM', 'EACCES', 'EBUSY'].includes(error.code)) throw error;
      if (Date.now() > deadline) throw new JobError('Another tool is changing this job. Try again.');
      const info = await stat(path).catch(() => null);
      if (info && Date.now() - info.mtimeMs > LOCK_STALE) await rm(path, { force: true }).catch(() => {});
      else await wait(50);
    }
  }
  const owned = async () => (await readFile(path, 'utf8').catch(() => '')) === owner;
  try {
    return await work(async () => {
      if (!await owned()) throw new JobError('Another tool changed this job. Try again.');
    });
  } finally {
    if (await owned()) await rm(path, { force: true }).catch(() => {});
  }
}

// Reads job.json, calls change(job) and writes the result, safe against other tools.
// done(job) runs after the write and failed() after an error. Both run while the lock is held.
export function updateJob(folder, change, done = () => {}, failed = () => {}) {
  return locked(folder, async (check) => {
    const temp = join(folder, '.job.json-' + random(6));
    let job;
    try {
      job = await readJob(folder);
      await change(job);
      const file = await open(temp, 'wx');
      try {
        await file.writeFile(JSON.stringify(job, null, 1));
        await file.sync();
      } finally {
        await file.close();
      }
      await check();
      await replace(temp, join(folder, 'job.json'));
    } catch (error) {
      await rm(temp, { force: true }).catch(() => {});
      await failed();
      throw error;
    }
    await done(job);
    return job;
  });
}

// Returns the job if tools can use it.
export async function openReady(folder) {
  const job = await readJob(folder);
  if (job.state !== 'ready') throw new JobError('The import of this job did not finish. Create the job again.');
  return job;
}

// Returns the items that the user did not reject.
export function jobItems(job, kind) {
  return job.items.filter((item) => item?.id && (item.selected ?? true) && (!kind || item.kind === kind));
}

// Returns the full path of a file that job.json names. It must be inside the job folder.
export async function resolveFile(folder, file) {
  if (typeof file === 'string' && file && !/[\\:\0]/.test(file) && !isAbsolute(file)) {
    const root = await realpath(folder);
    const plain = join(root, file);
    const path = await realpath(plain).catch(() => plain);
    const inside = relative(root, path);
    if (inside && inside !== '..' && !inside.startsWith('..' + sep) && !isAbsolute(inside)) return path;
  }
  throw new JobError('The job file names a file outside the job folder.');
}

// Returns edited/ or covered/. A link to another folder, such as originals/, is refused.
async function workFolder(folder, area) {
  const path = join(folder, area);
  await mkdir(path).catch((error) => { if (error.code !== 'EEXIST') throw error; });
  const same = (a, b) => (process.platform === 'win32' ? a.toLowerCase() === b.toLowerCase() : a === b);
  if (!same(await realpath(path).catch(() => ''), join(await realpath(folder), area))) {
    throw new JobError('The ' + area + ' folder of this job is a link to another folder. Replace it with a regular folder.');
  }
  return path;
}

// Returns a new name for unfinished output. Give the finished file to one of the save functions.
export async function temporaryFile(folder, area, ext) {
  if (!WORK.includes(area)) throw new Error(area);
  return join(await workFolder(folder, area), '.partial-' + random(8) + ext);
}

// The files in edited/ and covered/ that the item uses.
function filesOf(item) {
  const named = [item?.current, item?.covered, item?.corrected?.from, item?.corrected?.to];
  return named.filter((file) => typeof file === 'string' && /^(edited|covered)\/(?!\.\.?$)[^/\\:\0]+$/.test(file));
}

const escaped = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

// Calls change(job, item, file) in one locked step. See change_item in jobfile.py for the parameters.
async function changeItem(folder, id, current, change, { temp, area, name, own }) {
  let before = [];
  let made;
  let kept; // the earlier output, until job.json is written
  let item;
  const step = async (value) => {
    for (const work of WORK) await workFolder(folder, work);
    item = jobItems(value).find((entry) => entry.id === id);
    if (!item || (current !== null && item.current !== current)) {
      throw new JobError('Another tool changed this file. Open it again from the job.');
    }
    before = filesOf(item);
    const others = value.items.filter((entry) => entry !== item).flatMap(filesOf);
    const { name: stem, ext } = parse(name);
    const again = own && new RegExp('^' + escaped(area + '/' + stem) + '( \\(\\d+\\))?' + escaped(ext) + '$', 'i').test(own);
    let file;
    if (again && !others.includes(own)) {
      file = own;
      const aside = join(folder, area, '.old-' + random(8) + ext);
      await replace(join(folder, file), aside).then(() => { kept = aside; }, (error) => { if (error.code !== 'ENOENT') throw error; });
      await rename(temp, join(folder, file));
      made = join(folder, file);
    } else {
      const named = [...others, ...before].filter((entry) => entry.startsWith(area + '/')).map((entry) => basename(entry));
      const used = new Set([...await readdir(join(folder, area)), ...named].map((entry) => entry.toLowerCase()));
      let free = name;
      for (let number = 2; used.has(free.toLowerCase()); number += 1) free = stem + ' (' + number + ')' + ext;
      file = area + '/' + free;
      made = join(folder, area, free);
      await rename(temp, made);
    }
    change(value, item, file);
  };
  const undo = async () => {
    if (kept) await replace(kept, join(folder, own));
    else if (made) await rm(made, { force: true }).catch(() => {});
  };
  const clean = async (job) => {
    const used = new Set(job.items.flatMap(filesOf));
    const unused = before.filter((entry) => !used.has(entry)).map((entry) => join(folder, entry));
    for (const path of kept ? [kept, ...unused] : unused) await rm(path, { force: true }).catch(() => {});
  };
  // Another tool can use the same names as soon as the lock is free, so both run before that.
  await updateJob(folder, step, clean, undo);
}

// The file that a correction starts from. A second correction starts from the same file as the first one.
export function correctionSource(item) {
  const { from, to } = item.corrected ?? {};
  return typeof from === 'string' && to === item.current ? from : item.current;
}

const correction = (from, to, resized) => ({ from, to, ...(resized && { resized: true }) });

// Moves a corrected file to edited/ and makes it the current file of the item.
// keepBoxes: the picture has the same size and rotation as the file that the correction started from.
export async function saveCorrected(folder, id, current, temp, name, keepBoxes = false) {
  const found = jobItems(await readJob(folder)).find((item) => item.id === id);
  let result;
  await changeItem(folder, id, current, (job, item, file) => {
    const from = correctionSource(item);
    // The boxes belong to the current file. After a smaller output, that is not the size of the input.
    const { to, resized } = item.corrected ?? {};
    if (!keepBoxes || (resized && to === item.current)) item.boxes = null;
    Object.assign(item, { current: file, covered: null, status: 'new', corrected: correction(from, file, !keepBoxes) });
    result = item;
  }, { temp, area: 'edited', name, own: found?.corrected?.to });
  return result;
}

// Moves a new file, such as a cutout, to edited/ and adds an item for it.
// corrected: { resized } if the file is another correction of the item. A later correction then starts from the same input.
export async function saveNewItem(folder, id, temp, name, kind, corrected = null) {
  const made = { id: random(6), kind, original: null, made_from: id, current: null, covered: null, selected: true, status: 'new', boxes: null };
  await changeItem(folder, id, null, (job, item, file) => {
    made.current = file;
    if (corrected) made.corrected = correction(correctionSource(item), file, corrected.resized);
    job.items.push(made);
  }, { temp, area: 'edited', name });
  return made;
}

// A running server keeps the jobs that the launcher opened. The page knows a job by its id, never by its path.
export class OpenJobs {
  #folders = new Map();

  async open(folder) {
    if (typeof folder !== 'string' || !isAbsolute(folder)) throw new JobError('The job folder is not valid.');
    await openReady(folder);
    const path = await realpath(folder);
    for (const [id, known] of this.#folders) if (known === path) return id;
    const id = random(8);
    this.#folders.set(id, path);
    return id;
  }

  folder(id) {
    const folder = this.#folders.get(id);
    if (!folder) throw new JobError('This job is not open. Open the tool from the launcher again.');
    return folder;
  }

  // Name and files of a job for the page. source: the function that picks the file of an item.
  async list(id, kind, source = (item) => item.current) {
    const folder = this.folder(id);
    const job = await openReady(folder);
    const items = [];
    for (const item of jobItems(job, kind)) {
      const file = source(item);
      const info = await resolveFile(folder, file).then(stat).catch(() => null);
      if (info?.isFile()) items.push({ id: item.id, name: basename(file), current: item.current, status: item.status, size: info.size, modified: info.mtimeMs });
      else items.push({ id: item.id, name: String(file ?? '').split('/').pop(), missing: true });
    }
    return { name: basename(folder), items };
  }

  // The item, its folder and the full path of its file.
  async item(id, itemId, source = (item) => item.current) {
    const folder = this.folder(id);
    const item = jobItems(await openReady(folder)).find((entry) => entry.id === itemId);
    if (!item) throw new JobError('This file is not in the job.');
    return { folder, item, path: await resolveFile(folder, source(item)) };
  }
}
