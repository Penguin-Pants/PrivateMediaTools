'use strict';

globalThis.RlcMetadata = (() => {
  const text = (data, start, size) => String.fromCharCode(...data.subarray(start, start + size));
  const utf8 = new TextEncoder();
  const xmpJpeg = 'http://ns.adobe.com/xap/1.0/\0';
  const xmpPng = 'XML:com.adobe.xmp';
  const xmpExtension = 'http://ns.adobe.com/xmp/extension/\0';
  const photoshop = 'Photoshop 3.0\0';
  const photoshopPreviews = [0x0409, 0x040c];
  const jpegLimit = 65533;
  const decoder = new TextDecoder('utf-8', { fatal: true });
  const crcTable = Uint32Array.from({ length: 256 }, (_, i) => {
    for (let bit = 0; bit < 8; bit += 1) i = (i >>> 1) ^ ((i & 1) ? 0xedb88320 : 0);
    return i;
  });

  function crc32(data, initial = 0) {
    let crc = initial ^ -1;
    for (const byte of data) crc = (crc >>> 8) ^ crcTable[(crc ^ byte) & 255];
    return (crc ^ -1) >>> 0;
  }

  // Returns the resources without previews, or null if the block is damaged.
  function photoshopResources(data, start, end) {
    const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
    const kept = [];
    for (let offset = start; offset < end;) {
      if (offset + 12 > end || text(data, offset, 4) !== '8BIM') return null;
      const nameLength = data[offset + 6] + 1;
      const sizeStart = offset + 6 + nameLength + nameLength % 2;
      if (sizeStart + 4 > end) return null;
      const size = view.getUint32(sizeStart);
      if (sizeStart + 4 + size > end) return null;
      const next = Math.min(end, sizeStart + 4 + size + size % 2);
      if (!photoshopPreviews.includes(view.getUint16(offset + 4))) kept.push(data.subarray(offset, next));
      offset = next;
    }
    return joined(...kept);
  }

  // A "Raw profile type iptc" text field holds the same resources as hex text. zTXt is the compressed form.
  async function pngPhotoshop(kind, body) {
    let value = body.subarray(body.indexOf(0) + 1);
    if (kind === 'zTXt') {
      const reader = new Blob([value.subarray(1)]).stream().pipeThrough(new DecompressionStream('deflate')).getReader();
      const parts = [];
      for (let size = 0; ;) {
        const { done, value: part } = await reader.read();
        if (done) break;
        size += part.length;
        if (size > 4 * 1024 * 1024) throw new Error('Oversized profile');
        parts.push(part);
      }
      value = joined(...parts);
    }
    const hex = decoder.decode(value).trim().split('\n').slice(2).join('').replace(/\s/g, '');
    if (!hex || hex.length % 2 || /[^0-9a-f]/i.test(hex)) throw new Error('Invalid profile');
    const data = Uint8Array.from({ length: hex.length / 2 }, (_, index) => parseInt(hex.substr(index * 2, 2), 16));
    const block = photoshopResources(data, 0, data.length);
    if (!block) throw new Error('Invalid profile');
    return block;
  }

  // `comments` holds text bytes. `chunks` holds full PNG chunks.
  async function inspect(data) {
    const result = { exif: null, xmp: null, extendedXmp: [], photoshop: [], comments: [], chunks: [], warnings: [] };
    const add = (message) => {
      if (!result.warnings.includes(message)) result.warnings.push(message);
    };
    if (data[0] === 255 && data[1] === 216) {
      for (let offset = 2; offset + 4 < data.length && data[offset] === 255;) {
        const marker = data[offset + 1];
        if (marker === 218 || marker === 217) break;
        const length = data[offset + 2] * 256 + data[offset + 3];
        const start = offset + 4;
        const end = offset + 2 + length;
        if (length < 2 || end > data.length) break;
        if (marker === 225 && text(data, start, 6) === 'Exif\0\0') {
          result.exif ||= data.subarray(start + 6, end);
        } else if (marker === 225 && text(data, start, xmpJpeg.length) === xmpJpeg) {
          if (result.xmp) add('An additional XMP block was omitted.');
          else result.xmp = data.subarray(start + xmpJpeg.length, end);
        } else if (marker === 225 && text(data, start, xmpExtension.length) === xmpExtension) {
          result.extendedXmp.push(data.subarray(start + xmpExtension.length, end));
        } else if (marker === 237) {
          const block = text(data, start, photoshop.length) === photoshop
            ? photoshopResources(data, start + photoshop.length, end) : null;
          if (block?.length) result.photoshop.push(block);
          else if (!block) add('An unreadable Photoshop/IPTC block was omitted.');
        } else if (marker === 254) {
          result.comments.push(data.subarray(start, end));
        } else if ((marker === 226 && text(data, start, 12) !== 'ICC_PROFILE\0') || marker === 235) {
          add('Extra images, HDR layers or content credentials were omitted.');
        } else if (marker > 226 && marker < 240 && marker !== 238) {
          add('A source application segment was omitted.');
        }
        offset = end;
      }
    } else if (data[0] === 137 && text(data, 1, 3) === 'PNG') {
      const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
      for (let offset = 8; offset + 12 <= data.length;) {
        const length = view.getUint32(offset);
        const end = offset + length + 12;
        if (end > data.length) break;
        const kind = text(data, offset + 4, 4);
        if (kind === 'eXIf' && length <= 1024 * 1024) result.exif ||= data.subarray(offset + 8, end - 4);
        else if (kind === 'eXIf') add('Oversized PNG EXIF was omitted.');
        else if (kind === 'iTXt' && text(data, offset + 8, xmpPng.length + 1) === xmpPng + '\0') {
          const headerEnd = offset + 8 + xmpPng.length + 1;
          const languageEnd = data.indexOf(0, headerEnd + 2);
          const translationEnd = data.indexOf(0, languageEnd + 1);
          if (data[headerEnd] !== 0 || languageEnd < headerEnd + 2
              || translationEnd <= languageEnd || translationEnd >= end - 4 || result.xmp) {
            add('Compressed, malformed or additional PNG XMP was omitted.');
          } else {
            result.xmp = data.subarray(translationEnd + 1, end - 4);
          }
        } else if (['iTXt', 'tEXt', 'zTXt'].includes(kind)) {
          // These old forms of EXIF, XMP and ICC would describe the source pixels.
          if (/^Raw profile type (exif|app1|xmp|icc|icm)\0/i.test(text(data, offset + 8, Math.min(length, 40)))) {
            add('An old-style PNG metadata profile was omitted.');
          } else if (/^Raw profile type iptc\0/i.test(text(data, offset + 8, Math.min(length, 40)))) {
            try {
              const block = await pngPhotoshop(kind, data.subarray(offset + 8, end - 4));
              if (block.length) result.photoshop.push(block);
            } catch {
              add('An unreadable Photoshop/IPTC block was omitted.');
            }
          } else result.chunks.push(data.subarray(offset, end));
        } else if (['tIME', 'pHYs'].includes(kind)) result.chunks.push(data.subarray(offset, end));
        else if (['cICP', 'mDCV', 'cLLI'].includes(kind)) add('Source HDR signaling is not copied to the SDR export.');
        offset = end;
      }
    }
    return result;
  }

  // Changes only the fields that describe the old pixels. All other bytes stay in place, so maker notes stay valid.
  // `thumbnail` is { bytes, width, height } and replaces an existing one. `taken` is the capture time in ms or null.
  function writeExif(input, width, height, thumbnail = null) {
    if (input.byteLength > 1024 * 1024) throw new Error('Oversized EXIF');
    let output = Uint8Array.from(input);
    let view = new DataView(output.buffer);
    const little = view.getUint16(0) === 0x4949;
    if ((!little && view.getUint16(0) !== 0x4d4d) || view.getUint16(2, little) !== 42) throw new Error('Invalid EXIF');
    const u16 = (at) => view.getUint16(at, little);
    const u32 = (at) => view.getUint32(at, little);
    const warnings = [];

    function directory(offset) {
      const next = offset + 2 + u16(offset) * 12;
      const fields = new Map();
      for (let at = offset + 2; at < next; at += 12) fields.set(u16(at), at);
      return { fields, next, following: u32(next) };
    }
    function set({ fields }, tag, value) {
      const at = fields.get(tag);
      if (at === undefined || u32(at + 4) !== 1) return;
      if (u16(at + 2) === 3) view.setUint16(at + 8, value, little);
      else if (u16(at + 2) === 4) view.setUint32(at + 8, value, little);
    }
    function numbers({ fields }, tag) {
      const at = fields.get(tag);
      if (at === undefined) return [];
      const [read, size] = u16(at + 2) === 3 ? [u16, 2] : [u32, 4];
      const count = u32(at + 4);
      const start = count * size > 4 ? u32(at + 8) : at + 8;
      if (start + count * size > output.length) throw new Error('Invalid EXIF');
      return Array.from({ length: count }, (_, index) => read(start + index * size));
    }
    function string({ fields }, tag) {
      const at = fields.get(tag);
      if (at === undefined) return '';
      const length = u32(at + 4);
      const start = length > 4 ? u32(at + 8) : at + 8;
      return text(output, start, Math.min(length, 64)).split('\0')[0].trim();
    }

    const root = directory(u32(4));
    const orientationAt = root.fields.get(0x0112);
    const orientation = orientationAt !== undefined && u16(orientationAt + 2) === 3 ? u16(orientationAt + 8) : 1;
    set(root, 0x0112, 1);
    set(root, 0x0100, width);
    set(root, 0x0101, height);
    let taken = null;
    if (root.fields.has(0x8769)) {
      const exif = directory(u32(root.fields.get(0x8769) + 8));
      set(exif, 0xa002, width);
      set(exif, 0xa003, height);
      set(exif, 0xa001, 0xffff); // The ICC profile gives the color space of the export.
      const parts = /^(\d{4}):(\d\d):(\d\d) (\d\d:\d\d:\d\d)$/.exec(string(exif, 0x9003));
      if (parts) {
        const fraction = /^\d+/.exec(string(exif, 0x9291))?.[0].slice(0, 3) || '0';
        // Without an offset, this is the local time of this computer.
        const offset = /^[+-]\d\d:\d\d$/.exec(string(exif, 0x9011))?.[0] || '';
        const time = Date.parse(parts.slice(1, 4).join('-') + 'T' + parts[4] + '.' + fraction + offset);
        if (!Number.isNaN(time)) taken = time;
      }
    }

    if (root.following) {
      const second = directory(root.following);
      const startAt = second.fields.get(0x0201);
      const lengthAt = second.fields.get(0x0202);
      const start = startAt && u32(startAt + 8);
      const isJpeg = startAt && lengthAt && u16(startAt + 2) === 4 && u16(lengthAt + 2) === 4
        && output[start] === 255 && output[start + 1] === 216;
      const room = isJpeg ? Math.min(u32(lengthAt + 8), output.length - start) : 0;
      if (isJpeg) output.fill(0, start, start + room);
      if (isJpeg && thumbnail) {
        let place = start;
        if (thumbnail.bytes.length > room) {
          place = output.length + output.length % 2;
          const longer = new Uint8Array(place + thumbnail.bytes.length);
          longer.set(output);
          output = longer;
          view = new DataView(output.buffer);
        }
        output.set(thumbnail.bytes, place);
        view.setUint32(startAt + 8, place, little);
        view.setUint32(lengthAt + 8, thumbnail.bytes.length, little);
        set(second, 0x0112, 1);
        set(second, 0x0100, thumbnail.width);
        set(second, 0x0101, thumbnail.height);
      } else {
        // Uncompressed previews are in strips.
        const sizes = numbers(second, 0x0117);
        numbers(second, 0x0111).forEach((from, index) => output.fill(0, from, from + (sizes[index] || 0)));
        view.setUint32(root.next, 0);
        warnings.push('The embedded thumbnail was omitted.');
      }
    }
    return { output, warnings, orientation, taken };
  }

  function joined(...arrays) {
    const output = new Uint8Array(arrays.reduce((total, array) => total + array.length, 0));
    let at = 0;
    for (const array of arrays) {
      output.set(array, at);
      at += array.length;
    }
    return output;
  }

  function pngChunk(kind, data) {
    const raw = new Uint8Array(12 + data.length);
    const view = new DataView(raw.buffer);
    view.setUint32(0, data.length);
    raw.set(utf8.encode(kind), 4);
    raw.set(data, 8);
    view.setUint32(8 + data.length, crc32(raw.subarray(4, 8 + data.length)));
    return raw;
  }

  async function tagPng(blob, profile) {
    const zlib = new CompressionStream('deflate');
    const compressed = new Uint8Array(await new Response(new Blob([profile]).stream().pipeThrough(zlib)).arrayBuffer());
    const tag = new Uint8Array(5 + compressed.length);
    tag.set(utf8.encode('ICC'), 0);
    tag.set(compressed, 5);
    const data = new Uint8Array(await blob.arrayBuffer());
    const view = new DataView(data.buffer);
    const parts = [blob.slice(0, 33), pngChunk('iCCP', tag)];
    for (let offset = 33; offset + 12 <= data.length;) {
      const length = view.getUint32(offset);
      const end = offset + length + 12;
      if (end > data.length) throw new Error('Invalid encoded PNG.');
      if (!['iCCP', 'sRGB', 'cICP', 'gAMA', 'cHRM'].includes(text(data, offset + 4, 4))) {
        parts.push(blob.slice(offset, end));
      }
      offset = end;
    }
    return new Blob(parts, { type: 'image/png' });
  }

  // The edits below find XMP fields by these prefixes.
  const xmpPrefixes = {
    'http://ns.adobe.com/tiff/1.0/': 'tiff',
    'http://ns.adobe.com/exif/1.0/': 'exif',
    'http://ns.adobe.com/photoshop/1.0/': 'photoshop',
    'http://ns.adobe.com/xmp/note/': 'xmpNote',
    'http://ns.adobe.com/hdr-gain-map/1.0/': 'hdrgm',
    'http://ns.google.com/photos/1.0/image/': 'GImage',
    'http://ns.google.com/photos/1.0/depthmap/': 'GDepth',
  };
  const renamesFields = (xml) => [...xml.matchAll(/\sxmlns(?::([\w.-]+))?\s*=\s*["']([^"']*)["']/g)]
    .some(([, prefix, space]) => Object.hasOwn(xmpPrefixes, space) && xmpPrefixes[space] !== prefix);

  function xmpPacket(bytes, width, height, keepExtended, warnings) {
    if (!bytes) return null;
    try {
      if (bytes.length > 1024 * 1024) throw new Error('Oversized XMP');
      let xml = decoder.decode(bytes);
      if (!/<(?:[\w.-]+:)?RDF[\s>]/i.test(xml) || /<!DOCTYPE|<!ENTITY/i.test(xml)) throw new Error('Invalid XMP');
      if (renamesFields(xml)) {
        warnings.push('XMP with unusual field names was omitted.');
        return null;
      }
      const values = { Orientation: 1, ImageWidth: width, ImageLength: height,
        PixelXDimension: width, PixelYDimension: height, ColorSpace: 65535 };
      for (const [name, value] of Object.entries(values)) {
        xml = xml
          .replace(new RegExp('(\\s(?:tiff|exif):' + name + '\\s*=\\s*)("[^"]*"|\'[^\']*\')', 'g'), (_, start) => start + '"' + value + '"')
          .replace(new RegExp('(<((?:tiff|exif):' + name + ')\\s*>)[^<]*(</\\2\\s*>)', 'g'), (_, start, tag, end) => start + value + end);
      }
      // Old previews, and the claim that the file has an HDR gain map.
      xml = xml.replace(/<((?:[\w.-]+:)?Thumbnails)\b[^>]*\/>|<((?:[\w.-]+:)?Thumbnails)\b[^>]*>.*?<\/\2\s*>/gs, '')
        .replace(/\shdrgm:Version\s*=\s*("[^"]*"|'[^']*')/g, '');
      // Depth maps and second images show the source pixels.
      const single = xml.replace(/\s(?:GImage|GDepth):\w+\s*=\s*(?:"[^"]*"|'[^']*')|<((?:GImage|GDepth):\w+)\b[^>]*(?:\/>|>.*?<\/\1\s*>)/gs, '');
      if (single !== xml) warnings.push('Extra images in XMP were omitted.');
      xml = single;
      if (!keepExtended) xml = xml.replace(/\sxmpNote:HasExtendedXMP\s*=\s*("[^"]*"|'[^']*')/g, '');
      return utf8.encode(xml);
    } catch {
      warnings.push('Malformed or oversized XMP was omitted.');
      return null;
    }
  }

  // Returns the capture time in ms, or null.
  function xmpDate(bytes) {
    const xml = new TextDecoder().decode(bytes);
    for (const name of ['exif:DateTimeOriginal', 'photoshop:DateCreated']) {
      const value = new RegExp(name + '(?:\\s*=\\s*["\']|\\s*>)\\s*(\\d{4}-\\d\\d-\\d\\dT\\d\\d:\\d\\d(?::\\d\\d(?:\\.\\d+)?)?(?:Z|[+-]\\d\\d:\\d\\d)?)\\s*["\'<]').exec(xml);
      const time = value ? Date.parse(value[1]) : NaN;
      if (!Number.isNaN(time)) return time;
    }
    return null;
  }

  function jpegSegment(markerCode, prefix, data) {
    const marker = new Uint8Array(4);
    marker.set([255, markerCode]);
    new DataView(marker.buffer).setUint16(2, prefix.length + data.length + 2);
    return [marker, utf8.encode(prefix), data];
  }

  function attach(blob, metadata, width, height, thumbnail = null) {
    const { extendedXmp = [], photoshop: resources = [], comments = [], chunks: sourceChunks = [] } = metadata;
    const warnings = [...metadata.warnings];
    const isJpeg = blob.type === 'image/jpeg';
    const exifLimit = isJpeg ? jpegLimit - 6 : 2 * 1024 * 1024;
    let exif = null;
    let taken = null;
    if (metadata.exif) {
      try {
        exif = writeExif(metadata.exif, width, height, thumbnail);
        if (exif.output.length > exifLimit) exif = writeExif(metadata.exif, width, height);
        taken = exif.taken;
        warnings.push(...exif.warnings);
      } catch {
        warnings.push('EXIF was invalid or too large and was omitted.');
      }
    }
    // Auxiliary images and size fields in extended XMP describe the source pixels. An edit would break its checksum.
    // Each part starts with 40 bytes of header.
    const extendedText = new TextDecoder('latin1').decode(joined(...extendedXmp.map((part) => part.subarray(40))));
    const keepExtended = isJpeg && extendedXmp.length > 0
      && !/GDepth|GImage|GainMap|DepthMap|Thumbnail|ns\.google\.com\/photos\/1\.0\/(?:image|depthmap)|[\w.-]+:(?:Orientation|ImageWidth|ImageLength|Pixel[XY]Dimension|ColorSpace)\b/.test(extendedText);
    if (extendedXmp.length && !keepExtended) warnings.push('Extended XMP was omitted.');
    const xmp = xmpPacket(metadata.xmp, width, height, keepExtended, warnings);
    if (xmp) taken ??= xmpDate(xmp);
    const parts = [];
    if (isJpeg) {
      const add = (marker, prefix, data, name) => {
        if (prefix.length + data.length <= jpegLimit) parts.push(...jpegSegment(marker, prefix, data));
        else warnings.push(name + ' exceeds the JPEG segment limit and was omitted.');
      };
      if (exif) add(225, 'Exif\0\0', exif.output, 'EXIF');
      if (xmp) add(225, xmpJpeg, xmp, 'XMP');
      if (keepExtended) for (const part of extendedXmp) add(225, xmpExtension, part, 'Extended XMP');
      for (const block of resources) add(237, photoshop, block, 'IPTC');
      for (const comment of comments) add(254, '', comment, 'A comment');
      for (const chunk of sourceChunks) {
        const kind = text(chunk, 4, 4);
        const body = chunk.subarray(8, -4);
        const end = body.indexOf(0);
        if (kind === 'tEXt' && end > 0 && !text(body, 0, end).startsWith('Raw profile type ')) {
          const keyword = text(body, 0, end);
          const value = body.subarray(end + 1);
          add(254, '', keyword === 'Comment' ? value : joined(body.subarray(0, end), utf8.encode(': '), value), 'A PNG text field');
        } else if (kind !== 'pHYs') warnings.push('A PNG text or time field has no JPEG form and was omitted.');
      }
    } else {
      if (exif) parts.push(pngChunk('eXIf', exif.output));
      if (xmp) parts.push(pngChunk('iTXt', joined(utf8.encode(xmpPng + '\0\0\0\0\0'), xmp)));
      if (resources.length) {
        // PNG has no IPTC field. ExifTool and ImageMagick read and write this form.
        const all = joined(...resources);
        const hex = Array.from(all, (byte) => byte.toString(16).padStart(2, '0')).join('').replace(/.{72}/g, '$&\n');
        parts.push(pngChunk('tEXt', utf8.encode('Raw profile type iptc\0\niptc\n' + String(all.length).padStart(8) + '\n' + hex + '\n')));
      }
      for (const comment of comments) parts.push(pngChunk('tEXt', joined(utf8.encode('Comment\0'), comment)));
      parts.push(...sourceChunks);
    }
    const at = isJpeg ? 2 : 33;
    return {
      blob: parts.length ? new Blob([blob.slice(0, at), ...parts, blob.slice(at)], { type: blob.type }) : blob,
      warnings: [...new Set(warnings)],
      taken,
    };
  }

  return { crc32, inspect, writeExif, attach, tagPng };
})();
