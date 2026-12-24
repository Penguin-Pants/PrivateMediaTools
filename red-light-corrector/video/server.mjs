import { createServer } from 'node:http';
import { randomUUID } from 'node:crypto';
import { createReadStream, createWriteStream } from 'node:fs';
import { mkdir, mkdtemp, readdir, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pipeline } from 'node:stream/promises';
import { automaticSettings } from './automatic.mjs';
import { readMetadata, restoreMetadata } from './metadata.mjs';
import { checkTools, encode, outputNotes, probe, settings } from './transcode.mjs';
import { correctionSource, JobError, OpenJobs } from './jobfile.mjs';
import { saveInJob, saveNew } from './save.mjs';
import { SaveFolder, validFile } from './savefolder.mjs';

const maxInput = 8 * 1024 ** 3;
const maxPhoto = 512 * 1024 ** 2;
const maxStored = 32 * 1024 ** 3;
const assets = new Map([
  ['/', 'index.html'],
  ['/index.html', 'index.html'],
  ['/video.html', 'video.html'],
  ['/styles.css', 'styles.css'],
  ['/design/theme.css', 'design/theme.css'],
  ...['inter-latin-wght', 'inter-latin-ext-wght', 'rajdhani-latin-700', 'rajdhani-latin-ext-700']
    .map((font) => 'design/fonts/' + font + '-normal.woff2').map((file) => ['/' + file, file]),
  ['/video.css', 'video.css'],
  ['/decoder-source.js', 'decoder-source.js'],
  ['/worker-source.js', 'worker-source.js'],
  ...['app.js', 'launcher.js', 'metadata.js', 'presets.js', 'zip.js'].map((file) => ['/src/' + file, 'src/' + file]),
  ['/video/app.js', 'video/app.js'],
  ['/video/live.js', 'video/live.js'],
]);
const types = { html: 'text/html; charset=utf-8', js: 'text/javascript; charset=utf-8', css: 'text/css; charset=utf-8', woff2: 'font/woff2' };

function json(res, status, value) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify(value));
}

async function serveFile(req, res, path, type, { ranges = false, attachment = false } = {}) {
  const { size } = await stat(path);
  const headers = { 'Content-Type': type, 'Content-Length': size };
  if (attachment) headers['Content-Disposition'] = 'attachment';
  if (ranges) headers['Accept-Ranges'] = 'bytes';

  let start = 0;
  let end = size - 1;
  let status = 200;
  if (ranges && req.headers.range) {
    const match = /^bytes=(\d*)-(\d*)$/.exec(req.headers.range);
    if (match?.[1]) {
      start = Number(match[1]);
      if (match[2]) end = Math.min(end, Number(match[2]));
    } else if (match?.[2]) start = Math.max(0, size - Number(match[2]));
    if (!match || (!match[1] && Number(match[2]) <= 0) || !Number.isSafeInteger(start)
        || !Number.isSafeInteger(end) || start > end || start >= size) {
      res.writeHead(416, { 'Content-Range': 'bytes */' + size });
      res.end();
      return;
    }
    headers['Content-Range'] = 'bytes ' + start + '-' + end + '/' + size;
    headers['Content-Length'] = end - start + 1;
    status = 206;
  }

  res.writeHead(status, headers);
  if (req.method === 'HEAD' || size === 0) {
    res.end();
    return;
  }
  await pipeline(createReadStream(path, { start, end }), res);
}

// The launcher sends {"folder": "<job folder>"}.
async function readFolder(req) {
  let text = '';
  for await (const chunk of req) {
    text += chunk;
    if (text.length > 100000) break;
  }
  try {
    return JSON.parse(text).folder;
  } catch {
    throw new JobError('The job folder is not valid.');
  }
}

// The original that the user works on: its name, size and date. The server checks them against the folder.
function sourceFile(query) {
  const file = { name: query.get('from'), size: Number(query.get('size')), modified: Number(query.get('modified')) };
  return validFile(file) ? file : null;
}

