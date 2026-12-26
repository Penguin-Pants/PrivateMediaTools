'use strict';

const assert = require('node:assert/strict');
const { execFile } = require('node:child_process');
const { request } = require('node:http');
const { mkdir, mkdtemp, readFile, readdir, rm, stat, utimes, writeFile } = require('node:fs/promises');
const { tmpdir } = require('node:os');
const { join, resolve } = require('node:path');
const { pathToFileURL } = require('node:url');
const { setTimeout: delay } = require('node:timers/promises');
const { promisify } = require('node:util');
const { chromium } = require('playwright');
const { phoneExif, withExif } = require('./fixtures.cjs');
const exec = promisify(execFile);

// ExifTool is only a test dependency. It reads the result independently of the code under test.
async function descriptiveTags(path) {
  const { stdout } = await exec('exiftool', ['-j', '-G1', '-a', '-s', '-n', path]);
  return Object.fromEntries(Object.entries(JSON.parse(stdout)[0]).filter(([name]) => /^(Keys|UserData|ItemList|XMP)/.test(name)
    || /^(QuickTime|Track\d+):.*(Create|Modify)Date$/.test(name)));
}

async function streams(path) {
  const { stdout } = await exec('ffprobe', ['-v', 'error', '-show_format', '-show_streams', '-show_chapters', '-show_packets',
    '-show_data_hash', 'sha256', '-of', 'json', path]);
  const data = JSON.parse(stdout);
  return {
    ...data,
    data: data.packets.filter((packet) => packet.codec_type === 'data').map((packet) => [packet.pts_time, packet.duration_time, packet.data_hash]),
  };
}

// An iPhone-like clip: rotated picture, location, camera, dates, chapters, a time code track and a tag with an unknown name.
async function describedClip(root, source) {
  const chapters = join(root, 'chapters.txt');
  const base = join(root, 'base.mov');
  const path = join(root, 'described.mov');
  await writeFile(chapters, ';FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=900\ntitle=First\n'
    + '[CHAPTER]\nTIMEBASE=1/1000\nSTART=900\nEND=2000\ntitle=Second\n');
  await exec('ffmpeg', ['-v', 'error', '-i', source, '-i', chapters, '-map', '0', '-map_chapters', '1', '-c', 'copy',
    '-metadata:s:a:0', 'language=fra', base]);
  await exec('ffmpeg', ['-v', 'error', '-display_rotation', '90', '-i', base, '-map', '0:v', '-map', '0:a', '-c', 'copy',
    '-timecode', '01:02:03:04', path]);
  const config = join(root, 'exiftool.config');
  await writeFile(config, "%Image::ExifTool::UserDefined = ('Image::ExifTool::QuickTime::Keys' => {"
    + "'custom.thing' => { Name => 'CustomThing', Writable => 'string' } }); 1;\n");
  await exec('exiftool', ['-config', config, '-q', '-overwrite_original', '-Keys:CustomThing=hello', '-Keys:Make=Apple', '-Keys:Model=iPhone 15 Pro',
    '-Keys:GPSCoordinates=48.8584, 2.2945, 35', '-Keys:CreationDate=2024:05:06 09:08:09+02:00', '-Keys:LocationAccuracyHorizontal=4.5',
    '-UserData:Comment=Party', '-ItemList:Title=Red room', '-XMP-dc:Subject=red',
    '-QuickTime:CreateDate=2024:05:06 07:08:09', '-QuickTime:ModifyDate=2024:05:07 01:02:03',
    '-Track1:TrackCreateDate=2024:05:06 07:08:10', '-Track1:TrackModifyDate=2024:05:06 07:08:11',
    '-Track1:MediaCreateDate=2024:05:06 07:08:12', '-Track2:MediaModifyDate=2024:05:06 07:08:13', path]);
  return path;
}

