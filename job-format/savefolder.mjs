// Where a tool saves files that are not in a job: a new subfolder in the folder that holds the file. A web page
// cannot see that folder, so the user chooses it once in a folder window of the operating system. The tool checks
// that the folder holds the file (name, size and date) and remembers it until it meets a file from another folder.
// A page cannot send a path: only this window sets it.

import { execFile } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdir, readdir, readFile, rename, rm, stat, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';

// Where the choice is kept. One file for each tool, so two tools never write the same file.
export function settingsFile(key) {
  const base = process.platform === 'win32' ? process.env.LOCALAPPDATA : null;
  return path.join(base || path.join(os.homedir(), '.local', 'share'), 'PrivateMediaTools', `save-folder-${key}.json`);
}

const WINDOWS_SCRIPT = [
  '$ErrorActionPreference = "Stop"',
  'Add-Type -AssemblyName System.Windows.Forms',
  // Windows does not let this program take the front from the browser. An owner that is on the screen and stays on
  // top keeps the window in front of it. The owner has no size, but it puts the window in the taskbar and in Alt+Tab.
  '$owner = New-Object System.Windows.Forms.Form -Property @{ TopMost = $true; ShowInTaskbar = $true; Opacity = 0 }',
  '$owner.FormBorderStyle = "None"; $owner.StartPosition = "CenterScreen"; $owner.Size = "1,1"; $owner.Text = $env:FOLDER_TITLE',
  '$owner.Show(); $owner.Activate()',
  '$dialog = New-Object System.Windows.Forms.FolderBrowserDialog',
  '$dialog.Description = $env:FOLDER_TITLE',
  '$dialog.ShowNewFolderButton = $true',
  'if ($env:FOLDER_START) { $dialog.SelectedPath = $env:FOLDER_START }',
  'if ($dialog.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {',
  '  [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)',
  '  [Console]::Out.Write($dialog.SelectedPath)',
  '}',
].join('\n');

function defaultRun(command, args, env, signal) {
  return new Promise((resolve, reject) => {
    execFile(command, args, { env, signal, windowsHide: false, maxBuffer: 1 << 20, encoding: 'utf8' }, (error, stdout, stderr) => {
      if (error) reject(Object.assign(error, { stderr }));
      else resolve(stdout);
    });
  });
}

// The programs to try, in order. The title and the start folder go in arguments or the environment, never in the script text.
function commands(platform, title, start) {
  if (platform === 'win32') {
    return [['powershell.exe', ['-NoProfile', '-NonInteractive', '-STA', '-Command', WINDOWS_SCRIPT]]];
  }
  if (platform === 'darwin') {
    return [['osascript', ['-e', 'on run argv', '-e', 'POSIX path of (choose folder with prompt (item 1 of argv))', '-e', 'end run', title]]];
  }
  const at = start ? path.join(start, path.sep) : null;
  return [
    ['zenity', ['--file-selection', '--directory', '--title', title, ...(at ? ['--filename', at] : [])]],
    ['kdialog', ['--getexistingdirectory', at ?? os.homedir(), '--title', title]],
  ];
}

// Opens the folder window. Returns the folder, or null if the user closed the window. signal closes the window.
export async function folderWindow(title, start, { platform = process.platform, run = defaultRun, signal } = {}) {
  const env = { ...process.env, FOLDER_TITLE: title, FOLDER_START: start || '' };
  for (const [command, args] of commands(platform, title, start)) {
    let output;
    try {
      output = await run(command, args, env, signal);
    } catch (error) {
      if (signal?.aborted) return null;
      if (error.code === 'ENOENT') continue; // try the next program
      // These programs end with code 1 when the user closes the window.
      if (platform !== 'win32' && error.code === 1) return null;
      throw new Error('The folder window did not open. Set the save folder in the settings of the tool, or try again.');
    }
    const picked = output.replace(/^\uFEFF/, '').replace(/[\r\n]+$/, '');
    return picked || null;
  }
  throw new Error('This computer has no folder window (zenity or kdialog). Set the save folder with the environment variable of the tool.');
}

async function isFolder(folder) {
  try {
    return typeof folder === 'string' && path.isAbsolute(folder) && (await stat(folder)).isDirectory();
  } catch {
    return false;
  }
}

const SCAN_DEPTH = 4;
const SCAN_ENTRIES = 20000;

