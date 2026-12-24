import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdtemp, readdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { promisify } from 'node:util';
import { correctedHdr, sdrColor } from '../video/hdr.mjs';
import { corrected } from '../video/look.mjs';
import { encode, probe } from '../video/transcode.mjs';

const exec = promisify(execFile);
const signal = AbortSignal.timeout(300000);
const neutral = { red: 0, green: 0, blue: 0, saturation: 1 };
const correction = { red: -0.2, green: 0.06, blue: 0.08, saturation: 0.85 };
const difference = (a, b) => Math.max(...a.map((value, i) => Math.abs(value - b[i])));
const bytes = (color) => color.map((value) => Math.round(value * 255));

// The SDR colors agree with zscale (zimg) and tonemap=mobius:desat=0 of FFmpeg.
for (const [source, expected] of [[[0xbf, 0x59, 0x4d], [240, 55, 75]], [[0x99, 0xb3, 0x4d], [156, 228, 65]], [[0x4d, 0x66, 0xe6], [0, 86, 247]],
  [[0xf2, 0x1a, 0x0d], [254, 0, 0]], [[0x80, 0x80, 0x80], [185, 185, 185]], [[255, 255, 255], [255, 255, 255]]]) {
  const color = bytes(sdrColor(source.map((value) => value / 255), 'arib-std-b67'));
  assert.ok(difference(color, expected) <= 2, JSON.stringify({ source, color, expected }));
}

const steps = [0, 0.2, 0.4, 0.6, 0.8, 0.95];
for (const transfer of ['arib-std-b67', 'smpte2084']) {
  for (const r of steps) for (const g of steps) for (const b of steps) {
    const preview = corrected(sdrColor([r, g, b], transfer), correction);
    const result = correctedHdr([r, g, b], transfer, correction);
    assert.ok(result.every((value) => value >= 0 && value <= 1));
    assert.ok(difference(bytes(sdrColor(result, transfer)), bytes(preview)) <= 8, 'The export looks like the preview: ' + [transfer, r, g, b]);
  }
}

// Color blocks of an HDR video in red light. The last one is a white lamp far above the SDR range.
const blocks = [[0.62, 0.38, 0.33], [0.5, 0.3, 0.26], [0.75, 0.45, 0.4], [0.4, 0.2, 0.18], [0.7, 0.6, 0.5], [0.3, 0.3, 0.45], [0.55, 0.25, 0.35], [0.93, 0.93, 0.93]];
const width = 320;
const height = 90;
const root = await mkdtemp(join(tmpdir(), 'rlc hdr, it\'s-'));

async function blockColors(path, count = blocks.length) {
  const { stdout } = await exec('ffmpeg', ['-v', 'error', '-i', path, '-frames:v', '1', '-vf',
    'scale=flags=accurate_rnd+full_chroma_int+full_chroma_inp,format=rgb48le', '-f', 'rawvideo', 'pipe:1'], { encoding: 'buffer', maxBuffer: 1e8 });
  return Array.from({ length: count }, (_, i) => [0, 1, 2].map((c) => stdout.readUInt16LE(((height / 2) * width + i * 40 + 20) * 6 + c * 2) / 65535));
}

try {
  for (const transfer of ['arib-std-b67', 'smpte2084']) {
    const row = Buffer.alloc(blocks.length * 6);
    blocks.flat().forEach((value, i) => row.writeUInt16LE(Math.round(value * 65535), i * 2));
    await writeFile(join(root, 'blocks.rgb'), row);
    const source = join(root, transfer + '.mp4');
    await exec('ffmpeg', ['-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb48le', '-s', '8x1', '-i', join(root, 'blocks.rgb'),
      '-vf', 'scale=' + width + ':' + height + ':flags=neighbor:out_color_matrix=bt2020:out_range=tv,loop=11:1,format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=' + transfer, '-r', '12',
      '-c:v', 'libx265', '-crf', '4', '-x265-params', 'log-level=error', '-tag:v', 'hvc1',
      '-color_primaries', 'bt2020', '-color_trc', transfer, '-colorspace', 'bt2020nc', '-color_range', 'tv', source]);
    const info = await probe('ffprobe', source, signal);
    assert.equal(info.hdr, true);
    const before = await blockColors(source);

    const preview = join(root, 'preview.mp4');
    await encode('ffmpeg', source, preview, info, null, signal, { preview: true });
    const { video: shown } = await probe('ffprobe', preview, signal);
    assert.deepEqual([shown.codec_name, shown.pix_fmt, shown.color_transfer, shown.color_primaries], ['h264', 'yuv420p', 'bt709', 'bt709']);
    const original = await blockColors(preview);
    original.forEach((color, i) => assert.ok(difference(bytes(color), bytes(sdrColor(before[i], transfer))) <= 5, 'The preview shows the SDR colors.'));

    const output = join(root, 'export.mp4');
    await encode('ffmpeg', source, output, info, correction, signal);
    const { video } = await probe('ffprobe', output, signal);
    assert.deepEqual([video.codec_name, video.codec_tag_string, video.pix_fmt, video.color_transfer, video.color_primaries, video.color_space, video.color_range],
      ['hevc', 'hvc1', 'yuv420p10le', transfer, 'bt2020', 'bt2020nc', 'tv']);
    const after = await blockColors(output);
    after.forEach((color, i) => {
      const [exported, page] = [bytes(sdrColor(color, transfer)), bytes(corrected(original[i], correction))];
      // PQ has larger steps between the entries of the color table.
      assert.ok(difference(exported, page) <= (transfer === 'smpte2084' ? 12 : 8), 'The export matches the preview: ' + JSON.stringify({ transfer, i, exported, page }));
    });
    assert.ok(before[0][0] - after[0][0] > 0.02, 'The export has less red.');
    assert.ok(difference(before.at(-1), after.at(-1)) < 0.03, 'The lamp stays as bright as in the original: ' + after.at(-1));

    // Without a correction, the colors of the original stay.
    const same = join(root, 'same.mp4');
    await encode('ffmpeg', source, same, info, neutral, signal);
    (await blockColors(same)).forEach((color, i) => assert.ok(difference(color, before[i]) < 0.006));
    await Promise.all([preview, output, same].map((path) => rm(path)));
  }
  assert.deepEqual((await readdir(root)).sort(), ['arib-std-b67.mp4', 'blocks.rgb', 'smpte2084.mp4'], 'The color table is removed.');
} finally {
  await rm(root, { recursive: true, force: true });
}
