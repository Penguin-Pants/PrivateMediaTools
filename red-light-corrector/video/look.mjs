// The correction in JavaScript: the colorbalance filter of FFmpeg with pl=1, and then the saturation. Input and output are 0 to 1.
// Source: libavfilter/vf_colorbalance.c. filterGraph in transcode.mjs sets the same shadow and highlight shares.
export const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

function hue(n, h, s, l) {
  const k = (n + h / 30) % 12;
  return clamp(l - s * Math.min(l, 1 - l) * Math.max(Math.min(k - 3, 9 - k, 1), -1), 0, 1);
}

function balanced(source, values) {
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
  return [hue(0, h, s, l), hue(8, h, s, l), hue(4, h, s, l)];
}

export function corrected(source, values) {
  const color = values.red || values.green || values.blue ? balanced(source, values) : source;
  const y = 0.2126 * color[0] + 0.7152 * color[1] + 0.0722 * color[2];
  return color.map((c) => clamp(y + (c - y) * values.saturation, 0, 1));
}
