// Saves files with the dates of the photo. A browser cannot set file dates.

import { execFile } from "node:child_process";
import { mkdir, open, rm, utimes } from "node:fs/promises";
import path from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);

// Times are in ms. Linux has no way to set the creation date.
export async function setDates(file, modified, created = modified) {
  if (process.platform === "win32") {
    // Node cannot set the creation date.
    const command = "[IO.File]::SetCreationTimeUtc($env:DATE_FILE, [DateTimeOffset]::FromUnixTimeMilliseconds([long]$env:DATE_MS).UtcDateTime)";
    try {
      await run("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command", `$ErrorActionPreference = 'Stop'; ${command}`], {
        env: { ...process.env, DATE_FILE: path.resolve(file), DATE_MS: String(Math.trunc(created)) },
        windowsHide: true,
      });
    } catch (err) {
      console.error(`${file}: could not set "Date created" (${err.message})`);
    }
  }
  await utimes(file, modified / 1000, modified / 1000);
}

// Never replaces a file. Adds " (2)" if the name is in use. Returns the full path.
export async function saveNew(folder, name, data, modified, created = modified) {
  await mkdir(folder, { recursive: true });
  const { name: stem, ext } = path.parse(name);
  for (let number = 1; ; number++) {
    const target = path.join(folder, number === 1 ? name : `${stem} (${number})${ext}`);
    let file;
    try {
      file = await open(target, "wx");
    } catch (err) {
      if (err.code === "EEXIST") continue;
      throw err;
    }
    try {
      await file.writeFile(data);
      await file.close();
      await setDates(target, modified, created);
    } catch (err) {
      await file.close().catch(() => {});
      await rm(target, { force: true });
      throw err;
    }
    return target;
  }
}
