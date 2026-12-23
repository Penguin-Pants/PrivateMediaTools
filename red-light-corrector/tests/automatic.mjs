import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { promisify } from 'node:util';
import { automaticSettings } from '../video/automatic.mjs';
import { encode, filterGraph, probe, settings } from '../video/transcode.mjs';

const exec = promisify(execFile);
const signal = AbortSignal.timeout(300000);
const width = 96;
const height = 64;
const count = 32;
const root = await mkdtemp(join(tmpdir(), 'rlc-automatic-'));
const neutral = { red: 0, green: 0, blue: 0, saturation: 1 };
const encoded = (x) => 255 * (x <= 0.0031308 ? 12.92 * x : 1.055 * Math.min(1, x) ** (1 / 2.4) - 0.055);
const surfaces = [[0.6, 0.4, 0.3], [0.35, 0.2, 0.14], [0.8, 0.8, 0.8], [0.4, 0.4, 0.4], [0.2, 0.3, 0.6], [0.2, 0.5, 0.2]];

// Colored blocks under one light for each frame. The left 16 pixels are a gray wall that `wall` lights in all frames.
async function clip(name, light, wall = null) {
  const data = Buffer.alloc(width * height * 3 * count);
  let at = 0;
  for (let frame = 0; frame < count; frame += 1) {
    for (let y = 0; y < height; y += 1) {
      for (let x = 0; x < width; x += 1) {
        const onWall = wall && x < 16;
        const surface = onWall ? [0.5, 0.5, 0.5] : surfaces[((x >> 4) + (y >> 4)) % surfaces.length];
        const color = onWall ? wall : light(frame);
        for (let c = 0; c < 3; c += 1) data[at++] = encoded(surface[c] * color[c] * (0.3 + 0.7 * y / height));
      }
    }
  }
  const raw = join(root, name + '.rgb');
  const path = join(root, name + '.mp4');
  await writeFile(raw, data);
  await exec('ffmpeg', ['-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', width + 'x' + height, '-r', '16', '-i', raw,
    '-vf', 'scale=out_color_matrix=bt709', '-c:v', 'libx264', '-crf', '4', '-pix_fmt', 'yuv420p',
    '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709', path]);
  return path;
}

async function correct(path, mode) {
  const info = await probe('ffprobe', path, signal);
  const automatic = await automaticSettings('ffmpeg', path, info, signal);
  const output = path + '.' + mode + '.mp4';
  // The values go through the same check as values from the sliders.
  await encode('ffmpeg', path, output, info, settings(automatic.settings[mode]), signal);
  return { automatic, output };
}

// The mean color of a region for each frame.
async function means(path, region = 'crop=8:32:4:16') {
  const { stdout } = await exec('ffmpeg', ['-v', 'error', '-i', path, '-vf', region + ',scale=1:1:flags=area,format=rgb24', '-f', 'rawvideo', 'pipe:1'],
    { encoding: 'buffer' });
  return Array.from({ length: stdout.length / 3 }, (_, i) => [...stdout.subarray(i * 3, i * 3 + 3)]);
}
const cast = ([r, g, b]) => r - (g + b) / 2;
const whole = 'crop=iw:ih:0:0';

try {
  const red = [1, 0.3, 0.2];
  const steady = await clip('steady', () => red);
  const before = cast((await means(steady, whole))[0]);
  const left = {};
  for (const mode of ['Natural', 'Balanced', 'Aggressive']) {
    const { automatic, output } = await correct(steady, mode);
    assert.match(automatic.reasons.join(' '), /red cast/);
    left[mode] = cast((await means(output, whole))[0]);
  }
  assert.ok(left.Natural < before * 0.75, 'Natural removes a part of the red: ' + JSON.stringify({ before, left }));
  assert.ok(left.Balanced < left.Natural - 3 && left.Aggressive < left.Balanced - 3, 'Each mode removes more red: ' + JSON.stringify(left));
  assert.ok(left.Aggressive > -10, 'The picture does not turn cyan.');

  // Normal light: nothing changes. The filter for the sliders makes pure red gray, so it must not run at zero.
  const normal = await clip('normal', () => [1, 0.95, 0.9]);
  const untouched = await correct(normal, 'Aggressive');
  assert.deepEqual(untouched.automatic.settings, { Natural: neutral, Balanced: neutral, Aggressive: neutral });
  assert.equal(untouched.automatic.confidence, 'High');
  const { stdout: pure } = await exec('ffmpeg', ['-v', 'error', '-f', 'lavfi', '-i', 'color=c=red:s=16x16', '-frames:v', '1',
    '-vf', filterGraph({ video: {} }, neutral, false) + ',scale=1:1,format=rgb24', '-f', 'rawvideo', 'pipe:1'], { encoding: 'buffer' });
  assert.ok(pure[0] > 200 && pure[1] < 12, 'Pure red stays red: ' + [...pure]);

  // The red light pulses and a white flash fills some frames. The wall has the same light in all frames,
  // so it must have the same color in all corrected frames. Different settings in each frame would make it flicker.
  const pulsing = await clip('pulsing', (frame) => (frame % 8 === 7 ? [1, 1, 1] : red.map((v) => v * (0.35 + 0.6 * Math.abs(Math.sin(frame))))), red);
  const pulsed = await correct(pulsing, 'Balanced');
  const wall = await means(pulsed.output);
  assert.equal(wall.length, count);
  for (const c of [0, 1, 2]) {
    const values = wall.map((color) => color[c]);
    assert.ok(Math.max(...values) - Math.min(...values) <= 3, 'The wall does not flicker: ' + values);
  }
  assert.ok(cast(wall[0]) < cast((await means(pulsing))[0]) * 0.75, 'The flash does not stop the correction.');
  assert.equal(pulsed.automatic.confidence, 'Low');
  assert.match(pulsed.automatic.reasons.join(' '), /light changes/i);

  // Red light in a small part of the video: a fixed correction would damage the rest.
  const partly = await clip('partly', (frame) => (frame < 8 ? red : [1, 0.95, 0.9]));
  const mostly = await correct(partly, 'Natural');
  assert.deepEqual(mostly.automatic.settings.Natural, neutral);
  assert.equal(mostly.automatic.confidence, 'Low');

  // A dark start does not count, and a black video has nothing to measure.
  const late = await clip('late', (frame) => (frame < 20 ? [0, 0, 0] : red));
  assert.ok((await correct(late, 'Natural')).automatic.settings.Natural.red < 0);
  const black = await clip('black', () => [0, 0, 0]);
  const dark = await correct(black, 'Natural');
  assert.deepEqual(dark.automatic.settings.Natural, neutral);
  assert.equal(dark.automatic.confidence, 'Low');

  // One frame is enough.
  const single = join(root, 'single.mp4');
  await exec('ffmpeg', ['-v', 'error', '-i', steady, '-frames:v', '1', '-c:v', 'libx264', single]);
  assert.ok((await correct(single, 'Natural')).automatic.settings.Natural.red < 0);

  assert.deepEqual(settings({ automatic: 'Balanced', start: 2 }), { automatic: 'Balanced', start: 2 });
  assert.throws(() => settings({ automatic: 'Other' }), /Invalid/);
} finally {
  await rm(root, { recursive: true, force: true });
}
