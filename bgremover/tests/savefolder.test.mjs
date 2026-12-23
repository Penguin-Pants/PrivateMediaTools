// Checks the save folder that the user chooses in a folder window. The window itself is replaced by a function.

import assert from "node:assert/strict";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { after, before, test } from "node:test";
import { folderWindow, SaveFolder } from "../lib/savefolder.mjs";

let tmp;
before(async () => {
  tmp = await mkdtemp(path.join(os.tmpdir(), "save-folder-"));
});
after(() => rm(tmp, { recursive: true, force: true }));

const settings = (name) => path.join(tmp, name, "settings.json");

test("there is no folder until the user chooses one", async () => {
  const store = new SaveFolder("t", { file: settings("a"), window: async () => assert.fail("no window without a request") });
  assert.equal(await store.get(), null);
});

test("the choice is kept for the next start and the window shows the earlier folder", async () => {
  const picked = path.join(tmp, "Cutouts");
  await mkdir(picked);
  const starts = [];
  const window = async (title, start) => (starts.push(start), picked);
  const first = new SaveFolder("t", { file: settings("b"), window });
  assert.equal(await first.choose("Title"), picked);
  assert.equal(await first.get(), picked);
  const second = new SaveFolder("t", { file: settings("b"), window });
  assert.equal(await second.get(), picked, "a new start finds the choice");
  await second.choose();
  assert.deepEqual(starts, [null, picked]);
});

test("closing the window chooses nothing and keeps the old folder", async () => {
  const picked = path.join(tmp, "Kept");
  await mkdir(picked);
  const store = new SaveFolder("t", { file: settings("c"), window: async () => picked });
  await store.choose();
  store.window = async () => null;
  assert.equal(await store.choose(), null);
  assert.equal(await store.get(), picked);
});

test("a folder that is gone is not used", async () => {
  const picked = path.join(tmp, "Gone");
  await mkdir(picked);
  const store = new SaveFolder("t", { file: settings("d"), window: async () => picked });
  await store.choose();
  await rm(picked, { recursive: true });
  assert.equal(await new SaveFolder("t", { file: settings("d") }).get(), null);
});

test("a damaged settings file means no choice", async () => {
  await mkdir(path.dirname(settings("e")), { recursive: true });
  await writeFile(settings("e"), "{not json");
  assert.equal(await new SaveFolder("t", { file: settings("e") }).get(), null);
});

test("a window answer that is not a folder is refused and not kept", async () => {
  const file = path.join(tmp, "file.txt");
  await writeFile(file, "x");
  const store = new SaveFolder("t", { file: settings("f"), window: async () => file });
  await assert.rejects(store.choose(), /not a folder/);
  assert.equal(await store.get(), null);
});

test("a fixed folder needs no window", async () => {
  const store = new SaveFolder("t", { fixed: tmp, file: settings("g"), window: async () => assert.fail("no window") });
  assert.equal(await store.get(), path.resolve(tmp));
  assert.equal(await store.choose(), path.resolve(tmp));
});

test("two requests share one window", async () => {
  let opened = 0;
  const picked = path.join(tmp, "Once");
  await mkdir(picked);
  const store = new SaveFolder("t", { file: settings("h"), window: async () => (opened++, new Promise((r) => setTimeout(() => r(picked), 20))) });
  assert.deepEqual(await Promise.all([store.choose(), store.choose()]), [picked, picked]);
  assert.equal(opened, 1);
});

test("the choice is written as JSON with the folder", async () => {
  const picked = path.join(tmp, "Json");
  await mkdir(picked);
  await new SaveFolder("t", { file: settings("i"), window: async () => picked }).choose();
  assert.deepEqual(JSON.parse(await readFile(settings("i"), "utf8")), { folder: picked });
});

test("folder window: each system gets its own program and a closed window is null", async () => {
  const calls = [];
  const answer = (output) => async (command, args, env) => (calls.push({ command, args, env }), output);
  const closed = async () => { throw Object.assign(new Error("closed"), { code: 1 }); };

  assert.equal(await folderWindow("My title", "C:\\Start", { platform: "win32", run: answer("\uFEFFC:\\Users\\Me\\Out\r\n") }), "C:\\Users\\Me\\Out");
  assert.equal(calls[0].command, "powershell.exe");
  assert.ok(calls[0].args.includes("-STA"));
  assert.equal(calls[0].env.FOLDER_TITLE, "My title", "the title goes in the environment, not in the script");
  assert.equal(calls[0].env.FOLDER_START, "C:\\Start");
  assert.equal(await folderWindow("t", null, { platform: "win32", run: answer("") }), null, "Cancel on Windows gives no text");
  await assert.rejects(folderWindow("t", null, { platform: "win32", run: closed }), /did not open/, "on Windows a failure is an error");

  assert.equal(await folderWindow("t", null, { platform: "darwin", run: answer("/Users/me/Out/\n") }), "/Users/me/Out/");
  assert.equal(calls.at(-1).command, "osascript");
  assert.equal(calls.at(-1).args.at(-1), "t", "the title is an argument, not part of the script");
  assert.equal(await folderWindow("t", null, { platform: "darwin", run: closed }), null);

  // Without zenity the next program is tried. Closing the window gives null.
  const noZenity = async (command, args) => {
    calls.push({ command, args });
    if (command === "zenity") throw Object.assign(new Error("missing"), { code: "ENOENT" });
    return "/home/me/Out\n";
  };
  assert.equal(await folderWindow("t", "/home/me", { platform: "linux", run: noZenity }), "/home/me/Out");
  assert.deepEqual(calls.slice(-2).map((c) => c.command), ["zenity", "kdialog"]);
  assert.equal(await folderWindow("t", null, { platform: "linux", run: closed }), null);
  await assert.rejects(
    folderWindow("t", null, { platform: "linux", run: async () => { throw Object.assign(new Error("x"), { code: "ENOENT" }); } }),
    /no folder window/,
  );
});