async function test() {
  const root = await mkdtemp(join(tmpdir(), 'rlc-video-test-'));
  const work = join(root, 'sessions');
  await mkdir(work);
  const assetsRoot = resolve(__dirname, '../dist/red-light-corrector');
  const { startVideoServer } = await import(pathToFileURL(join(assetsRoot, 'video/server.mjs')));
  const source = join(root, 'red.mp4');
  const pcm = join(root, 'red.mov');
  const hdr = join(root, 'hdr.mp4');
  const bars = join(root, 'bars.mp4');
  const outputFolder = join(root, 'saved');
  let server;
  let browser;
  try {
    await exec('ffmpeg', ['-v', 'error', '-f', 'lavfi', '-i', 'color=c=0xa83922:s=160x96:r=12',
      '-f', 'lavfi', '-i', 'sine=frequency=880:sample_rate=48000', '-t', '2', '-threads', '2',
      '-c:v', 'libx264', '-c:a', 'aac', '-pix_fmt', 'yuv420p',
      '-metadata', 'creation_time=2024-05-06T05:08:09Z', source]);
    await exec('ffmpeg', ['-v', 'error', '-i', source, '-c:v', 'copy', '-c:a', 'pcm_s16le', '-map_metadata', '-1', pcm]);
    await utimes(pcm, 1600000000, 1600000000);
    await exec('ffmpeg', ['-v', 'error', '-f', 'lavfi', '-i', 'color=c=0xa83922:s=160x96:r=12',
      '-t', '1', '-threads', '2', '-c:v', 'libx265', '-pix_fmt', 'yuv420p10le', '-tag:v', 'hvc1',
      '-x265-params', 'pools=none:frame-threads=1:log-level=error:colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc',
      '-movflags', '+write_colr', hdr]);
    // 16 still color blocks under red light.
    const blocks = Buffer.concat([[222, 92, 70], [180, 60, 44], [140, 40, 30], [96, 28, 22], [240, 130, 104], [60, 18, 14], [200, 110, 60], [150, 52, 90],
      [230, 150, 130], [120, 70, 60], [190, 40, 40], [80, 50, 60], [170, 90, 40], [210, 70, 90], [110, 30, 50], [250, 180, 150]].map((color) => Buffer.from(color)));
    await writeFile(join(root, 'blocks.rgb'), blocks);
    await exec('ffmpeg', ['-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', '8x2', '-i', join(root, 'blocks.rgb'),
      '-vf', 'scale=320:180:flags=neighbor:out_color_matrix=bt709,loop=24:1,format=yuv420p', '-c:v', 'libx264', '-crf', '4', '-r', '12',
      '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709', bars]);
    server = await startVideoServer({ assetsRoot, tempRoot: work, outputFolder });
    const { origin } = server;
    const headers = { Origin: origin, 'X-RLC-Video': '1' };
    const body = await readFile(source);
    const rejected = await fetch(origin + '/api/export', { method: 'POST', body });
    assert.equal(rejected.status, 403);
    assert.equal((await fetch(origin + '/api/save?name=a.jpg&date=1', { method: 'POST', body })).status, 403);
    for (const query of ['name=..%2Fa.jpg&date=1', 'name=a.exe&date=1', 'name=a.jpg', 'name=a.jpg&date=x']) {
      assert.equal((await fetch(origin + '/api/save?' + query, { method: 'POST', headers, body: 'x' })).status, 400, query);
    }
    const bad = await fetch(origin + '/api/export', { method: 'POST', headers, body: Buffer.from('not a video') });
    assert.equal(bad.status, 422);

    const partial = request(origin + '/api/export', {
      method: 'POST', headers: { ...headers, 'Content-Length': 1024 * 1024 },
    });
    const disconnected = new Promise((resolve) => partial.once('close', resolve));
    partial.on('error', () => {});
    partial.write('partial');
    try {
      for (let i = 0; i < 50; i += 1) {
        const [session] = await readdir(work);
        if ((await readdir(join(work, session))).length) break;
        await delay(20);
      }
      const busy = await fetch(origin + '/api/export', { method: 'POST', headers, body });
      assert.equal(busy.status, 409);
    } finally {
      partial.destroy();
      await disconnected;
    }
    for (let i = 0; i < 50; i += 1) {
      const [session] = await readdir(work);
      if (!(await readdir(join(work, session))).length) break;
      await delay(20);
    }
    const [session] = await readdir(work);
    assert.deepEqual(await readdir(join(work, session)), []);

    async function prepare(name, action, options) {
      const response = await fetch(origin + '/api/' + action, {
        method: 'POST', headers: { ...headers, 'X-RLC-Settings': JSON.stringify(options) },
        body: await readFile(name),
      });
      const result = await response.json();
      assert.equal(response.status, 200, result.error);
      return result;
    }

    const preview = await prepare(source, 'preview', { red: -0.32, start: 0.5 });
    assert.equal(preview.start, 0.5);
    const part = await fetch(origin + preview.original, { headers: { Range: 'bytes=0-15' } });
    assert.equal(part.status, 206);
    assert.equal((await part.arrayBuffer()).byteLength, 16);
    assert.equal(preview.corrected, null, 'the page draws the correction');
    assert.equal((await fetch(origin + '/api/media/' + preview.id + '/corrected')).status, 404);

    async function download(result, name) {
      const path = join(root, name);
      const response = await fetch(origin + result.download);
      assert.match(response.headers.get('content-disposition'), /^attachment/);
      await writeFile(path, Buffer.from(await response.arrayBuffer()));
      return path;
    }

    // Automatic values: the page gets them for all modes, and the same values as numbers give the same picture.
    const found = await prepare(source, 'preview', { automatic: 'Balanced' });
    assert.deepEqual(Object.keys(found.automatic.settings), ['Natural', 'Balanced', 'Aggressive']);
    assert.ok(found.automatic.settings.Balanced.red < 0);
    const measured = await prepare(source, 'export', { automatic: 'Balanced' });
    const repeated = await prepare(source, 'export', found.automatic.settings.Balanced);
    assert.equal(repeated.automatic, undefined);
    const [first, again] = await Promise.all([measured, repeated].map(async (result) => Buffer.from(await (await fetch(origin + result.corrected)).arrayBuffer())));
    assert.deepEqual(again, first);
    assert.ok((await prepare(hdr, 'preview', { automatic: 'Natural' })).automatic.settings.Natural.red < 0);
    const unknown = await fetch(origin + '/api/export', { method: 'POST', headers: { ...headers, 'X-RLC-Settings': '{"automatic":"x"}' }, body });
    assert.equal(unknown.status, 400);

    const clip = await prepare(pcm, 'clip', { red: -0.2, start: 1 });
    assert.deepEqual([clip.original, clip.download], [null, null]);
    const clipPath = join(root, 'clip.mp4');
    await writeFile(clipPath, Buffer.from(await (await fetch(origin + clip.corrected)).arrayBuffer()));
    const clipData = await streams(clipPath);
    assert.deepEqual(clipData.streams.map((stream) => stream.codec_type), ['video', 'audio']);
    assert.ok(Math.abs(Number(clipData.format.duration) - 1) < 0.2);
    assert.equal((await fetch(origin + '/api/media/' + clip.id + '/save?name=a.mp4&date=1', { method: 'POST', headers })).status, 404);

    const exported = await prepare(source, 'export', { red: -0.2 });
    assert.equal(exported.notes.copiedAudio, 1);
    const output = await download(exported, 'output.mp4');
    const audioSignatures = await Promise.all([source, output].map(async (path) => {
      const { stdout } = await exec('ffprobe', ['-v', 'error', '-select_streams', 'a', '-show_packets',
        '-show_data_hash', 'sha256', '-show_entries', 'packet=data_hash', '-of', 'csv=p=0', path]);
      return stdout;
    }));
    assert.equal(audioSignatures[0], audioSignatures[1]);
    const converted = await prepare(pcm, 'export', {});
    assert.equal(converted.notes.convertedAudio, 1);
    const kept10 = await prepare(hdr, 'export', { red: -0.2 });
    assert.match(kept10.notes.color, /HDR kept/);
    const [hdrStream] = (await streams(await download(kept10, 'hdr-kept.mp4'))).streams;
    assert.partialDeepStrictEqual(hdrStream, { codec_name: 'hevc', codec_tag_string: 'hvc1', pix_fmt: 'yuv420p10le', color_range: 'tv',
      color_primaries: 'bt2020', color_transfer: 'arib-std-b67', color_space: 'bt2020nc' });

    const described = await describedClip(root, source);
    const kept = await prepare(described, 'export', {});
    const keptPath = await download(kept, 'described.mp4');
    const expectedTags = await descriptiveTags(described);
    assert.equal(expectedTags['Keys:CustomThing'], 'hello');
    assert.equal(expectedTags['Keys:Make'], 'Apple');
    assert.deepEqual(await descriptiveTags(keptPath), expectedTags);
    assert.deepEqual(kept.notes.omitted, []);
    const [before, after] = [await streams(described), await streams(keptPath)];
    assert.deepEqual(after.chapters, before.chapters);
    assert.equal(before.data.length, 1);
    assert.deepEqual(after.data, before.data);
    assert.deepEqual(after.streams.map((stream) => stream.codec_type), before.streams.map((stream) => stream.codec_type));
    const formatTags = Object.fromEntries(Object.entries(before.format.tags).filter(([name]) => !/brand|minor_version/.test(name)));
    assert.equal(formatTags['com.apple.quicktime.make'], 'Apple');
    assert.partialDeepStrictEqual(after.format.tags, formatTags);
    assert.equal(after.streams[0].tags.timecode, '01:02:03:04');
    assert.equal(after.streams[1].tags.language, 'fra');
    // The pixels are already upright, so the old rotation must not come back.
    assert.deepEqual([after.streams[0].width, after.streams[0].height, after.streams[0].side_data_list], [96, 160, undefined]);
    await exec('ffmpeg', ['-v', 'error', '-xerror', '-i', keptPath, '-map', '0:v', '-map', '0:a', '-f', 'null', '-']);

    // The same clip with its time code track relabeled as an Apple timed metadata track, and a second video track.
    const timed = join(root, 'timed.mov');
    const relabeled = await readFile(described);
    for (const [marker, distance, label] of [['mhlrtmcd', 4, 'meta'], ['dhlrtmcd', 4, 'meta']]) {
      const at = relabeled.indexOf(marker);
      if (at >= 0) relabeled.write(label, at + distance, 'latin1');
    }
    const sampleEntry = relabeled.lastIndexOf('tmcd', relabeled.lastIndexOf('stts'));
    relabeled.write('mebx', sampleEntry, 'latin1');
    await writeFile(timed, relabeled);
    const timedPath = await download(await prepare(timed, 'export', {}), 'timed.mp4');
    const tagsOf = (data) => data.streams.map((stream) => stream.codec_tag_string);
    assert.ok(tagsOf(await streams(timed)).includes('mebx'));
    assert.ok(tagsOf(await streams(timedPath)).includes('mebx'));
    assert.deepEqual((await streams(timedPath)).data, (await streams(timed)).data);

    const twoVideos = join(root, 'two.mp4');
    await exec('ffmpeg', ['-v', 'error', '-i', source, '-map', '0:v', '-map', '0:v', '-map', '0:a', '-c', 'copy', twoVideos]);
    assert.deepEqual((await prepare(twoVideos, 'export', {})).notes.omitted, ['1 extra video track']);

    const clear = await fetch(origin + '/api/media/' + preview.id, { method: 'DELETE', headers });
    assert.equal(clear.status, 200);
    assert.equal((await fetch(origin + preview.original)).status, 404);

    browser = await chromium.launch({ executablePath: process.env.RLC_CHROMIUM_PATH });
    const context = await browser.newContext({ acceptDownloads: true });
    const requests = [];
    await context.route(/^https?:/i, (route) => {
      if (new URL(route.request().url()).origin === origin) return route.continue();
      requests.push(route.request().url());
      return route.abort();
    });
    const page = await context.newPage();
    await page.goto(origin);
    await page.getByRole('link', { name: 'Video' }).click();
    await page.locator('#video-files').setInputFiles(source);
    const dropped = await page.evaluate((base64) => {
      const transfer = new DataTransfer();
      const bytes = Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
      transfer.items.add(new File([bytes], 'red.mov', { type: 'video/quicktime' }));
      return !document.querySelector('.workspace').dispatchEvent(new DragEvent('drop', {
        dataTransfer: transfer, bubbles: true, cancelable: true,
      }));
    }, (await readFile(pcm)).toString('base64'));
    assert.equal(dropped, true);
    assert.equal(await page.locator('#videos li').count(), 2);
    await page.getByRole('button', { name: 'Select none' }).click();
    assert.equal(await page.locator('#videos input:checked').count(), 0);
    await page.getByRole('button', { name: 'Select all' }).click();
    assert.equal(await page.locator('#videos input:checked').count(), 2);
    // Automatic is the start value. The first video loads its live preview and its values without a click.
    const slider = page.locator('#video-red');
    const preset = (name) => page.locator('[data-preset="' + name + '"]');
    const pressed = (name) => preset(name).getAttribute('aria-pressed');
    const ready = () => page.locator('#video-status').filter({ hasText: 'Live preview ready.' }).waitFor();
    assert.equal(await pressed('auto-Natural'), 'true');
    await ready();
    const natural = Number(await slider.inputValue());
    assert.ok(natural < 0);
    await page.getByText('Dominant red cast detected.', { exact: false }).waitFor();
    await preset('auto-Aggressive').click();
    assert.ok(Number(await page.locator('#video-saturation').inputValue()) < 0.9, 'the other modes need no new preview');
    // A click on another video stops the preview that loads. A change by hand stays with its video.
    await page.locator('#videos button').nth(1).click();
    await page.locator('#videos button').first().click();
    await ready();
    assert.equal(await page.locator('#video-title').textContent(), 'red.mp4');
    // The same while the browser loads the preview file. The page must not stay busy.
    let release;
    const held = new Promise((resolve) => { release = resolve; });
    const asked = new Promise((resolve) => {
      void page.route(/\/original$/, async (route) => {
        resolve();
        await held;
        await route.continue().catch(() => {});
      }, { times: 1 });
    });
    await page.locator('#videos button').nth(1).click();
    await asked;
    await page.locator('#videos button').first().click();
    await ready();
    assert.equal(await page.getByRole('button', { name: 'Export checked' }).isEnabled(), true);
    release();
    await slider.fill('-0.25');
    assert.equal(await page.locator('#video-scope').inputValue(), 'clip');
    assert.equal(await pressed('Custom'), 'true');
    assert.match(await page.locator('#videos li').first().textContent(), /Override/);
    assert.doesNotMatch(await page.locator('#videos li').nth(1).textContent(), /Override/);
    await page.getByRole('button', { name: 'Use shared preset for this video' }).click();
    await page.locator('#video-scope').selectOption('shared');
    assert.equal(await pressed('auto-Aggressive'), 'true');
    await page.locator('#video-scope').selectOption('clip');
    await page.locator('#video-red').fill('-0.39');
    assert.match(await page.locator('#videos li').first().textContent(), /Override/);
    assert.match(await page.locator('#video-source').getAttribute('src'), /\/original$/);
    await page.locator('#video-destination').selectOption('downloads');
    await page.getByRole('button', { name: 'Export checked' }).click();
    await page.getByText('2 videos ready to download, 0 failed.', { exact: true }).waitFor();
    assert.deepEqual(await page.locator('#video-output a').allTextContents(), [
      'Download red_corrected.mp4', 'Download red_corrected_2.mp4',
    ]);
    const reports = await page.locator('#video-output li').allTextContents();
    assert.doesNotMatch(reports[0], /Automatic/);
    assert.match(reports[1], /Automatic: red -0\.\d\d, .*Confidence: /);
    const received = page.waitForEvent('download');
    await page.getByRole('link', { name: 'Download red_corrected.mp4', exact: true }).click();
    assert.equal((await received).suggestedFilename(), 'red_corrected.mp4');

    // The second clip has no capture date and came from memory, so its file date is the date of the drop.
    await page.locator('#videos input').nth(1).uncheck();
    await page.locator('#video-files').setInputFiles(pcm);
    await page.locator('#video-destination').selectOption('folder');
    await page.getByRole('button', { name: 'Export checked' }).click();
    await page.getByText('2 videos saved, 0 failed.', { exact: true }).waitFor();
    assert.deepEqual((await readdir(outputFolder)).sort(), ['red_corrected_3.mp4', 'red_corrected_4.mp4']);
    const dates = async (name) => Math.round((await stat(join(outputFolder, name))).mtimeMs);
    assert.equal(await dates('red_corrected_3.mp4'), Date.parse('2024-05-06T05:08:09Z'));
    assert.equal(await dates('red_corrected_4.mp4'), 1600000000000);

    // The picture shows each change without a new preview, and it looks the same as the exported video.
    let previews = 0;
    page.on('request', (sent) => { if (sent.url().endsWith('/api/preview')) previews += 1; });
    await page.locator('#video-files').setInputFiles(bars);
    await page.locator('#videos button').last().click();
    await ready();
    const colors = () => page.locator('#video-picture').evaluate((canvas) => {
      const copy = document.createElement('canvas');
      copy.width = 8;
      copy.height = 2;
      const context = copy.getContext('2d');
      for (let i = 0; i < 16; i += 1) {
        context.drawImage(canvas, (i % 8 + 0.25) * canvas.width / 8, ((i >> 3) + 0.25) * canvas.height / 2, canvas.width / 16, canvas.height / 4, i % 8, i >> 3, 1, 1);
      }
      return [...context.getImageData(0, 0, 8, 2).data].filter((_, i) => i % 4 !== 3);
    });
    const difference = (a, b) => Math.max(...a.map((value, i) => Math.abs(value - b[i])));
    await page.locator('[data-view="original"]').click();
    const plain = await colors();
    await page.locator('[data-view="corrected"]').click();
    const looks = {};
    for (const name of ['auto-Natural', 'auto-Aggressive', 'Balanced']) {
      await preset(name).click();
      looks[name] = await colors();
      assert.ok(difference(looks[name], plain) > 10, name + ' changes the picture');
    }
    assert.ok(difference(looks['auto-Natural'], looks['auto-Aggressive']) > 10);
    await page.keyboard.press('c');
    assert.deepEqual(await colors(), plain, 'C shows the original');
    await page.keyboard.press('c');
    assert.deepEqual(await colors(), looks.Balanced);
    await page.locator('[data-view="split"]').click();
    const split = await colors();
    const half = (values, right) => values.filter((_, i) => (Math.floor(i / 3) % 8 >= 4) === right);
    assert.deepEqual(half(split, false), half(plain, false));
    assert.deepEqual(half(split, true), half(looks.Balanced, true));
    await page.locator('[data-view="corrected"]').click();
    for (const [name, value] of [['red', -0.27], ['green', 0.12], ['blue', 0.09], ['saturation', 0.8]]) await page.locator('#video-' + name).fill(String(value));
    const custom = await colors();
    await preset('Natural').click();
    await preset('Custom').click();
    assert.deepEqual(await colors(), custom, 'Custom keeps the values of the sliders');
    assert.equal(previews, 1);
    // The settings go to a clip for a check. A later change marks the clip as old.
    await page.getByRole('button', { name: 'Apply to an 8-second clip' }).click();
    await page.getByText('8-second clip with the settings that you see').waitFor();
    await page.waitForFunction(() => document.querySelector('#video-clip').readyState > 0);
    await slider.fill('-0.2');
    await page.getByText('You changed the settings.', { exact: false }).waitFor();
    await slider.fill('-0.27');
    await page.getByText('8-second clip with the settings that you see').waitFor();
    assert.deepEqual(await readdir(outputFolder).then((names) => names.filter((name) => name.startsWith('bars'))), [], 'a clip is not saved');
    await page.getByRole('button', { name: 'Play', exact: true }).click();
    await page.getByRole('button', { name: 'Pause', exact: true }).waitFor();
    await page.waitForFunction(() => Number(document.querySelector('#video-time').value) > 0.1);
    await page.getByRole('button', { name: 'Pause', exact: true }).click();
    await page.getByRole('button', { name: 'Apply to the entire video' }).click();
    await page.getByText('1 videos saved, 0 failed.', { exact: true }).waitFor();
    const { stdout: exportedColors } = await exec('ffmpeg', ['-v', 'error', '-i', join(outputFolder, 'bars_corrected.mp4'), '-frames:v', '1', '-vf',
      'scale=flags=accurate_rnd+full_chroma_int+full_chroma_inp,format=rgb24', '-f', 'rawvideo', 'pipe:1'], { encoding: 'buffer' });
    const expectedColors = [];
    for (let i = 0; i < 16; i += 1) {
      const at = ((i >> 3) * 90 + 45) * 320 + (i % 8) * 40 + 20;
      expectedColors.push(...exportedColors.subarray(at * 3, at * 3 + 3));
    }
    assert.ok(difference(custom, expectedColors) <= 6, 'The preview matches the export: ' + JSON.stringify({ custom, expectedColors }));

    await page.getByRole('button', { name: 'Clear videos' }).click();
    await page.getByText('Videos cleared.', { exact: true }).waitFor();
    assert.equal(await page.locator('#videos li').count(), 0);

    await page.goto(origin);
    const pixels = await page.evaluate(() => {
      const canvas = document.createElement('canvas');
      canvas.width = 96;
      canvas.height = 56;
      canvas.getContext('2d').fillStyle = '#bc482c';
      canvas.getContext('2d').fillRect(0, 0, 96, 56);
      return canvas.toDataURL('image/jpeg').split(',')[1];
    });
    const phone = phoneExif(Buffer.concat([Buffer.from([255, 216]), Buffer.from('OLD PREVIEW')]));
    const photo = join(root, 'IMG_1.jpg');
    await writeFile(photo, withExif(Buffer.from(pixels, 'base64'), phone.tiff));
    await page.locator('#files').setInputFiles(photo);
    await page.waitForFunction(() => document.querySelector('#status').textContent.startsWith('Analysis complete.'));
    for (const name of ['IMG_1_natural.jpg', 'IMG_1_natural (2).jpg']) {
      await page.getByRole('button', { name: 'Save to folder' }).click();
      await page.locator('#export-log').filter({ hasText: name }).waitFor();
      await page.locator('#status', { hasText: /Export run complete\. 0 outputs failed\./ }).waitFor();
      const saved = await readFile(join(outputFolder, name));
      assert.ok(saved.includes(phone.note), 'The maker note must stay.');
      assert.equal(saved.includes('OLD PREVIEW'), false);
      assert.equal(await dates(name), Date.parse('2024-05-06T07:08:09.123+02:00'));
    }

    // A job: the launcher sends the folder. The pages open its files and save the result in the job.
    const job = join(root, 'Garden & party');
    for (const name of ['originals', 'edited', 'covered']) await mkdir(join(job, name), { recursive: true });
    const originals = { 'IMG_1.jpg': await readFile(photo), 'IMG_2.jpg': Buffer.from(pixels, 'base64'), 'red.mp4': body };
    for (const [name, data] of Object.entries(originals)) await writeFile(join(job, 'originals', name), data);
    await writeFile(join(job, 'covered/IMG_1.jpg'), 'old copy');
    const item = (id, name, kind, extra) => ({ id, kind, current: 'originals/' + name, covered: null, selected: true, status: 'new', boxes: [], ...extra });
    await writeFile(join(job, 'job.json'), JSON.stringify({ format: 'private-media-tools-job', version: 1, state: 'ready', items: [
      item('one', 'IMG_1.jpg', 'photo', { covered: 'covered/IMG_1.jpg', status: 'covered' }), item('two', 'IMG_2.jpg', 'photo'), item('clip', 'red.mp4', 'video'),
    ] }));
    const readItems = async () => JSON.parse(await readFile(join(job, 'job.json'), 'utf8')).items;
    const openJob = (from, folder = job) => fetch(origin + '/api/job', {
      method: 'POST', headers: { ...headers, Origin: from }, body: JSON.stringify({ folder }),
    });
    assert.equal((await openJob('https://example.com')).status, 403);
    assert.equal((await openJob(origin, root)).status, 409);
    const { job: id } = await (await openJob(origin)).json();
    await page.goto(origin + '/index.html?job=' + id);
    await page.getByText('Job: Garden & party').waitFor();
    await page.getByText('Analysis complete. 2 processed, 0 failed.').waitFor();
    await page.getByRole('checkbox', { name: 'Check IMG_1.jpg' }).check();
    await page.getByRole('checkbox', { name: 'Balanced' }).check();
    await page.getByRole('button', { name: 'Save to job' }).click();
    await page.locator('#status', { hasText: /Export run complete\. 0 outputs failed\./ }).waitFor();
    let items = await readItems();
    assert.partialDeepStrictEqual(items[0], { current: 'edited/IMG_1_natural.jpg', covered: null, status: 'new', boxes: [],
      corrected: { from: 'originals/IMG_1.jpg', to: 'edited/IMG_1_natural.jpg' } });
    assert.partialDeepStrictEqual(items[3], { kind: 'photo', made_from: 'one', current: 'edited/IMG_1_balanced.jpg', status: 'new',
      corrected: { from: 'originals/IMG_1.jpg', to: 'edited/IMG_1_balanced.jpg' } });
    assert.equal(items[1].current, 'originals/IMG_2.jpg');
    assert.deepEqual(await readdir(join(job, 'covered')), []);
    assert.equal(Math.round((await stat(join(job, 'edited/IMG_1_natural.jpg'))).mtimeMs), Date.parse('2024-05-06T07:08:09.123+02:00'));

    // A second correction after a new start uses the original again and replaces the first one.
    await page.goto(origin + '/index.html?job=' + id);
    await page.getByRole('checkbox', { name: 'Check IMG_1.jpg (saved as IMG_1_balanced.jpg)' }).waitFor();
    await page.getByRole('checkbox', { name: 'Check IMG_1.jpg (saved as IMG_1_natural.jpg)' }).check();
    await page.getByText('Analysis complete. 3 processed, 0 failed.').waitFor();
    await page.getByRole('checkbox', { name: 'Natural', exact: true }).uncheck();
    await page.getByRole('checkbox', { name: 'Aggressive' }).check();
    await page.getByRole('button', { name: 'Save to job' }).click();
    await page.locator('#status', { hasText: /Export run complete\. 0 outputs failed\./ }).waitFor();
    assert.deepEqual((await readdir(join(job, 'edited'))).sort(), ['IMG_1_aggressive.jpg', 'IMG_1_balanced.jpg']);

    await page.getByRole('link', { name: 'Video' }).click();
    await page.getByText('Job: Garden & party').waitFor();
    assert.equal(await page.getByRole('button', { name: 'Export checked' }).isDisabled(), true);
    await page.getByRole('checkbox', { name: 'Check red.mp4' }).check();
    await ready();
    await page.locator('#video-picture').waitFor();
    for (let run = 0; run < 2; run += 1) {
      await page.getByRole('button', { name: 'Export checked' }).click();
      await page.getByText('1 videos saved, 0 failed.', { exact: true }).waitFor();
      await page.locator('#video-output li').nth(run).filter({ hasText: 'Saved as' }).waitFor();
    }
    items = await readItems();
    assert.partialDeepStrictEqual(items[2], { status: 'new', boxes: null, corrected: { from: 'originals/red.mp4' } });
    assert.deepEqual((await readdir(join(job, 'edited'))).filter((name) => name.endsWith('.mp4')), [items[2].current.slice(7)]);
    assert.equal(Math.round((await stat(join(job, items[2].current))).mtimeMs), Date.parse('2024-05-06T05:08:09Z'));

    // Another tool changed the photo while this page was open.
    const conflict = await fetch(origin + '/api/save?' + new URLSearchParams({ name: 'a.jpg', date: 1, job: id, item: 'one', current: 'originals/IMG_1.jpg' }), {
      method: 'POST', headers, body: 'x',
    });
    assert.equal(conflict.status, 409);
    assert.match((await conflict.json()).error, /Another tool changed/);
    assert.equal((await fetch(origin + '/api/job/file?job=' + id + '&item=other')).status, 409);
    for (const [name, data] of Object.entries(originals)) assert.deepEqual(await readFile(join(job, 'originals', name)), data);
    assert.equal((await readdir(join(job, 'originals'))).length, 3);
    await page.goto(origin + '/index.html?job=closed');
    await page.getByText('This job is not open.').waitFor();

    // The pages ask for the folder of the originals before the first save or export. They save in a new subfolder there.
    // Outside root, because a folder holds the files of its subfolders too.
    const folderB = await mkdtemp(join(tmpdir(), 'rlc-folder-b-'));
    await writeFile(join(folderB, 'IMG_8.jpg'), await readFile(photo));
    let reply = null;
    let opened = 0;
    const { SaveFolder: Chooser } = await import(pathToFileURL(join(assetsRoot, 'video/savefolder.mjs')));
    const choosing = await startVideoServer({
      assetsRoot, tempRoot: work,
      saveFolder: new Chooser('page', { subfolder: 'redlightcorrector', file: join(root, 'page-choice.json'), window: async (title, start, { signal } = {}) => (opened += 1, reply === 'wait' ? new Promise((resolve) => signal?.addEventListener('abort', () => resolve(null))) : reply) }),
    });
    const second = await browser.newContext();
    try {
      const view = await second.newPage();
      await view.goto(choosing.origin + '/video.html');
      await view.locator('#video-files').setInputFiles(source);
      await view.getByText('red.mp4').first().waitFor();
      await view.locator('#video-destination').selectOption('folder');
      await view.getByRole('button', { name: 'Export checked' }).click();
      await view.getByText('No folder was chosen. Nothing was exported.', { exact: true }).waitFor();
      assert.equal(opened, 1);
      reply = folderB;
      await view.getByRole('button', { name: 'Export checked' }).click();
      await view.getByText('That folder does not hold red.mp4.', { exact: false }).waitFor();
      assert.equal(opened, 2);
      assert.equal(await stat(join(folderB, 'redlightcorrector')).then(() => true, () => false), false, 'a wrong folder gets no subfolder');
      reply = root;
      await view.getByRole('button', { name: 'Export checked' }).click();
      await view.getByText('1 videos saved, 0 failed.', { exact: true }).waitFor();
      assert.equal(opened, 3);
      assert.deepEqual(await readdir(join(root, 'redlightcorrector')), ['red_corrected.mp4']);

      await view.goto(choosing.origin + '/index.html');
      await view.getByText('Save to folder puts the corrected photos in the new folder redlightcorrector').waitFor();
      await view.locator('#files').setInputFiles(photo);
      await view.waitForFunction(() => document.querySelector('#status').textContent.startsWith('Analysis complete.'));
      await view.getByRole('button', { name: 'Save to folder' }).click();
      await view.locator('#status', { hasText: /Export run complete\. 0 outputs failed\./ }).waitFor();
      assert.equal(opened, 3, 'the folder of the video is the folder of the photo, so no new window');
      assert.deepEqual((await readdir(join(root, 'redlightcorrector'))).sort(), ['IMG_1_natural.jpg', 'red_corrected.mp4']);

      // A photo from another folder asks again. Closing the window stops the run and leaves the photo for Retry.
      await view.goto(choosing.origin + '/index.html');
      await view.locator('#files').setInputFiles(join(folderB, 'IMG_8.jpg'));
      await view.waitForFunction(() => document.querySelector('#status').textContent.startsWith('Analysis complete.'));
      reply = null;
      await view.getByRole('button', { name: 'Save to folder' }).click();
      await view.locator('#status', { hasText: /No folder was chosen\. Nothing was saved\./ }).waitFor();
      assert.equal(opened, 4);
      const mayLeave = () => view.evaluate(() => dispatchEvent(new Event('beforeunload', { cancelable: true })));
      assert.equal(await mayLeave(), false, 'a warning, because the photo is not saved');
      // The page names the wait for the window. Cancel closes the window, so Retry opens a new one.
      reply = 'wait';
      await view.getByRole('button', { name: 'Save to folder' }).click();
      await view.locator('#status', { hasText: /Waiting for the folder window\. Choose the folder that holds IMG_8\.jpg\./ }).waitFor();
      await view.getByRole('button', { name: 'Cancel' }).click();
      await view.locator('#status', { hasText: /Export cancelled\./ }).waitFor();
      reply = folderB;
      await view.getByRole('button', { name: 'Retry incomplete exports' }).click();
      await view.locator('#status', { hasText: /Export run complete\. 0 outputs failed\./ }).waitFor();
      assert.equal(opened, 6);
      assert.equal(await mayLeave(), true, 'no warning after the save');
      assert.deepEqual(await readdir(join(folderB, 'redlightcorrector')), ['IMG_8_natural.jpg']);
    } finally {
      await second.close();
      await choosing.stop();
      await rm(folderB, { recursive: true, force: true });
    }

    // Photos do not need FFmpeg.
    const photosOnly = await startVideoServer({ assetsRoot, tempRoot: work, outputFolder, ffmpeg: 'no-ffmpeg' });
    assert.equal(photosOnly.videoTools, false);
    const noVideo = await fetch(photosOnly.origin + '/api/export', { method: 'POST', headers: { ...headers, Origin: photosOnly.origin }, body });
    assert.equal(noVideo.status, 503);
    assert.match((await noVideo.json()).error, /FFmpeg/);
    await photosOnly.stop();

    // Files go in a new subfolder of the folder that holds the original. The user chooses that folder in a window.
    // Nothing is saved before that, and a page cannot set a path.
    const { SaveFolder } = await import(pathToFileURL(join(assetsRoot, 'video/savefolder.mjs')));
    const holder = join(root, 'holder');
    const empty = join(root, 'empty');
    await mkdir(holder);
    await mkdir(empty);
    await writeFile(join(holder, 'IMG_9.jpg'), 'pixels');
    await utimes(join(holder, 'IMG_9.jpg'), 1700000000, 1700000000);
    const original = new URLSearchParams({ from: 'IMG_9.jpg', size: 6, modified: 1700000000000 });
    let answer = null;
    let windows = 0;
    const ask = async () => { windows += 1; return answer; };
    const asking = await startVideoServer({
      assetsRoot, tempRoot: work, ffmpeg: 'no-ffmpeg',
      saveFolder: new SaveFolder('test', { subfolder: 'redlightcorrector', file: join(root, 'choice.json'), window: ask }),
    });
    try {
      const from = { Origin: asking.origin, 'X-RLC-Video': '1' };
      const post = (route, extra = '') => fetch(asking.origin + route + '?' + original + extra, { method: 'POST', headers: from, body: 'x' });
      assert.deepEqual(await (await fetch(asking.origin + '/api/output')).json(), { folder: null, fixed: null });
      assert.equal((await post('/api/save', '&name=a.jpg&date=1')).status, 409, 'no save before the user chooses a folder');
      assert.deepEqual(await (await post('/api/output/check')).json(), { folder: null });
      assert.equal((await fetch(asking.origin + '/api/output/choose?' + original, { method: 'POST' })).status, 403);
      assert.equal(windows, 0, 'another site cannot open the window');
      assert.deepEqual(await (await post('/api/output/choose')).json(), { folder: null, reason: 'closed' });
      answer = empty;
      assert.deepEqual(await (await post('/api/output/choose')).json(), { folder: null, reason: 'wrong' });
      assert.equal((await post('/api/save', '&name=a.jpg&date=1')).status, 409, 'a folder that does not hold the file is not used');
      answer = holder;
      const output = join(holder, 'redlightcorrector');
      assert.deepEqual(await (await post('/api/output/choose')).json(), { folder: output });
      assert.deepEqual(await (await post('/api/output/check')).json(), { folder: output });
      assert.equal((await post('/api/save', '&name=a.jpg&date=1')).status, 200);
      assert.equal(await readFile(join(output, 'a.jpg'), 'utf8'), 'x');
      assert.deepEqual(await readdir(holder), ['IMG_9.jpg', 'redlightcorrector'], 'the original stays');
      const other = new URLSearchParams({ from: 'IMG_9.jpg', size: 7, modified: 1700000000000 });
      assert.equal((await fetch(asking.origin + '/api/save?name=a.jpg&date=1&' + other, { method: 'POST', headers: from, body: 'x' })).status, 409,
        'a file with the same name from another folder is not saved here');
      assert.equal(windows, 3);
    } finally {
      await asking.stop();
    }

    // A server removes the folders of servers that are gone, and never the folder of one that runs.
    const gone = await new Promise((resolve) => {
      const child = execFile(process.execPath, ['-e', '']);
      child.once('exit', () => resolve(child.pid));
    });
    const old = join(work, 'red-light-video-AbC123');
    const recent = join(work, 'red-light-video-DeF456');
    const other = join(work, 'red-light-video-notes');
    for (const folder of [join(work, `red-light-video-${gone}-AbC123`), old, recent, other]) {
      await mkdir(folder);
      await writeFile(join(folder, 'input.mp4'), 'x');
    }
    await utimes(old, 1600000000, 1600000000);
    const cleaning = await startVideoServer({ assetsRoot, tempRoot: work, ffmpeg: 'no-ffmpeg' });
    const left = await readdir(work);
    assert.equal(left.filter((name) => name.startsWith(`red-light-video-${process.pid}-`)).length, 2);
    assert.deepEqual(left.filter((name) => !name.includes(`-${process.pid}-`)).sort(), ['red-light-video-DeF456', 'red-light-video-notes']);
    await cleaning.stop();
    await rm(recent, { recursive: true });
    await rm(other, { recursive: true });

    // Windows sends SIGHUP when the user closes the window. A test can only send it from inside the process.
    const temp = join(root, 'temp');
    await mkdir(temp);
    const hangUp = 'const t = setInterval(() => { if (process.listenerCount("SIGHUP")) { clearInterval(t); process.emit("SIGHUP"); } }, 50);';
    const { stdout } = await exec(process.execPath, ['--import', 'data:text/javascript,' + encodeURIComponent(hangUp), join(assetsRoot, 'launch.mjs')], {
      env: { ...process.env, TMPDIR: temp, TEMP: temp, TMP: temp, RLC_VIDEO_PORT: '18790' }, timeout: 30000,
    });
    assert.match(stdout, /Open http/);
    assert.deepEqual(await readdir(temp), []);

    assert.deepEqual(await readFile(source), body);
    assert.deepEqual(requests, []);
  } finally {
    await browser?.close();
    await server?.stop();
    assert.deepEqual(await readdir(work), []);
    await rm(root, { recursive: true, force: true });
  }
}

test().catch((error) => {
  process.stderr.write(error.stack + '\n');
  process.exitCode = 1;
});
