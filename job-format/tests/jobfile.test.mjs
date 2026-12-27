import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import fs from 'node:fs/promises';
import { mkdir, mkdtemp, readdir, readFile, rm, symlink, utimes, writeFile } from 'node:fs/promises';
import { syncBuiltinESMExports } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { beforeEach, afterEach, test } from 'node:test';
import { correctionSource, JobError, OpenJobs, readJob, resolveFile, saveCorrected, saveNewItem, temporaryFile, updateJob } from '../jobfile.mjs';

let folder;
const item = (id, extra = {}) => ({ id, kind: 'photo', original: { file: `originals/${id}.jpg` }, made_from: null,
  current: `originals/${id}.jpg`, covered: null, selected: true, status: 'new', boxes: [], ...extra });
const write = (items, extra) => writeFile(join(folder, 'job.json'),
  JSON.stringify({ format: 'private-media-tools-job', version: 1, name: 'Party', state: 'ready', later: { x: 1 }, items, ...extra }));
const names = (area) => readdir(join(folder, area));
const get = async (id) => (await readJob(folder)).items.find((entry) => entry.id === id);
async function output(data = 'output') {
  const path = await temporaryFile(folder, 'edited', '.jpg');
  await writeFile(path, data);
  return path;
}

beforeEach(async () => {
  folder = await mkdtemp(join(tmpdir(), 'job-'));
  for (const name of ['originals', 'edited', 'covered']) await mkdir(join(folder, name));
  for (const id of ['a', 'b']) await writeFile(join(folder, `originals/${id}.jpg`), 'original');
  await write([item('a'), item('b')]);
});
afterEach(() => rm(folder, { recursive: true, force: true }));

test('a correction becomes the current file and removes the old covered copy', async () => {
  await writeFile(join(folder, 'covered/a.jpg'), 'covered');
  await write([item('a', { covered: 'covered/a.jpg', status: 'covered' }), item('b')]);
  await saveCorrected(folder, 'a', 'originals/a.jpg', await output(), 'a_natural.jpg');
  const saved = await get('a');
  assert.deepEqual([saved.current, saved.covered, saved.status, saved.boxes], ['edited/a_natural.jpg', null, 'new', null]);
  assert.deepEqual(await names('covered'), []);
  assert.deepEqual((await readJob(folder)).later, { x: 1 });
  assert.deepEqual(await get('b'), item('b'));
});

test('a second correction starts from the first input and leaves one file', async () => {
  await saveCorrected(folder, 'a', 'originals/a.jpg', await output('1'), 'a_natural.jpg', true);
  assert.deepEqual((await get('a')).boxes, []);
  assert.equal(correctionSource(await get('a')), 'originals/a.jpg');
  await saveCorrected(folder, 'a', 'edited/a_natural.jpg', await output('2'), 'a_natural.jpg');
  assert.deepEqual(await names('edited'), ['a_natural (2).jpg']);
  await saveCorrected(folder, 'a', 'edited/a_natural (2).jpg', await output('3'), 'a_strong.jpg');
  assert.deepEqual(await names('edited'), ['a_strong.jpg']);
  assert.equal(await readFile(join(folder, 'edited/a_strong.jpg'), 'utf8'), '3');
  assert.equal(correctionSource(await get('a')), 'originals/a.jpg');
  // Another tool changed the file after the correction: the next correction starts from that file.
  await updateJob(folder, (job) => { job.items[0].current = 'edited/trim.jpg'; });
  assert.equal(correctionSource(await get('a')), 'edited/trim.jpg');
});

test('a second version of a correction keeps the first input', async () => {
  await saveCorrected(folder, 'a', 'originals/a.jpg', await output(), 'a_natural.jpg');
  const made = await saveNewItem(folder, 'a', await output(), 'a_balanced.jpg', 'photo', { resized: false });
  assert.equal(correctionSource(await get(made.id)), 'originals/a.jpg');
  await saveCorrected(folder, made.id, 'edited/a_balanced.jpg', await output(), 'a_strong.jpg');
  assert.deepEqual((await names('edited')).sort(), ['a_natural.jpg', 'a_strong.jpg']);
  assert.equal('corrected' in await saveNewItem(folder, 'a', await output(), 'cutout.jpg', 'photo'), false);
});

