import assert from 'node:assert/strict';
import { mkdtemp, readFile, readdir, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, join } from 'node:path';
import { Readable } from 'node:stream';
import { saveNew } from '../video/save.mjs';

const root = await mkdtemp(join(tmpdir(), 'rlc-save-test-'));
try {
  const folder = join(root, 'new folder');
  const date = Date.parse('2024-05-06T05:08:09.123Z');
  const name = "It's é $x_natural.jpg";
  const first = await saveNew(folder, name, Readable.from(['one']), date);
  const second = await saveNew(folder, name, Readable.from(['two']), date);
  assert.equal(basename(second), "It's é $x_natural (2).jpg");
  assert.equal(await readFile(first, 'utf8'), 'one');
  const info = await stat(second);
  assert.equal(Math.round(info.mtimeMs), date);
  if (process.platform === 'win32') assert.equal(Math.round(info.birthtimeMs), date);

  const broken = Readable.from((async function* () {
    yield 'part';
    throw new Error('stopped');
  })());
  await assert.rejects(saveNew(folder, 'broken.jpg', broken, date), /stopped/);
  assert.equal((await readdir(folder)).length, 2, 'A partial file must not stay.');
} finally {
  await rm(root, { recursive: true, force: true });
}
