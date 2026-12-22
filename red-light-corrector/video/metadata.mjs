import { open, stat } from 'node:fs/promises';

// Copies metadata from the source MP4 or MOV into a file that FFmpeg encoded without any.
// Tag boxes and metadata tracks are copied as bytes, so tags with unknown names also survive.

const maxHeader = 256 * 1024 ** 2;
const blockSize = 4 * 1024 ** 2;
const tagTypes = new Set(['udta', 'meta', 'uuid']);
const copiedHandlers = new Set(['meta', 'tmcd', 'text', 'sbtl', 'subt', 'clcp']);
const handlerNames = { vide: 'extra video', soun: 'audio', auxv: 'auxiliary video', pict: 'picture', meta: 'timed metadata',
  tmcd: 'timecode', text: 'text', sbtl: 'subtitle', subt: 'subtitle', clcp: 'caption' };

function children(buffer, start = 0) {
  const boxes = [];
  // QuickTime can end a list with a 32-bit zero.
  while (buffer.length - start >= 8) {
    let size = buffer.readUInt32BE(start);
    let header = 8;
    if (size === 1 && buffer.length - start >= 16) {
      size = Number(buffer.readBigUInt64BE(start + 8));
      header = 16;
    }
    if (size < header || start + size > buffer.length) throw new Error('Damaged box list.');
    boxes.push({ type: buffer.toString('latin1', start + 4, start + 8), body: buffer.subarray(start + header, start + size),
      raw: buffer.subarray(start, start + size) });
    start += size;
  }
  return boxes;
}

function box(type, ...parts) {
  const header = Buffer.alloc(8);
  header.writeUInt32BE(8 + parts.reduce((total, part) => total + part.length, 0));
  header.write(type, 4, 'latin1');
  return Buffer.concat([header, ...parts]);
}

const find = (body, ...path) => path.reduce((found, type) => found && children(found).find((item) => item.type === type)?.body, body);

function edit(body, changes) {
  return Buffer.concat(children(body).map((item) => (changes[item.type] ? box(item.type, changes[item.type](item.body)) : item.raw)));
}

function tagBoxes(boxes) {
  return boxes.filter((item) => tagTypes.has(item.type)).map((item) => item.raw);
}

function dates(body, source) {
  if (!source) return body;
  const read = (offset) => (source[0] ? source.readBigUInt64BE(4 + offset * 8) : BigInt(source.readUInt32BE(4 + offset * 4)));
  const output = Buffer.from(body);
  for (const offset of [0, 1]) {
    if (output[0]) output.writeBigUInt64BE(read(offset), 4 + offset * 8);
    else output.writeUInt32BE(Number(read(offset)), 4 + offset * 4);
  }
  return output;
}

const timescale = (header) => header.readUInt32BE(header[0] ? 20 : 12);
const idOffset = (header) => (header[0] ? 20 : 12);

function track(body) {
  const header = find(body, 'tkhd');
  return { body, header, id: header.readUInt32BE(idOffset(header)), handler: find(body, 'mdia', 'hdlr').toString('latin1', 8, 12) };
}

function references(body, ids) {
  const kept = children(find(body, 'tref') || Buffer.alloc(0)).map((item) => {
    const links = [];
    for (let offset = 0; offset + 4 <= item.body.length; offset += 4) {
      const id = ids.get(item.body.readUInt32BE(offset));
      if (id) links.push(id);
    }
    const data = Buffer.alloc(links.length * 4);
    links.forEach((id, index) => data.writeUInt32BE(id, index * 4));
    return links.length ? box(item.type, data) : null;
  }).filter(Boolean);
  return kept.length ? [box('tref', ...kept)] : [];
}

function chunks(body, fileSize) {
  const information = find(body, 'mdia', 'minf');
  // The low flag bit says that the samples are in this file.
  if (children(find(information, 'dinf', 'dref'), 8).some((item) => !(item.body[3] & 1))) throw new Error('External samples.');
  const table = find(information, 'stbl');
  const sizes = find(table, 'stsz');
  const runs = find(table, 'stsc');
  const wide = find(table, 'co64');
  const offsets = wide || find(table, 'stco');
  const fixed = sizes.readUInt32BE(4);
  const samples = sizes.readUInt32BE(8);
  const count = offsets.readUInt32BE(4);
  const runCount = runs.readUInt32BE(4);
  if (!samples || count * (wide ? 8 : 4) > offsets.length - 8) throw new Error('No readable samples.');
  const result = [];
  let run = 0;
  let sample = 0;
  for (let index = 0; index < count; index += 1) {
    while (run + 1 < runCount && runs.readUInt32BE(8 + (run + 1) * 12) <= index + 1) run += 1;
    const end = sample + runs.readUInt32BE(12 + run * 12);
    let size = 0;
    if (fixed) size = fixed * (end - sample);
    else for (let item = sample; item < end; item += 1) size += sizes.readUInt32BE(12 + item * 4);
    const start = wide ? Number(offsets.readBigUInt64BE(8 + index * 8)) : offsets.readUInt32BE(8 + index * 4);
    if (start + size > fileSize) throw new Error('Samples are outside the file.');
    result.push({ start, size });
    sample = end;
  }
  if (sample !== samples) throw new Error('The sample tables disagree.');
  return result;
}

