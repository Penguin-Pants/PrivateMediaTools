import '../src/correction.js';
import { readFrame } from './transcode.mjs';

const { analyze, apply, modes } = globalThis.RlcCorrection;
const frames = 16;
const side = 64;
const neutral = { red: 0, green: 0, blue: 0, saturation: 1 };
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

// The colorbalance filter of FFmpeg with pl=1, and then the saturation. Input and output are 0 to 1.
// Source: libavfilter/vf_colorbalance.c. filterGraph in transcode.mjs sets the same shadow and highlight shares.
function hue(n, h, s, l) {
  const k = (n + h / 30) % 12;
  return clamp(l - s * Math.min(l, 1 - l) * Math.max(Math.min(k - 3, 9 - k, 1), -1), 0, 1);
}

function filtered(source, values) {
  const high = Math.max(...source);
  const low = Math.min(...source);
  const sum = high + low;
  const shadows = clamp((0.333 - sum) * 4 + 0.5, 0, 1) * 0.7;
  const middle = clamp((sum - 0.333) * 4 + 0.5, 0, 1) * clamp((0.667 - sum) * 4 + 0.5, 0, 1) * 0.7;
  const lights = clamp((sum - 0.667) * 4 + 0.5, 0, 1) * 0.7;
  const weight = shadows * 0.55 + middle + lights * 0.7;
  const [r, g, b] = [values.red, values.green, values.blue].map((value, i) => clamp(source[i] + value * weight, 0, 1));
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const range = max - min;
  let h = 0;
  if (range) h = 60 * (max === r ? (g - b) / range : max === g ? 2 + (b - r) / range : 4 + (r - g) / range);
  if (h < 0) h += 360;
  const l = sum / 2;
  const s = max === 1 || min === 0 ? 0 : range / (1 - Math.abs(2 * l - 1));
  const color = [hue(0, h, s, l), hue(8, h, s, l), hue(4, h, s, l)];
  const y = 0.2126 * color[0] + 0.7152 * color[1] + 0.0722 * color[2];
  return color.map((c) => clamp(y + (c - y) * values.saturation, 0, 1));
}

// Finds the slider values that come nearest to the photo correction of the same pixels.
function sliders(pixels, recipe) {
  if (recipe.desaturate === 0 && recipe.gains.every((gain) => gain === 1)) return neutral;
  const step = Math.max(1, Math.floor(pixels.length / 4 / 1500)) * 4;
  const source = [];
  for (let i = 0; i < pixels.length; i += step) source.push(...pixels.subarray(i, i + 4));
  const target = Uint8ClampedArray.from(source);
  apply(target, recipe);
  const colors = [];
  for (let i = 0; i < source.length; i += 4) colors.push([source, target].map((data) => [0, 1, 2].map((c) => data[i + c] / 255)));
  const error = (values) => {
    let total = 0;
    for (const [from, to] of colors) {
      const color = filtered(from, values);
      for (let c = 0; c < 3; c += 1) total += (color[c] - to[c]) ** 2;
    }
    return total;
  };
  // The filter makes a pixel gray when a channel is exactly 0 or 1. Red light has many such pixels, and noise would
  // switch them between gray and red. The limits next to zero move these channels away from 0 and 1.
  const limits = { red: [-50, -3], green: [3, 50], blue: [3, 50], saturation: [0, 100] };
  let best = { red: -12, green: 3, blue: 4, saturation: 90 };
  const values = (hundredths) => Object.fromEntries(Object.entries(hundredths).map(([key, value]) => [key, value / 100]));
  let lowest = error(values(best));
  for (let size = 16; size >= 1;) {
    let better = false;
    for (const key of Object.keys(best)) {
      for (const change of [size, -size]) {
        const next = { ...best, [key]: clamp(best[key] + change, ...limits[key]) };
        const result = error(values(next));
        if (result < lowest) {
          best = next;
          lowest = result;
          better = true;
        }
      }
    }
    if (!better) size /= 2;
  }
  return values(best);
}

function hasLight(pixels) {
  let visible = 0;
  for (let i = 0; i < pixels.length; i += 4) if (Math.max(pixels[i], pixels[i + 1], pixels[i + 2]) >= 24) visible += 1;
  return visible >= pixels.length / 4 * 0.05;
}

// One set of values for the full video. Values that follow the light from frame to frame would make the color flicker.
export async function automaticSettings(command, input, info, signal) {
  const lit = [];
  for (let i = 0; i < frames; i += 1) {
    // Uneven steps, because even steps can miss a light that flashes at a steady rate. A video with one frame has only time 0.
    const time = (i + (i * 0.618) % 1) / frames * info.duration;
    const pixels = await readFrame(command, input, info, time, side, signal);
    if (pixels.length && hasLight(pixels)) lit.push(pixels);
  }
  const red = lit.filter((pixels) => analyze(pixels).Natural.cast);
  const mostlyRed = red.length > 0 && red.length * 2 >= lit.length;
  const pixels = Uint8ClampedArray.from(Buffer.concat(mostlyRed ? red : lit));
  const recipes = analyze(pixels);
  let { confidence, reasons } = recipes.Natural;
  if (red.length && red.length < lit.length) {
    confidence = 'Low';
    reasons = ['The light changes: ' + red.length + ' of ' + lit.length + ' checked frames have a red cast. '
      + (mostlyRed ? 'The correction fits the red frames.' : 'The color does not change, because a correction would damage the other frames.'),
    ...(mostlyRed ? reasons : [])];
  }
  const correct = red.length === 0 || mostlyRed;
  return {
    settings: Object.fromEntries(modes.map((mode) => [mode, correct ? sliders(pixels, recipes[mode]) : neutral])),
    confidence,
    reasons,
  };
}
