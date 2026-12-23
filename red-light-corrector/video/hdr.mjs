import { clamp, corrected } from './look.mjs';

// HDR videos. The correction works on SDR colors from 0 to 1, and the live preview shows SDR. So an HDR color goes to SDR,
// gets the correction, and goes back to HDR with the exact reverse steps. The HDR export then looks like the preview,
// and it keeps the bright highlights. FFmpeg applies the result as a color table (lut3d filter).

const cube = 65;
// Brightness 1 is 100 nits. HLG is for a display with 1000 nits, and PQ goes up to 10000 nits.
const peaks = { 'arib-std-b67': 10, smpte2084: 100 };
const to709 = [[1.660491, -0.587641, -0.07285], [-0.12455, 1.1329, -0.00835], [-0.018151, -0.100579, 1.11873]];
const to2020 = [[0.627404, 0.329283, 0.043313], [0.069097, 0.91954, 0.011362], [0.016391, 0.088013, 0.895595]];
const multiply = (matrix, color) => matrix.map((row) => row[0] * color[0] + row[1] * color[1] + row[2] * color[2]);
const luma2020 = ([r, g, b]) => 0.2627 * r + 0.678 * g + 0.0593 * b;

// ITU-R BT.2100. HLG has a system gamma of 1.2 at 1000 nits.
const hlg = { a: 0.17883277, b: 0.28466892, c: 0.55991073 };
const pq = { m1: 2610 / 16384, m2: 2523 / 32, c1: 3424 / 4096, c2: 2413 / 128, c3: 2392 / 128 };

function toLight(signal, transfer) {
  if (transfer === 'smpte2084') {
    return signal.map((value) => {
      const power = value ** (1 / pq.m2);
      return 100 * (Math.max(0, power - pq.c1) / (pq.c2 - pq.c3 * power)) ** (1 / pq.m1);
    });
  }
  const scene = signal.map((value) => (value <= 0.5 ? value ** 2 / 3 : (Math.exp((value - hlg.c) / hlg.a) + hlg.b) / 12));
  const gain = 10 * luma2020(scene) ** 0.2;
  return scene.map((value) => value * gain);
}

function toSignal(light, transfer) {
  if (transfer === 'smpte2084') {
    return light.map((value) => {
      const power = clamp(value / 100, 0, 1) ** pq.m1;
      return ((pq.c1 + pq.c2 * power) / (1 + pq.c3 * power)) ** pq.m2;
    });
  }
  const color = light.map((value) => Math.max(0, value) / 10);
  const y = luma2020(color);
  const gain = y > 0 ? y ** (-0.2 / 1.2) : 0;
  return color.map((value) => {
    const scene = Math.min(1, value * gain);
    return scene <= 1 / 12 ? Math.sqrt(3 * scene) : hlg.a * Math.log(12 * scene - hlg.b) + hlg.c;
  });
}

// The mobius curve of the FFmpeg tonemap filter: no change up to 0.3, and then it brings the peak down to 1.
const knee = 0.3;
function curve(peak) {
  const a = -(knee ** 2) * (peak - 1) / (knee ** 2 - 2 * knee + peak);
  const b = (knee ** 2 - 2 * knee * peak + peak) / (peak - 1);
  return { a, b, scale: (b * b + 2 * b * knee + knee * knee) / (b - a) };
}
const curves = Object.fromEntries(Object.entries(peaks).map(([transfer, peak]) => [transfer, curve(peak)]));

const scaled = (color, from, to) => (from > 0 ? color.map((value) => value * to / from) : color);
const power = (value, exponent) => Math.sign(value) * Math.abs(value) ** exponent;

// A color outside the SDR range has a part below 0. The color table needs that part, because FFmpeg computes the colors between its entries.
export function toSdr(signal, transfer) {
  const { a, b, scale } = curves[transfer];
  const color = multiply(to709, toLight(signal, transfer));
  const high = Math.max(...color);
  return scaled(color, high, high <= knee ? high : scale * (high + a) / (high + b)).map((value) => power(value, 1 / 2.4));
}

function fromSdr(sdr, transfer) {
  const { a, b, scale } = curves[transfer];
  const color = sdr.map((value) => power(value, 2.4));
  const high = Math.max(...color);
  const light = scaled(color, high, high <= knee ? high : (scale * a - high * b) / (high - scale));
  return toSignal(multiply(to2020, light), transfer);
}

export const sdrColor = (signal, transfer) => toSdr(signal, transfer).map((value) => clamp(value, 0, 1));

export function correctedHdr(signal, transfer, correction) {
  const wide = toSdr(signal, transfer);
  const result = corrected(wide.map((value) => clamp(value, 0, 1)), correction);
  // SDR cannot show the part below 0. Keep it only while the correction leaves that channel near 0. Otherwise the preview is wrong.
  return fromSdr(result.map((value, i) => value + Math.min(0, wide[i]) * Math.max(0, 1 - value / 0.02)), transfer);
}

// A .cube file for the lut3d filter. Red changes first.
export function colorTable(change) {
  const lines = ['LUT_3D_SIZE ' + cube];
  for (let i = 0; i < cube ** 3; i += 1) {
    const color = [i % cube, Math.floor(i / cube) % cube, Math.floor(i / cube ** 2)].map((value) => value / (cube - 1));
    lines.push(change(color).map((value) => value.toFixed(6)).join(' '));
  }
  return lines.join('\n') + '\n';
}
