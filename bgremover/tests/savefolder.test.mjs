// Checks the output folder: a new subfolder in the folder that holds the file. The user chooses that folder in a
// folder window. The window itself is replaced by a function.

import assert from "node:assert/strict";
import { mkdir, mkdtemp, rm, stat, utimes, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { after, before, test } from "node:test";
import { folderWindow, holds, SaveFolder, validFile } from "../lib/savefolder.mjs";

let tmp;
before(async () => {
  tmp = await mkdtemp(path.join(os.tmpdir(), "save-folder-"));
});
after(() => rm(tmp, { recursive: true, force: true }));

const settings = (name) => path.join(tmp, name, "settings.json");

// A photo in a folder, with the size and date that the page sees.
async function photo(folder, name = "IMG_1.jpg", content = "pixels", seconds = 1_700_000_000) {
  await mkdir(folder, { recursive: true });
  const file = path.join(folder, name);
  await writeFile(file, content);
  await utimes(file, seconds, seconds);
  return { name, size: Buffer.byteLength(content), modified: seconds * 1000 };
}

const store = (name, window, extra = {}) => new SaveFolder("t", { subfolder: "bgremover", file: settings(name), window, ...extra });

test("there is no output folder until the user chooses the folder of the file", async () => {
  const file = await photo(path.join(tmp, "a"));
  const saver = store("a", async () => assert.fail("no window without a request"));
  assert.equal(await saver.outputFor(file), null);
  assert.equal(saver.current(), null);
});

test("the output is a new subfolder in the folder that holds the file", async () => {
  const folder = path.join(tmp, "Holiday");
  const file = await photo(folder);
  const asked = [];
  const saver = store("b", async (title, start) => (asked.push([title, start]), folder));
  assert.deepEqual(await saver.choose(file), { folder: path.join(folder, "bgremover") });
  assert.equal(await saver.outputFor(file), path.join(folder, "bgremover"));
  assert.equal(saver.current(), path.join(folder, "bgremover"));
  assert.match(asked[0][0], /IMG_1\.jpg/);
  assert.equal(path.dirname(settings("b")) !== folder, true);
  await assert.rejects(stat(path.join(folder, "bgremover")), "the folder is made at the first save, not by the choice");
});

test("a file from another folder needs a new choice, also when the name is the same", async () => {
  const one = await photo(path.join(tmp, "One"), "IMG_2.jpg", "aaaa");
  const two = await photo(path.join(tmp, "Two"), "IMG_2.jpg", "bbbbbbbb");
  const saver = store("c", async () => path.join(tmp, "One"));
  await saver.choose(one);
  assert.equal(await saver.outputFor(one), path.join(tmp, "One", "bgremover"));
  assert.equal(await saver.outputFor(two), null, "same name, other size");
  const sameSizeOtherDate = await photo(path.join(tmp, "Three"), "IMG_2.jpg", "cccc", 1_600_000_000);
  assert.equal(await saver.outputFor(sameSizeOtherDate), null, "same name and size, other date");
});

test("a window answer that does not hold the file is refused and not kept", async () => {
  const file = await photo(path.join(tmp, "Real"), "IMG_3.jpg");
  await mkdir(path.join(tmp, "Empty"));
  const saver = store("d", async () => path.join(tmp, "Empty"));
  assert.deepEqual(await saver.choose(file), { folder: null, reason: "wrong" });
  assert.equal(saver.current(), null);
  assert.equal(await saver.outputFor(file), null);
});

test("closing the window chooses nothing and keeps the earlier folder", async () => {
  const file = await photo(path.join(tmp, "Kept"), "IMG_4.jpg");
  const saver = store("e", async () => path.join(tmp, "Kept"));
  await saver.choose(file);
  saver.window = async () => null;
  assert.deepEqual(await saver.choose(file), { folder: null, reason: "closed" });
  assert.equal(await saver.outputFor(file), path.join(tmp, "Kept", "bgremover"));
});

test("the file can be in a subfolder of the chosen folder, and the output folder is not searched", async () => {
  const file = await photo(path.join(tmp, "Trip", "Day 1"), "IMG_5.jpg");
  assert.equal(await holds(path.join(tmp, "Trip"), file), true);
  assert.equal(await holds(path.join(tmp, "Trip"), file, "day 1"), false, "a skipped folder is not searched");
  const saver = store("f", async () => path.join(tmp, "Trip"));
  assert.deepEqual(await saver.choose(file), { folder: path.join(tmp, "Trip", "bgremover") });
});

test("the next window starts in the folder of the earlier choice, also after a restart", async () => {
  const file = await photo(path.join(tmp, "Start"), "IMG_6.jpg");
  const starts = [];
  const window = async (title, start) => (starts.push(start), path.join(tmp, "Start"));
  await store("g", window).choose(file);
  await store("g", window).choose(file);
  assert.deepEqual(starts, [null, path.join(tmp, "Start")]);
});

test("a damaged settings file does not stop the choice", async () => {
  const file = await photo(path.join(tmp, "Damaged"), "IMG_7.jpg");
  await mkdir(path.dirname(settings("h")), { recursive: true });
  await writeFile(settings("h"), "{not json");
  assert.deepEqual(await store("h", async () => path.join(tmp, "Damaged")).choose(file), { folder: path.join(tmp, "Damaged", "bgremover") });
});

test("a window answer that is not a folder is an error", async () => {
  const file = await photo(path.join(tmp, "Plain"), "IMG_8.jpg");
  await assert.rejects(store("i", async () => path.join(tmp, "Plain", "IMG_8.jpg")).choose(file), /not a folder/);
});

test("a fixed folder needs no window, no subfolder and no check", async () => {
  const saver = store("j", async () => assert.fail("no window"), { fixed: tmp });
  assert.equal(await saver.outputFor(null), path.resolve(tmp));
  assert.deepEqual(await saver.choose(null), { folder: path.resolve(tmp) });
  assert.equal(saver.current(), path.resolve(tmp));
});

test("two requests share one window", async () => {
  const file = await photo(path.join(tmp, "Once"), "IMG_9.jpg");
  let opened = 0;
  const saver = store("k", async () => (opened++, new Promise((r) => setTimeout(() => r(path.join(tmp, "Once")), 20))));
  const [a, b] = await Promise.all([saver.choose(file), saver.choose(file)]);
  assert.equal(a.folder, b.folder);
  assert.equal(opened, 1);
});

test("the window closes when no page waits, and a new request opens a new one", async () => {
  const file = await photo(path.join(tmp, "Cancel"), "IMG_10.jpg");
  const signals = [];
  // The first window stays open until its signal closes it, as a window that the user does not see.
  const saver = store("m", (title, start, { signal }) => (signals.push(signal), signals.length > 1 ? path.join(tmp, "Cancel")
    : new Promise((resolve) => signal.addEventListener("abort", () => resolve(null)))));
  const [one, two] = [new AbortController(), new AbortController()];
  const waiting = [saver.choose(file, one.signal), saver.choose(file, two.signal)];
  await new Promise((r) => setTimeout(r, 20));
  one.abort();
  assert.equal(signals[0].aborted, false, "another page still waits");
  two.abort();
  assert.equal(signals[0].aborted, true);
  assert.deepEqual(await saver.choose(file), { folder: path.join(tmp, "Cancel", "bgremover") });
  assert.equal(signals.length, 2);
  assert.deepEqual(await Promise.all(waiting), Array(2).fill({ folder: null, reason: "closed" }));
});

test("a request with no valid file is not a match", async () => {
  const saver = store("l", async () => path.join(tmp, "Once"));
  for (const bad of [null, {}, { name: "../x.jpg", size: 1, modified: 1 }, { name: "a.jpg", size: "1", modified: 1 }]) {
    assert.equal(validFile(bad), false);
    assert.equal(await saver.outputFor(bad), null);
  }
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
