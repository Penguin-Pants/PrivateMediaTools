'use strict';

// A little-endian EXIF block with the fields of a phone photo. Also returns the maker note and its place.
function phoneExif(preview) {
  const parts = [];
  let end = 8;
  const put = (bytes) => {
    const at = end;
    parts.push(bytes);
    end += bytes.length;
    return at;
  };
  const u16 = (...values) => Buffer.from(new Uint16Array(values).buffer);
  const u32 = (...values) => Buffer.from(new Uint32Array(values).buffer);
  const ascii = (tag, text) => [tag, 2, text.length + 1, put(Buffer.from(text + '\0'))];
  const directory = (fields, next = 0) => put(Buffer.concat([u16(fields.length),
    ...fields.sort((a, b) => a[0] - b[0]).map(([tag, type, count, value]) => Buffer.concat([u16(tag, type), u32(count, value)])), u32(next)]));
  const note = Buffer.from('Apple iOS\0maker note bytes');
  const noteAt = put(note);
  const exif = directory([ascii(0x9003, '2024:05:06 07:08:09'), ascii(0x9011, '+02:00'),
    [0x9291, 2, 4, Buffer.from('123\0').readUInt32LE()], [0x927c, 7, note.length, noteAt], [0xa002, 4, 1, 999], [0xa003, 4, 1, 999]]);
  const second = directory([[0x0201, 4, 1, put(preview)], [0x0202, 4, 1, preview.length]]);
  const root = directory([ascii(0x010f, 'Apple'), [0x0112, 3, 1, 1], [0x8769, 4, 1, exif]], second);
  return { tiff: Buffer.concat([Buffer.from('II*\0'), u32(root), ...parts]), note, noteAt };
}

function withExif(jpeg, tiff) {
  const head = Buffer.from([255, 225, 0, 0]);
  head.writeUInt16BE(tiff.length + 8, 2);
  return Buffer.concat([jpeg.subarray(0, 2), head, Buffer.from('Exif\0\0'), tiff, jpeg.subarray(2)]);
}

module.exports = { phoneExif, withExif };
