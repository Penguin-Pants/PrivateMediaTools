import { execFile } from 'node:child_process';
import { mkdir, open, rm, utimes } from 'node:fs/promises';
import { join, parse } from 'node:path';
import { pipeline } from 'node:stream/promises';
import { promisify } from 'node:util';

const run = promisify(execFile);
const createdCommand = '$ErrorActionPreference = "Stop"; [IO.File]::SetCreationTimeUtc($env:DATE_FILE, '
  + '[DateTimeOffset]::FromUnixTimeMilliseconds([long]$env:DATE_MS).UtcDateTime)';

// Sets the modified date, and the creation date on Windows. A browser cannot set file dates.
async function setDates(file, date) {
  if (process.platform === 'win32') {
    try {
      // Node cannot set the creation date.
      await run('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', createdCommand], {
        env: { ...process.env, DATE_FILE: file, DATE_MS: String(Math.trunc(date)) }, windowsHide: true,
      });
    } catch (error) {
      console.error('Could not set the creation date. ' + error.message);
    }
  }
  await utimes(file, date / 1000, date / 1000);
}

// Writes a stream to a new file. Adds " (2)" when the name is in use. Returns the full path.
export async function saveNew(folder, name, source, date, signal) {
  await mkdir(folder, { recursive: true });
  const { name: stem, ext } = parse(name);
  let file;
  let target;
  for (let number = 1; !file; number += 1) {
    target = join(folder, number === 1 ? name : stem + ' (' + number + ')' + ext);
    try {
      file = await open(target, 'wx');
    } catch (error) {
      if (error.code !== 'EEXIST') throw error;
    }
  }
  try {
    await pipeline(source, file.createWriteStream(), { signal });
    await setDates(target, date);
  } catch (error) {
    await file.close().catch(() => {});
    await rm(target, { force: true });
    throw error;
  }
  return target;
}