test('boxes stay only while the picture keeps its size', async () => {
  const boxes = [{ x: 1, y: 1, w: 9, h: 9, n: 8, shape: 'rect' }];
  const draw = (id) => updateJob(folder, (job) => { job.items.find((entry) => entry.id === id).boxes = boxes; });
  const correct = async (id, sameSize) => {
    await saveCorrected(folder, id, (await get(id)).current, await output(), 'a_natural.jpg', sameSize);
    return (await get(id)).boxes;
  };
  await draw('a');
  assert.deepEqual(await correct('a', true), boxes);
  assert.deepEqual(await correct('a', true), boxes);
  assert.equal(await correct('a', false), null);
  await draw('a'); // on the small picture. The next correction starts from the full size.
  assert.equal(await correct('a', true), null);
  await draw('a');
  assert.deepEqual(await correct('a', true), boxes);
  const small = await saveNewItem(folder, 'a', await output(), 'a_small.jpg', 'photo', { resized: true });
  await draw(small.id);
  assert.equal(await correct(small.id, true), null);
});

test('new items at the same time get different names', async () => {
  await Promise.all(Array.from({ length: 12 }, async () => saveNewItem(folder, 'a', await output(), 'A.png', 'photo')));
  const { items } = await readJob(folder);
  assert.equal(items.length, 14);
  assert.equal(new Set(items.map((entry) => entry.current.toLowerCase())).size, 14);
  assert.ok(items.slice(2).every((entry) => entry.made_from === 'a' && entry.status === 'new'));
});

test('a changed or rejected file is refused and nothing is saved', async () => {
  await assert.rejects(saveCorrected(folder, 'a', 'edited/old.jpg', await output(), 'a.jpg'), JobError);
  await write([item('a', { selected: false })]);
  await assert.rejects(saveCorrected(folder, 'a', 'originals/a.jpg', await output(), 'a.jpg'), JobError);
  assert.ok((await names('edited')).every((name) => name.startsWith('.partial-')));
});

test('an old lock is removed and a new one waits', async () => {
  const lock = join(folder, 'job.lock');
  await writeFile(lock, 'stopped');
  await utimes(lock, 1, 1);
  await updateJob(folder, (job) => { job.name = 'Changed'; });
  assert.equal((await readJob(folder)).name, 'Changed');
  await writeFile(lock, 'busy');
  setTimeout(() => rm(lock), 200);
  const start = Date.now();
  await updateJob(folder, () => {});
  assert.ok(Date.now() - start >= 150);
});

test('paths stay in the job', async () => {
  for (const bad of ['../x', '/etc/passwd', 'C:/x', 'originals\\a.jpg', '', null, '.', 'a/../../x']) {
    await assert.rejects(resolveFile(folder, bad), JobError, String(bad));
  }
  await write([item('a', { covered: 'covered/../originals/b.jpg' }), item('b')]);
  await saveCorrected(folder, 'a', 'originals/a.jpg', await output(), 'a.jpg');
  assert.deepEqual((await names('originals')).sort(), ['a.jpg', 'b.jpg']);
});

test('a failed write keeps the earlier output', async () => {
  await saveCorrected(folder, 'a', 'originals/a.jpg', await output('1'), 'a_natural.jpg');
  const before = await get('a');
  const temp = await output('2');
  Object.prototype.toJSON = () => { throw new Error('full'); }; // the write of job.json fails
  try {
    await assert.rejects(saveCorrected(folder, 'a', 'edited/a_natural.jpg', temp, 'a_natural.jpg'), /full/);
  } finally {
    delete Object.prototype.toJSON;
  }
  assert.deepEqual(await get('a'), before);
  assert.deepEqual(await names('edited'), ['a_natural.jpg']);
  assert.equal(await readFile(join(folder, 'edited/a_natural.jpg'), 'utf8'), '1');
});