// Remove the folders of servers that could not do it, for example after a power failure. The name has the process id.
async function removeOldWorkspaces(tempRoot) {
  for (const entry of await readdir(tempRoot, { withFileTypes: true }).catch(() => [])) {
    const match = /^red-light-video-(?:(\d+)-)?[A-Za-z0-9]{6}$/.exec(entry.name);
    if (!match || !entry.isDirectory()) continue;
    const pid = match[1];
    const path = join(tempRoot, entry.name);
    // An earlier version had no process id in the name, so its folder must be older than a day.
    const used = pid ? isRunning(Number(pid)) : Date.now() - (await stat(path).catch(() => ({ mtimeMs: Date.now() }))).mtimeMs < 864e5;
    if (!used) await rm(path, { recursive: true, force: true }).catch(() => {});
  }
}

function isRunning(pid) {
  try {
    return process.kill(pid, 0); // 0 sends nothing
  } catch (error) {
    return error.code !== 'ESRCH';
  }
}

export async function startVideoServer({
  assetsRoot, ffmpeg = 'ffmpeg', ffprobe = 'ffprobe', tempRoot = tmpdir(), port = 0,
  // Files go in the new subfolder "redlightcorrector" of the folder that holds the original. The user chooses that
  // folder in a folder window. outputFolder sets one folder with no window and no subfolder.
  outputFolder = null, saveFolder = new SaveFolder('red-light-corrector', { subfolder: 'redlightcorrector', fixed: outputFolder }),
}) {
  // Photos do not need FFmpeg.
  let videoTools = await checkTools(ffmpeg, ffprobe).then(() => true, () => false);
  const jobs = new OpenJobs();
  const workspace = await mkdtemp(join(tempRoot, 'red-light-video-' + process.pid + '-'));
  const results = new Map();
  let stored = 0;
  let active = null;
  let host;
  let origin;
  let closing;

  async function processVideo(req, res, action) {
    const preview = action === 'preview';
    if (!videoTools) {
      try {
        await checkTools(ffmpeg, ffprobe);
        videoTools = true;
      } catch (error) {
        return json(res, 503, { error: error.message });
      }
    }
    const query = new URL(req.url, origin).searchParams;
    // A video of a job stays in its place. Other videos come from the page.
    const inJob = query.has('job') ? (await jobs.item(query.get('job'), query.get('item'), correctionSource)).path : null;
    const size = Number(req.headers['content-length']);
    if (!inJob && (!Number.isSafeInteger(size) || size < 1 || size > maxInput)) {
      return json(res, 413, { error: 'Choose a video file between 1 byte and 8 GiB.' });
    }
    let correction;
    try {
      correction = settings(JSON.parse(req.headers['x-rlc-settings'] || '{}'));
    } catch {
      return json(res, 400, { error: 'Invalid correction settings.' });
    }
    if (stored >= maxStored) return json(res, 507, { error: 'Clear the prepared exports before continuing.' });
    if (active) return json(res, 409, { error: 'One video is already running. Wait for it or cancel it.' });
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(4 * 60 * 60 * 1000)]);
    const id = randomUUID();
    const directory = join(workspace, id);
    const input = inJob ?? join(directory, 'source.mov');
    let response;
    let status;
    let retained = false;
    let resolveDone;
    const done = new Promise((resolve) => { resolveDone = resolve; });
    active = { controller, done };
    const cancel = () => {
      if (!res.writableEnded) controller.abort();
    };
    res.once('close', cancel);
    try {
      await mkdir(directory);
      if (!inJob) await pipeline(req, createWriteStream(input, { flags: 'wx' }), { signal });
      const info = await probe(ffprobe, input, signal);
      const start = Math.min(correction.start, Math.max(0, info.duration - 0.05));
      const output = join(directory, preview ? 'original.mp4' : 'corrected.mp4');
      // The page gets the values, so the user can see and change them.
      let automatic;
      if (correction.automatic) {
        automatic = await automaticSettings(ffmpeg, input, info, signal);
        correction = automatic.settings[correction.automatic];
      }
      let omitted = [];
      let card = false;
      // The page draws the correction on the preview, so a preview holds only the original picture. A clip is a part of the export.
      if (preview) await encode(ffmpeg, input, output, info, null, signal, { preview, start });
      else if (action === 'clip') card = await encode(ffmpeg, input, output, info, correction, signal, { clip: true, start });
      else {
        const encoded = join(directory, 'encoded.mp4');
        const metadata = await readMetadata(input);
        card = await encode(ffmpeg, input, encoded, info, correction, signal, { timescale: metadata.timescale });
        const ids = [info.video, ...info.audio].map((stream) => Number(stream.id));
        ({ omitted } = await restoreMetadata(metadata, encoded, output, ids, signal));
        await rm(encoded);
        await probe(ffprobe, output, signal);
      }
      if (!inJob) await rm(input);
      const bytes = (await stat(output)).size;
      if (stored + bytes > maxStored) {
        status = 507;
        response = { error: 'There is insufficient room in the session export limit. Clear prepared exports.' };
        return;
      }
      signal.throwIfAborted();
      const base = '/api/media/' + id + '/';
      results.set(id, { directory, bytes, action, taken: info.taken });
      stored += bytes;
      retained = true;
      status = 200;
      response = {
        id, original: preview ? base + 'original' : null, corrected: preview ? null : base + 'corrected',
        download: action === 'export' ? base + 'download' : null, start, duration: info.duration, automatic, notes: outputNotes(info, omitted, { preview, card }),
      };
    } catch (error) {
      if (!res.destroyed) {
        const message = signal.aborted ? 'Video processing stopped.' : error.code === 'ENOSPC'
          ? 'The temporary drive ran out of space.' : error.code
            ? 'The local video operation failed.' : error.message;
        status = signal.aborted ? 408 : 422;
        response = { error: message };
      }
    } finally {
      res.removeListener('close', cancel);
      try {
        if (!retained) await rm(directory, { recursive: true, force: true, maxRetries: 3 });
      } finally {
        active = null;
        resolveDone();
        if (response && !res.destroyed) json(res, status, response);
      }
    }
  }

  // `taken` is the capture time from the file. The date in the address is the file date of the source.
  async function save(req, res, source, taken = null) {
    const query = new URL(req.url, origin).searchParams;
    const name = query.get('name') || '';
    const date = taken ?? Number(query.get('date') || NaN);
    if (!/^[^<>:"/\\|?*\u0000-\u001f]{1,200}\.(jpg|png|mp4)$/.test(name) || Number.isNaN(new Date(date).getTime())) {
      return json(res, 400, { error: 'The file name or date is not valid.' });
    }
    const folder = query.has('job') ? null : await saveFolder.outputFor(sourceFile(query));
    if (!query.has('job') && !folder) return json(res, 409, { error: 'Choose the folder that holds the original first.' });
    const target = query.has('job') ? {
      ...await jobs.item(query.get('job'), query.get('item'), correctionSource),
      current: query.get('current') ?? '', extra: query.has('extra'), keepBoxes: query.has('boxes'),
    } : null;
    const controller = new AbortController();
    const cancel = () => controller.abort();
    res.once('close', cancel);
    try {
      const saved = target ? await saveInJob(target, name, source(), date, controller.signal)
        : { path: await saveNew(folder, name, source(), date, controller.signal) };
      res.removeListener('close', cancel);
      json(res, 200, saved);
    } catch (error) {
      if (error instanceof JobError) throw error;
      if (!res.destroyed) json(res, 500, { error: 'Could not save the file in ' + (target?.folder ?? folder) + (error.code ? ' (' + error.code + ')' : '') + '.' });
    }
  }

  const server = createServer({ requestTimeout: 0 }, async (req, res) => {
    res.setHeader('Cache-Control', 'no-store');
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Cross-Origin-Resource-Policy', 'same-origin');
    res.setHeader('Content-Security-Policy', "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; font-src 'self'; img-src blob:; worker-src blob:; media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'");
    if (req.headers.host !== host || !req.url?.startsWith('/') || req.url.startsWith('//')) {
      return json(res, 403, { error: 'Only the local app address is allowed.' });
    }

    const path = req.url.split('?', 1)[0];
    const write = req.method === 'POST' || req.method === 'DELETE';
    if (write && (req.headers.origin !== origin || req.headers['x-rlc-video'] !== '1')) {
      return json(res, 403, { error: 'Only the local video page can change this session.' });
    }

    try {
      if (req.method === 'POST' && ['/api/preview', '/api/clip', '/api/export'].includes(path)) {
        await processVideo(req, res, path.slice(5));
        return;
      }
      if (req.method === 'GET' && path === '/api/output') return json(res, 200, { folder: saveFolder.current(), fixed: saveFolder.fixed });
      // The window opens on this computer, so a page cannot set a path.
      if (req.method === 'POST' && path === '/api/output/check') {
        const file = sourceFile(new URL(req.url, origin).searchParams);
        return json(res, 200, { folder: await saveFolder.outputFor(file) });
      }
      if (req.method === 'POST' && path === '/api/output/choose') {
        const controller = new AbortController();
        res.once('close', () => controller.abort()); // the page was closed, or the user pressed Cancel
        return json(res, 200, await saveFolder.choose(sourceFile(new URL(req.url, origin).searchParams), controller.signal));
      }
      if (req.method === 'POST' && path === '/api/save') {
        const size = Number(req.headers['content-length']);
        if (!(size > 0 && size <= maxPhoto)) return json(res, 413, { error: 'The photo is too large to save.' });
        await save(req, res, () => req);
        return;
      }
      if (req.method === 'POST' && path === '/api/job') {
        return json(res, 200, { job: await jobs.open(await readFolder(req)) });
      }
      const query = new URL(req.url, origin).searchParams;
      if (req.method === 'GET' && path === '/api/job/files') {
        return json(res, 200, await jobs.list(query.get('job'), query.get('kind'), correctionSource));
      }
      if (req.method === 'GET' && path === '/api/job/file') {
        const { path: file } = await jobs.item(query.get('job'), query.get('item'), correctionSource);
        await serveFile(req, res, file, 'application/octet-stream');
        return;
      }
      const media = /^\/api\/media\/([0-9a-f-]{36})(?:\/(original|corrected|download|save))?$/.exec(path);
      if (media) {
        const result = results.get(media[1]);
        if (!result) return json(res, 404, { error: 'This result is no longer available.' });
        if (req.method === 'DELETE' && !media[2]) {
          await rm(result.directory, { recursive: true, force: true });
          if (results.delete(media[1])) stored -= result.bytes;
          return json(res, 200, { removed: true });
        }
        if (req.method === 'POST' && media[2] === 'save' && result.action === 'export') {
          await save(req, res, () => createReadStream(join(result.directory, 'corrected.mp4')), result.taken);
          return;
        }
        if ((req.method === 'GET' || req.method === 'HEAD') && media[2] && media[2] !== 'save'
            && (result.action === 'preview') === (media[2] === 'original') && (media[2] !== 'download' || result.action === 'export')) {
          const name = media[2] === 'original' ? 'original.mp4' : 'corrected.mp4';
          await serveFile(req, res, join(result.directory, name), 'video/mp4', { ranges: true, attachment: media[2] === 'download' });
          return;
        }
      }
      const asset = assets.get(path);
      if ((req.method === 'GET' || req.method === 'HEAD') && asset) {
        await serveFile(req, res, join(assetsRoot, asset), types[asset.split('.').pop()]);
        return;
      }
      json(res, 404, { error: 'Page not found.' });
    } catch (error) {
      if (error instanceof JobError && !res.headersSent && !res.destroyed) json(res, 409, { error: error.message });
      else if (!res.headersSent && !res.destroyed) json(res, 500, { error: 'The local operation failed.' });
      else if (!res.destroyed) res.destroy();
    }
  });

  try {
    await new Promise((resolve, reject) => {
      server.once('error', reject);
      server.listen(port, '127.0.0.1', resolve);
    });
  } catch (error) {
    await rm(workspace, { recursive: true, force: true });
    throw error;
  }
  host = '127.0.0.1:' + server.address().port;
  origin = 'http://' + host;
  await removeOldWorkspaces(tempRoot);
  return {
    origin,
    saveFolder,
    videoTools,
    stop() {
      closing ||= (async () => {
        const job = active;
        job?.controller.abort();
        const closed = new Promise((resolve) => server.close(resolve));
        server.closeAllConnections();
        await Promise.all([closed, job?.done]);
        await rm(workspace, { recursive: true, force: true, maxRetries: 3 });
      })();
      return closing;
    },
  };
}