// A copied track always gets 64-bit offsets. They start as positions in the new media box.
function copiedTrack(source, id, ids, offsets) {
  const header = Buffer.from(source.header);
  header.writeUInt32BE(id, idOffset(header));
  const table = Buffer.alloc(8 + offsets.length * 8);
  table.writeUInt32BE(offsets.length, 4);
  offsets.forEach((offset, index) => table.writeBigUInt64BE(BigInt(offset), 8 + index * 8));
  const parts = children(source.body).filter((item) => item.type !== 'tref' && !tagTypes.has(item.type)).map((item) => {
    if (item.type === 'tkhd') return box('tkhd', header);
    if (item.type !== 'mdia') return item.raw;
    return box('mdia', edit(item.body, { minf: (minf) => edit(minf, { stbl: (stbl) => Buffer.concat(children(stbl)
      .map((entry) => (['stco', 'co64'].includes(entry.type) ? box('co64', table) : entry.raw))) }) }));
  });
  return box('trak', ...parts, ...references(source.body, ids), ...tagBoxes(children(source.body)));
}

function move(trak, delta) {
  const table = find(trak, 'mdia', 'minf', 'stbl');
  const wide = find(table, 'co64');
  const offsets = wide || find(table, 'stco');
  for (let index = 0; index < offsets.readUInt32BE(4); index += 1) {
    if (wide) offsets.writeBigUInt64BE(offsets.readBigUInt64BE(8 + index * 8) + BigInt(delta), 8 + index * 8);
    else offsets.writeUInt32BE(offsets.readUInt32BE(8 + index * 4) + delta, 8 + index * 4);
  }
}

async function readAt(file, start, size) {
  const { buffer, bytesRead } = await file.read(Buffer.alloc(size), 0, size, start);
  if (bytesRead !== size) throw new Error('Truncated file.');
  return buffer;
}

async function topLevel(file, size) {
  const boxes = [];
  for (let start = 0; size - start >= 8;) {
    const header = await readAt(file, start, Math.min(16, size - start));
    let length = header.readUInt32BE(0);
    if (length === 1) length = Number(header.readBigUInt64BE(8));
    else if (length === 0) length = size - start;
    if (length < 8 || start + length > size) {
      // Some cameras add loose bytes after the movie.
      if (boxes.some((item) => item.type === 'moov')) break;
      throw new Error('Damaged file structure.');
    }
    boxes.push({ type: header.toString('latin1', 4, 8), start, size: length });
    start += length;
  }
  return boxes;
}

async function load(file, item) {
  if (!item || item.size > maxHeader) throw new Error('Missing or oversized metadata.');
  return children(await readAt(file, item.start, item.size))[0];
}

export async function readMetadata(path) {
  const file = await open(path);
  try {
    const { size } = await file.stat();
    const top = await topLevel(file, size);
    const { body } = await load(file, top.find((item) => item.type === 'moov'));
    const boxes = children(body);
    const header = find(body, 'mvhd');
    return {
      path, size, header, boxes, timescale: timescale(header),
      tracks: boxes.filter((item) => item.type === 'trak').map((item) => track(item.body)),
      files: tagBoxes(await Promise.all(top.filter((item) => tagTypes.has(item.type)).map((item) => load(file, item)))),
    };
  } catch (error) {
    if (error.code) throw error;
    throw new Error('The metadata of this video could not be read. Try a fresh copy of the file.');
  } finally {
    await file.close();
  }
}

async function copyRange(source, start, size, output, signal) {
  const buffer = Buffer.alloc(Math.min(blockSize, size));
  for (let done = 0; done < size;) {
    signal.throwIfAborted();
    const { bytesRead } = await source.read(buffer, 0, Math.min(buffer.length, size - done), start + done);
    if (!bytesRead) throw new Error('Truncated file.');
    await output.appendFile(buffer.subarray(0, bytesRead));
    done += bytesRead;
  }
}

