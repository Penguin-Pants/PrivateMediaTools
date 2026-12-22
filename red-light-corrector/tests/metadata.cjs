'use strict';
const assert = require('node:assert/strict');
const { deflateSync } = require('node:zlib');
const { phoneExif } = require('./fixtures.cjs');
require('../src/metadata.js');
require('../src/zip.js');
require('../src/presets.js');

(async () => {
  const { crc32, writeExif, attach, inspect } = RlcMetadata;
  assert.equal(crc32(Buffer.from('123456789')), 0xcbf43926);
  const exif = Buffer.from('49492a0008000000020012010300010000000600000025880400010000002600000000000000010001000200020000005300000000000000', 'hex');
  const written = writeExif(exif, 200, 300);
  assert.equal(written.orientation, 6);
  const out = Buffer.from(written.output);
  assert.equal(out.readUInt16LE(18), 1);
  const gps = out.readUInt32LE(30);
  assert.equal(out.readUInt8(gps + 10), 'S'.charCodeAt(0));

  const jpeg = new Blob([Uint8Array.of(255, 216, 255, 217)], { type: 'image/jpeg' });
  const safeXmp = new TextEncoder().encode('<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description/></rdf:RDF>');
  const iptc = Uint8Array.from(Buffer.from('3842494d04040000000000061c0219000141', 'hex'));
  const tagged = await attach(jpeg, { exif, xmp: safeXmp, photoshop: [iptc], warnings: [] }, 200, 300);
  const parsed = await inspect(new Uint8Array(await tagged.blob.arrayBuffer()));
  assert.deepEqual(parsed.exif, written.output);
  assert.deepEqual(parsed.xmp, safeXmp);
  assert.deepEqual(parsed.photoshop, [iptc]);
  const bytesOf = async ({ blob }) => new Uint8Array(await blob.arrayBuffer());
  const encoder = new TextEncoder();

  // Maker notes hold offsets, so the bytes of the EXIF block must stay in place.
  const preview = Uint8Array.of(255, 216, ...encoder.encode('OLD PREVIEW'), 255, 217);
  const thumbnail = { bytes: Uint8Array.of(255, 216, ...encoder.encode('NEW'), 255, 217), width: 160, height: 107 };
  const phone = phoneExif(preview);
  const changed = writeExif(phone.tiff, 200, 300, thumbnail);
  const block = Buffer.from(changed.output);
  assert.equal(changed.output.length, phone.tiff.length);
  assert.deepEqual(block.subarray(phone.noteAt, phone.noteAt + phone.note.length), phone.note);
  assert.equal(changed.taken, Date.parse('2024-05-06T07:08:09.123+02:00'));
  assert.equal(block.includes('OLD PREVIEW'), false);
  assert.equal(block.includes(thumbnail.bytes), true);
  assert.equal(phone.tiff.includes('OLD PREVIEW'), true, 'The source bytes must not change.');
  const large = { ...thumbnail, bytes: Uint8Array.of(255, 216, ...encoder.encode('N'.repeat(99)), 255, 217) };
  assert.equal(Buffer.from(writeExif(phone.tiff, 200, 300, large).output).includes(large.bytes), true);
  const bare = writeExif(phone.tiff, 200, 300);
  assert.equal(Buffer.from(bare.output).includes('OLD PREVIEW'), false);
  assert.match(bare.warnings[0], /thumbnail was omitted/);
  assert.throws(() => writeExif(phone.tiff.subarray(0, 40), 200, 300));
  const broken = attach(jpeg, { exif: phone.tiff.subarray(0, 40), warnings: [] }, 200, 300);
  assert.match(broken.warnings[0], /EXIF was invalid/);
  assert.equal(broken.taken, null);

  // IFD0 is empty. IFD1 holds two uncompressed strips, with SHORT sizes and LONG offsets.
  const u16 = (...values) => Buffer.from(new Uint16Array(values).buffer);
  const u32 = (...values) => Buffer.from(new Uint32Array(values).buffer);
  const strips = Buffer.concat([Buffer.from('II*\0'), u32(8), u16(0), u32(14),
    u16(2), u16(0x0111, 4), u32(2, 44), u16(0x0117, 3), u32(2), u16(8, 7), u32(0),
    u32(52, 60), Buffer.from('STRIP-01STRIP02')]);
  const erased = writeExif(strips, 200, 300, thumbnail);
  assert.match(erased.warnings[0], /thumbnail was omitted/);
  assert.equal(Buffer.from(erased.output).includes('STRIP'), false);

  // XMP with a rotation or a capture date stays, with the fields of the new pixels.
  const phoneXmp = encoder.encode('<rdf:RDF><rdf:Description tiff:Orientation="6" exif:DateTimeOriginal="2024-05-06T07:08:09" hdrgm:Version="1.0" xmpNote:HasExtendedXMP="AB">'
    + '<exif:PixelXDimension>999</exif:PixelXDimension><xmp:Thumbnails><rdf:Alt>OLD</rdf:Alt></xmp:Thumbnails></rdf:Description></rdf:RDF>');
  const kept = await inspect(await bytesOf(attach(jpeg, { xmp: phoneXmp, warnings: [] }, 200, 300)));
  assert.equal(new TextDecoder().decode(kept.xmp), '<rdf:RDF><rdf:Description tiff:Orientation="1" exif:DateTimeOriginal="2024-05-06T07:08:09">'
    + '<exif:PixelXDimension>200</exif:PixelXDimension></rdf:Description></rdf:RDF>');
  const auxiliary = '<rdf:RDF><rdf:Description GImage:Mime="image/jpeg" GImage:Data="OLD+/=" dc:format="x" >'
    + '<GDepth:Data>OLD\nOLD</GDepth:Data><GDepth:Near/><dc:title>T</dc:title></rdf:Description></rdf:RDF>';
  const noImages = attach(jpeg, { xmp: encoder.encode(auxiliary), warnings: [] }, 200, 300);
  assert.equal(new TextDecoder().decode((await inspect(await bytesOf(noImages))).xmp),
    '<rdf:RDF><rdf:Description dc:format="x" ><dc:title>T</dc:title></rdf:Description></rdf:RDF>');
  assert.deepEqual(noImages.warnings, ['Extra images in XMP were omitted.']);
  // The fields are found by their usual prefixes. A packet that renames them is not safe to keep.
  for (const [space, field] of [['xmlns:camera="http://ns.adobe.com/tiff/1.0/"', 'camera:Orientation="6"'],
    ["xmlns:im='http://ns.google.com/photos/1.0/image/'", 'im:Data="OLD"']]) {
    const renamed = attach(jpeg, { xmp: encoder.encode('<rdf:RDF ' + space + '><rdf:Description ' + field + '/></rdf:RDF>'), warnings: [] }, 200, 300);
    assert.equal((await inspect(await bytesOf(renamed))).xmp, null);
    assert.deepEqual(renamed.warnings, ['XMP with unusual field names was omitted.']);
  }
  const usual = '<rdf:RDF xmlns:tiff="http://ns.adobe.com/tiff/1.0/" xmlns:mine="http://example.com/"/>';
  assert.deepEqual(attach(jpeg, { xmp: encoder.encode(usual), warnings: [] }, 200, 300).warnings, []);
  const entity = encoder.encode('<!DOCTYPE x><rdf:RDF></rdf:RDF>');
  assert.match(attach(jpeg, { xmp: entity, warnings: [] }, 200, 300).warnings[0], /Malformed/);
  const extended = attach(jpeg, { xmp: phoneXmp, extendedXmp: [encoder.encode('AB more')], warnings: [] }, 200, 300);
  const extendedBack = await inspect(await bytesOf(extended));
  assert.deepEqual(extendedBack.extendedXmp, [encoder.encode('AB more')]);
  assert.match(new TextDecoder().decode(extendedBack.xmp), /HasExtendedXMP/);
  // Each part starts with 40 bytes of header. A field name can continue in the next part.
  for (const words of [['<x GDepth:Data="1"/>'], ['<x tiff:Orien', 'tation="6"/>'], ['<exif:PixelXDimension>4000'], ['<x camera:Orientation="6"/>']]) {
    const omitted = attach(jpeg, { xmp: phoneXmp, extendedXmp: words.map((word) => encoder.encode('-'.repeat(40) + word)), warnings: [] }, 200, 300);
    assert.deepEqual(omitted.warnings, ['Extended XMP was omitted.'], words[0]);
  }

  // Comments, IPTC and PNG text go to both formats.
  const png = new Blob([Buffer.from('89504e470d0a1a0a0000000d49484452000000010000000108000000003a7e9b550000000049454e44ae426082', 'hex')], { type: 'image/png' });
  const comment = encoder.encode('A comment');
  const pngBytes = await bytesOf(attach(png, { photoshop: [iptc], comments: [comment], warnings: [] }, 1, 1));
  const profile = 'Raw profile type iptc\0\niptc\n      18\n' + Buffer.from(iptc).toString('hex') + '\n';
  assert.ok(Buffer.from(pngBytes).includes(profile));
  const asPng = await inspect(pngBytes);
  assert.deepEqual(asPng.photoshop, [iptc]);
  assert.equal(asPng.chunks.length, 1);
  const pngAgain = await inspect(await bytesOf(attach(png, asPng, 1, 1)));
  assert.deepEqual([pngAgain.photoshop, pngAgain.chunks], [asPng.photoshop, asPng.chunks]);
  const bigIptc = Buffer.concat([Buffer.from('3842494d042200000003d090', 'hex'), Buffer.alloc(250000)]);
  const bigBack = await inspect(await bytesOf(attach(png, { photoshop: [bigIptc], warnings: [] }, 1, 1)));
  assert.deepEqual([bigBack.photoshop[0]?.length, bigBack.warnings], [bigIptc.length, []]);
  const asJpeg = attach(jpeg, { ...asPng, chunks: [...asPng.chunks, Buffer.from('....tIME1234567....')] }, 1, 1);
  assert.deepEqual((await inspect(await bytesOf(asJpeg))).comments, [comment]);
  assert.deepEqual((await inspect(await bytesOf(asJpeg))).photoshop, [iptc]);
  assert.match(asJpeg.warnings[0], /no JPEG form/);

  // A PNG profile can hold a preview, also in compressed form.
  const withPreview = Buffer.concat([Buffer.from('3842494d040c00000000000401020304', 'hex'), iptc]);
  const hexProfile = Buffer.from('\niptc\n      ' + withPreview.length + '\n' + withPreview.toString('hex') + '\n');
  for (const [kind, body] of [['tEXt', hexProfile], ['zTXt', Buffer.concat([Buffer.from([0]), deflateSync(hexProfile)])]]) {
    const payload = Buffer.concat([Buffer.from(kind + 'Raw profile type iptc\0'), body]);
    const size = Buffer.alloc(4);
    size.writeUInt32BE(payload.length - 4);
    const start = Buffer.from(await png.arrayBuffer());
    const source = Buffer.concat([start.subarray(0, 33), size, payload, Buffer.alloc(4), start.subarray(33)]);
    const read = await inspect(new Uint8Array(source));
    assert.deepEqual([read.photoshop, read.chunks], [[iptc], []], kind);
  }
  assert.equal(attach(jpeg, { xmp: encoder.encode('<rdf:RDF exif:DateTimeOriginal="2024-05-06T07:08:09+02:00"/>'), warnings: [] }, 1, 1).taken,
    Date.parse('2024-05-06T07:08:09+02:00'));
  assert.equal(attach(jpeg, { xmp: encoder.encode('<rdf:RDF ><photoshop:DateCreated>2024-05-06T07:08:09Z</photoshop:DateCreated></rdf:RDF>'), warnings: [] }, 1, 1).taken,
    Date.parse('2024-05-06T07:08:09Z'));
  assert.equal(attach(jpeg, { xmp: encoder.encode('<rdf:RDF photoshop:DateCreated="2024-05"/>'), warnings: [] }, 1, 1).taken, null);
  const latin = Buffer.from('....tEXtDescripci\xf3n\0caf\xe9....', 'latin1');
  const accented = await inspect(await bytesOf(attach(jpeg, { chunks: [latin], comments: [], warnings: [] }, 1, 1)));
  assert.equal(Buffer.from(accented.comments[0]).toString('latin1'), 'Descripci\xf3n: caf\xe9');
  const oldPreview = Buffer.from('3842494d040c00000000000401020304', 'hex');
  const segment = Buffer.concat([Buffer.from([255, 216, 255, 237, 0, 0]), Buffer.from('Photoshop 3.0\0'), oldPreview, iptc, Buffer.from([255, 217])]);
  segment.writeUInt16BE(2 + 14 + oldPreview.length + iptc.length, 4);
  assert.deepEqual((await inspect(new Uint8Array(segment))).photoshop, [iptc]);

  const used = new Set();
  const name = RlcZip.filename('CON.jpg', 'Natural', 'image/jpeg', used);
  assert.equal(name, '_CON_natural.jpg');
  assert.equal(RlcZip.filename('con.jpg', 'Natural', 'image/jpeg', used), '_con_natural_2.jpg');
  const volume = new RlcZip.Volume();
  await volume.add(name, new Blob(['123456789']));
  const zip = Buffer.from(await volume.finish().arrayBuffer());
  assert.equal(zip.readUInt32LE(0), 0x04034b50);
  assert.equal(zip.readUInt32LE(14), 0xcbf43926);
  assert.equal(zip.readUInt32LE(zip.length - 22), 0x06054b50);

  const dated = new RlcZip.Volume();
  const date = new Date(2024, 4, 6, 7, 8, 10);
  await dated.add('a.jpg', new Blob(['1']), date.getTime());
  const entry = Buffer.from(await dated.finish().arrayBuffer());
  for (const at of [10, 30 + 5 + 9 + 1 + 12]) {
    assert.equal(entry.readUInt16LE(at), 7 * 2048 + 8 * 32 + 5);
    assert.equal(entry.readUInt16LE(at + 2), 44 * 512 + 5 * 32 + 6);
  }
  assert.equal(entry.readUInt16LE(35), 0x5455);
  assert.equal(entry.readInt32LE(40), date.getTime() / 1000);

  const storage = new Map();
  const browserStorage = { setItem: (key, value) => storage.set(key, value), getItem: (key) => storage.get(key) };
  assert.equal(RlcPresets.save(browserStorage, { format: 'image/png', image: 'discard', presets: [{ name: 'Cool', settings: { warmth: -3 } }] }), true);
  assert.deepEqual(RlcPresets.load(browserStorage).value.presets, [{ name: 'Cool', mode: 'Natural', settings: { exposure: 0, warmth: -1, saturation: 0, contrast: 0 } }]);
  assert.equal(JSON.stringify([...storage.values()]).includes('discard'), false);
  assert.equal(RlcPresets.load({ getItem: () => { throw Error('denied'); } }).available, false);
})().catch((error) => {
  process.stderr.write(error.stack + '\n');
  process.exitCode = 1;
});
