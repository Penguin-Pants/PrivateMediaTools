// Opens the real folder window of Windows. The other tests replace the window by a function.
// A second program looks at the window from outside, as a user does, and presses OK.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, realpath, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as wait } from 'node:timers/promises';
import { folderWindow } from '../video/savefolder.mjs';

if (process.platform !== 'win32') {
  console.log('Skipped: this test needs Windows.');
  process.exit(0);
}

const LOOK = String.raw`
$ErrorActionPreference = "Stop"
Add-Type -TypeDefinition @"
using System; using System.Text; using System.Diagnostics; using System.Runtime.InteropServices;
public static class Look {
  delegate bool Each(IntPtr window, IntPtr extra);
  [DllImport("user32.dll")] static extern bool EnumWindows(Each each, IntPtr extra);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr window);
  [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr window, int index);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr window, StringBuilder text, int size);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
  [DllImport("user32.dll")] static extern bool PostMessage(IntPtr window, uint message, IntPtr first, IntPtr second);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  public static IntPtr Find() {
    IntPtr found = IntPtr.Zero;
    EnumWindows((window, extra) => {
      var name = new StringBuilder(64);
      GetClassName(window, name, 64);
      uint id;
      GetWindowThreadProcessId(window, out id);
      if (name.ToString() == "#32770" && IsWindowVisible(window) && Process.GetProcessById((int)id).ProcessName == "powershell") found = window;
      return true;
    }, IntPtr.Zero);
    return found;
  }
  public static bool OnTop(IntPtr window) { return (GetWindowLong(window, -20) & 8) != 0; }
  public static void Ok(IntPtr window) { PostMessage(window, 0x111, (IntPtr)1, IntPtr.Zero); }
}
"@
$window = [IntPtr]::Zero
for ($i = 0; $i -lt 120 -and $window -eq [IntPtr]::Zero; $i++) { Start-Sleep -Milliseconds 250; $window = [Look]::Find() }
if ($window -eq [IntPtr]::Zero) { Write-Output "none"; exit }
Start-Sleep -Seconds 1
Write-Output ("shown onTop=" + [Look]::OnTop($window) + " active=" + ([Look]::GetForegroundWindow() -eq $window))
if ($env:LOOK_PRESS) { [Look]::Ok($window) }
`;

async function look(press) {
  const child = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', LOOK], {
    env: { ...process.env, LOOK_PRESS: press ? '1' : '' }, stdio: ['ignore', 'pipe', 'inherit'],
  });
  let text = '';
  for await (const chunk of child.stdout) text += chunk;
  return text.trim();
}

const folder = await realpath(await mkdtemp(join(tmpdir(), 'rlc-window-')));
try {
  const picked = folderWindow('Choose the folder that holds the file "IMG_1.jpg"', folder);
  const seen = await look(true);
  console.log(seen);
  assert.match(seen, /^shown/, 'The folder window must open.');
  assert.match(seen, /onTop=True/, 'The folder window must stay in front of the browser.');
  const answer = await Promise.race([picked, wait(20000, 'no answer', { ref: false })]);
  assert.equal(answer, folder, 'The tool must get the folder after OK.');

  const cancel = new AbortController();
  const closed = folderWindow('Second window', folder, { signal: cancel.signal });
  assert.match(await look(false), /^shown/);
  cancel.abort();
  assert.equal(await closed, null, 'Cancel closes the window.');
} finally {
  await rm(folder, { recursive: true, force: true });
}
process.exit(0);
