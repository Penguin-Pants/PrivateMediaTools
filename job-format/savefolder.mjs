// The folder where a tool saves files that are not in a job. The user chooses it in a folder window of the
// operating system. The tool remembers it and shows it. A page cannot send a path: only this window sets it.

import { execFile } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdir, readFile, rename, rm, stat, writeFile } from 'node:fs/promises';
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
  // An owner that stays on top brings the window in front of the browser.
  '$owner = New-Object System.Windows.Forms.Form -Property @{ TopMost = $true }',
  '$dialog = New-Object System.Windows.Forms.FolderBrowserDialog',
  '$dialog.Description = $env:FOLDER_TITLE',
  '$dialog.ShowNewFolderButton = $true',
  'if ($env:FOLDER_START) { $dialog.SelectedPath = $env:FOLDER_START }',
  'if ($dialog.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {',
  '  [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)',
  '  [Console]::Out.Write($dialog.SelectedPath)',
  '}',
].join('\n');

function defaultRun(command, args, env) {
  return new Promise((resolve, reject) => {
    execFile(command, args, { env, windowsHide: false, maxBuffer: 1 << 20, encoding: 'utf8' }, (error, stdout, stderr) => {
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

// Opens the folder window. Returns the folder, or null if the user closed the window.
export async function folderWindow(title, start, { platform = process.platform, run = defaultRun } = {}) {
  const env = { ...process.env, FOLDER_TITLE: title, FOLDER_START: start || '' };
  for (const [command, args] of commands(platform, title, start)) {
    let output;
    try {
      output = await run(command, args, env);
    } catch (error) {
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

export class SaveFolder {
  // fixed: a folder that the user set with an environment variable. Then there is no window.
  constructor(key, { fixed = null, file = settingsFile(key), window = folderWindow } = {}) {
    this.fixed = fixed ? path.resolve(fixed) : null;
    this.file = file;
    this.window = window;
    this.pending = null;
    this.memory = null; // the choice of this run, if the file could not be written
  }

  // The folder, or null if the user has not chosen one or the folder is gone.
  async get() {
    if (this.fixed) return this.fixed;
    try {
      const { folder } = JSON.parse(await readFile(this.file, 'utf8'));
      if (await isFolder(folder)) return folder;
    } catch {
      // No saved choice, or a damaged file.
    }
    return (await isFolder(this.memory)) ? this.memory : null;
  }

  // Asks the user. Returns the folder, or null if the user closed the window.
  choose(title = 'Choose the folder for the saved files') {
    if (this.fixed) return Promise.resolve(this.fixed);
    this.pending ||= this.ask(title).finally(() => { this.pending = null; });
    return this.pending;
  }

  async ask(title) {
    const picked = await this.window(title, await this.get());
    if (!picked) return null;
    if (!(await isFolder(picked))) throw new Error('This is not a folder on this computer.');
    this.memory = picked;
    await mkdir(path.dirname(this.file), { recursive: true }).catch(() => {});
    const temp = `${this.file}.${randomBytes(6).toString('hex')}.tmp`;
    try {
      await writeFile(temp, JSON.stringify({ folder: picked }), { flag: 'wx' });
      await rename(temp, this.file);
    } catch {
      await rm(temp, { force: true }); // the choice still applies until the tool stops
    }
    return picked;
  }
}