// `ids` lists the source track IDs in the order in which FFmpeg wrote their encoded tracks.
export async function restoreMetadata(source, encodedPath, outputPath, ids, signal) {
  const [original, encoded, output] = [await open(source.path), await open(encodedPath), await open(outputPath, 'wx')];
  try {
    const top = await topLevel(encoded, (await stat(encodedPath)).size);
    const moov = children((await load(encoded, top.find((item) => item.type === 'moov'))).body);
    const written = moov.filter((item) => item.type === 'trak').map((item) => track(item.body));
    if (written.length !== ids.length) throw new Error('Unexpected encoded tracks.');
    const movieHeader = moov.find((item) => item.type === 'mvhd').body;
    // Copied tracks keep their durations, so both files must count time in the same units.
    const sameClock = timescale(movieHeader) === source.timescale;

    const newIds = new Map(ids.map((id, index) => [id, written[index].id]));
    const copied = [];
    const omitted = new Map();
    for (const item of source.tracks) {
      if (newIds.has(item.id)) continue;
      try {
        if (!sameClock || !copiedHandlers.has(item.handler)) throw new Error('Unsupported track.');
        copied.push({ item, id: ids.length + copied.length + 1, ranges: chunks(item.body, source.size) });
      } catch {
        const name = handlerNames[item.handler] || 'unknown';
        omitted.set(name, (omitted.get(name) || 0) + 1);
      }
    }
    for (const { item, id } of copied) newIds.set(item.id, id);

    let extra = 0;
    const tracks = written.map((item, index) => {
      const old = source.tracks.find((entry) => entry.id === ids[index]).body;
      const body = edit(item.body, {
        tkhd: (header) => dates(header, find(old, 'tkhd')),
        mdia: (media) => edit(media, { mdhd: (header) => dates(header, find(old, 'mdia', 'mdhd')) }),
      });
      return box('trak', ...children(body).filter((entry) => entry.type !== 'tref' && !tagTypes.has(entry.type)).map((entry) => entry.raw),
        ...references(old, newIds), ...tagBoxes(children(old)));
    });
    for (const { item, id, ranges } of copied) {
      const offsets = ranges.map(({ size }) => {
        extra += size;
        return extra - size;
      });
      tracks.push(copiedTrack(item, id, newIds, offsets));
    }

    const header = dates(movieHeader, source.header);
    header.writeUInt32BE(tracks.length + 1, header.length - 4);
    const movie = box('moov', box('mvhd', header), ...tracks,
      ...moov.filter((item) => !['mvhd', 'trak'].includes(item.type) && !tagTypes.has(item.type)).map((item) => item.raw),
      ...tagBoxes(source.boxes));

    // FFmpeg writes the movie header last. Put it first for playback during download, if 32-bit offsets still fit.
    const media = top.filter((item) => item.type !== 'moov');
    const [type, ...rest] = media;
    const mediaSize = media.reduce((total, item) => total + item.size, 0);
    const parts = children(movie)[0].body;
    const traks = children(parts).filter((item) => item.type === 'trak').map((item) => item.body);
    const first = mediaSize + movie.length < 2 ** 32
      || traks.slice(0, ids.length).every((body) => find(body, 'mdia', 'minf', 'stbl', 'co64'));
    if (top.at(-1).type !== 'moov' || type.type !== 'ftyp') throw new Error('Unexpected encoded layout.');
    const shift = first ? movie.length : 0;
    traks.forEach((body, index) => move(body, index < ids.length ? shift : shift + mediaSize + 16));

    await copyRange(encoded, type.start, type.size, output, signal);
    if (first) await output.appendFile(movie);
    for (const item of rest) await copyRange(encoded, item.start, item.size, output, signal);
    if (copied.length) {
      const mdat = Buffer.alloc(16);
      mdat.writeUInt32BE(1);
      mdat.write('mdat', 4, 'latin1');
      mdat.writeBigUInt64BE(BigInt(extra + 16), 8);
      await output.appendFile(mdat);
      for (const { ranges } of copied) for (const { start, size } of ranges) await copyRange(original, start, size, output, signal);
    }
    if (!first) await output.appendFile(movie);
    for (const item of source.files) await output.appendFile(item);
    return { omitted: [...omitted].map(([name, count]) => count + ' ' + name + (count === 1 ? ' track' : ' tracks')) };
  } catch (error) {
    if (error.code || signal.aborted) throw error;
    throw new Error('The metadata could not be copied to the corrected video. No export was made.');
  } finally {
    await Promise.all([original.close(), encoded.close(), output.close()]);
  }
}