test('files change only under the lock', async () => {
  const seen = [];
  const { rm: remove, rename } = fs;
  const look = (path) => { if (/edited.[^/\\]+$/.test(path)) seen.push(existsSync(join(folder, 'job.lock'))); };
  fs.rm = (path, ...more) => { look(path); return remove(path, ...more); };
  fs.rename = (from, to) => { look(to); return rename(from, to); };
  syncBuiltinESMExports();
  try {
    for (const name of ['a.jpg', 'a.jpg', 'b.jpg']) await saveCorrected(folder, 'a', (await get('a')).current, await output(), name);
    Object.prototype.toJSON = () => { throw new Error('full'); }; // the write of job.json fails
    for (const name of ['b.jpg', 'c.jpg']) await assert.rejects(saveCorrected(folder, 'a', 'edited/b.jpg', await output(), name), /full/);
  } finally {
    delete Object.prototype.toJSON;
    Object.assign(fs, { rm: remove, rename });
    syncBuiltinESMExports();
  }
  assert.ok(seen.length >= 10);
  assert.ok(seen.every(Boolean), String(seen));
  assert.deepEqual((await names('edited')).filter((name) => !name.startsWith('.partial-')), ['b.jpg']);
});

test('a linked work folder is refused', async () => {
  const temp = await output();
  await rm(join(folder, 'covered'), { recursive: true });
  await symlink(join(folder, 'originals'), join(folder, 'covered'), 'junction');
  await write([item('a', { covered: 'covered/b.jpg' }), item('b')]);
  await assert.rejects(temporaryFile(folder, 'covered', '.jpg'), /link/);
  await assert.rejects(saveCorrected(folder, 'a', 'originals/a.jpg', temp, 'a.jpg'), /link/);
  await assert.rejects(saveNewItem(folder, 'a', temp, 'f.jpg', 'photo'), /link/);
  assert.deepEqual((await names('originals')).sort(), ['a.jpg', 'b.jpg']);
  assert.equal((await get('a')).covered, 'covered/b.jpg');
});

test('a page gets a job by its id only', async () => {
  const jobs = new OpenJobs();
  const id = await jobs.open(folder);
  assert.equal(await jobs.open(folder), id);
  await assert.rejects(jobs.list(folder, 'photo'), JobError);
  await assert.rejects(jobs.open('Party'), JobError);
  await rm(join(folder, 'originals/b.jpg'));
  const { items } = await jobs.list(id, 'photo');
  assert.deepEqual(items.map((entry) => [entry.id, entry.name, Boolean(entry.missing)]), [['a', 'a.jpg', false], ['b', 'b.jpg', true]]);
  await write([item('a')], { state: 'importing' });
  await assert.rejects(jobs.list(id, 'photo'), /did not finish/);
});

test('Windows guard protects a paused Python writer with an old token', { skip: process.platform !== 'win32' }, async () => {
  const { spawn } = await import('node:child_process');
  const { once } = await import('node:events');
  const child = spawn('python', ['-B', '-c', `import os, sys, jobfile
with jobfile.locked(sys.argv[1]):
    os.utime(os.path.join(sys.argv[1], 'job.lock'), (1, 1))
    print("ready", flush=True)
    input()`, folder], { stdio: ['pipe', 'pipe', 'inherit'] });
  try {
    await once(child.stdout, 'data');
    let entered = false;
    const pending = updateJob(folder, () => { entered = true; });
    await new Promise(resolve => setTimeout(resolve, 1800));
    assert.equal(entered, false);
    child.stdin.write('done\n');
    await pending;
    assert.equal(entered, true);
  } finally {
    child.kill();
  }
});