// Returns true if the folder holds this file, in the folder itself or in a subfolder. Name, size and date must agree,
// because phones reuse names such as IMG_0001.jpg. file: { name, size, modified (ms) }. skip: a folder name to ignore.
export async function holds(folder, file, skip = null) {
  const same = async (target) => {
    try {
      const info = await stat(target);
      return info.isFile() && info.size === file.size && Math.abs(info.mtimeMs - file.modified) <= 2000;
    } catch {
      return false;
    }
  };
  if (await same(path.join(folder, file.name))) return true;
  const wanted = file.name.toLowerCase();
  let seen = 0;
  let level = [folder];
  for (let depth = 0; depth <= SCAN_DEPTH && level.length; depth += 1) {
    const next = [];
    for (const directory of level) {
      let entries;
      try {
        entries = await readdir(directory, { withFileTypes: true });
      } catch {
        continue;
      }
      for (const entry of entries) {
        if ((seen += 1) > SCAN_ENTRIES) return false;
        if (entry.isDirectory()) {
          if (entry.name.toLowerCase() !== skip) next.push(path.join(directory, entry.name));
        } else if (entry.name.toLowerCase() === wanted && await same(path.join(directory, entry.name))) return true;
      }
    }
    level = next;
  }
  return false;
}

export function validFile(file) {
  return Boolean(file) && typeof file.name === 'string' && file.name.length > 0 && !/[\\/\0]/.test(file.name)
    && Number.isSafeInteger(file.size) && Number.isFinite(file.modified);
}

export class SaveFolder {
  // subfolder: the name of the new folder. fixed: a folder that the user set with an environment variable. It is
  // used as it is, with no window and no subfolder.
  constructor(key, { subfolder, fixed = null, file = settingsFile(key), window = folderWindow } = {}) {
    this.subfolder = subfolder;
    this.fixed = fixed ? path.resolve(fixed) : null;
    this.file = file; // only the start folder of the window is kept in it
    this.window = window;
    this.source = null; // the folder that holds the files that the user works on
    this.pending = null;
  }

  // The folder for this file, or null if the user must choose the folder that holds it.
  async outputFor(file) {
    if (this.fixed) return this.fixed;
    if (!validFile(file) || !this.source) return null;
    return (await holds(this.source, file, this.subfolder)) ? path.join(this.source, this.subfolder) : null;
  }

  // The folder of the last choice, for the page to show.
  current() {
    return this.fixed || (this.source ? path.join(this.source, this.subfolder) : null);
  }

  async start() {
    try {
      const { folder } = JSON.parse(await readFile(this.file, 'utf8'));
      if (await isFolder(folder)) return folder;
    } catch {
      // No earlier choice, or a damaged file.
    }
    return this.source;
  }

  // Opens the window. The user chooses the folder that holds the file. Returns { folder } or { folder: null, reason }.
  // Requests at the same time share one window. signal: the page does not wait any more. The window closes when no
  // page waits, so that a new request never waits for an old window.
  choose(file, signal) {
    if (this.fixed) return Promise.resolve({ folder: this.fixed });
    if (!this.pending) {
      const window = { waiting: 0, controller: new AbortController() };
      this.pending = window;
      window.answer = this.ask(file, window.controller.signal).finally(() => this.forget(window));
    }
    const window = this.pending;
    window.waiting += 1;
    const leave = () => {
      window.waiting -= 1;
      if (window.waiting) return;
      this.forget(window);
      window.controller.abort();
    };
    signal?.addEventListener('abort', leave, { once: true });
    return window.answer.finally(() => signal?.removeEventListener('abort', leave));
  }

  forget(window) {
    if (this.pending === window) this.pending = null;
  }

  async ask(file, signal) {
    const named = validFile(file) ? ` "${file.name}"` : '';
    const picked = await this.window(`Choose the folder that holds the file${named}`, await this.start(), { signal });
    if (signal.aborted || !picked) return { folder: null, reason: 'closed' };
    if (!(await isFolder(picked))) throw new Error('This is not a folder on this computer.');
    if (validFile(file) && !(await holds(picked, file, this.subfolder))) return { folder: null, reason: 'wrong' };
    this.source = picked;
    try {
      await mkdir(path.dirname(this.file), { recursive: true });
      const temp = `${this.file}.${randomBytes(6).toString('hex')}.tmp`;
      try {
        await writeFile(temp, JSON.stringify({ folder: picked }), { flag: 'wx' });
        await rename(temp, this.file);
      } catch (error) {
        await rm(temp, { force: true });
        throw error;
      }
    } catch {
      // The next window then starts in the same folder as this run, not in the folder of an earlier run.
    }
    return { folder: path.join(picked, this.subfolder) };
  }
}
