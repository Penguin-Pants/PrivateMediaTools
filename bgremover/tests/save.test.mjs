// Checks the dates of saved files. Needs no installed packages.

import assert from "node:assert/strict";
import { mkdtemp, readFile, readdir, rm, stat } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { saveNew, setDates } from "../lib/save.mjs";

test("a failed save leaves no file", async () => {
  const folder = await mkdtemp(path.join(os.tmpdir(), "bgremover-save-"));
  try {
    async function* broken() {
      yield Buffer.from("part");
      throw new Error("disk full");
    }
    await assert.rejects(saveNew(folder, "a-no-bg.png", broken(), Date.now()), /disk full/);
    assert.deepEqual(await readdir(folder), []);
  } finally {
    await rm(folder, { recursive: true, force: true });
  }
});

test("a saved file has the date of the photo and never replaces a file", async () => {
  const folder = await mkdtemp(path.join(os.tmpdir(), "bgremover-save-"));
  try {
    const modified = Date.parse("2024-05-06T05:08:09.123Z");
    const first = await saveNew(folder, "It's é $x-no-bg.png", "one", modified);
    const second = await saveNew(folder, "It's é $x-no-bg.png", "two", modified);
    assert.equal(path.basename(second), "It's é $x-no-bg (2).png");
    assert.equal(await readFile(first, "utf8"), "one");
    const info = await stat(second);
    assert.equal(Math.round(info.mtimeMs), modified);
    if (process.platform === "win32") {
      assert.equal(Math.round(info.birthtimeMs), modified);
      const created = Date.parse("2023-01-02T03:04:05Z");
      await setDates(second, modified, created);
      assert.equal(Math.round((await stat(second)).birthtimeMs), created);
    }
  } finally {
    await rm(folder, { recursive: true, force: true });
  }
});
