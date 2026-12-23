// Copies the metadata of a photo to its cutout. The bytes of each tag stay as they are, so tags with unknown
// names also survive. Only the fields that describe the old pixels change: rotation, size and previews.

import sharp from "sharp";
import { crc32, deflateSync, inflateSync } from "node:zlib";

const PNG_START = 8;
const PHOTOSHOP = Buffer.from("Photoshop 3.0\0", "latin1");
const PREVIEW_RESOURCES = new Set([0x0409, 0x040c]);

function openExif(data) {
  const start = data.toString("latin1", 0, 6) === "Exif\0\0" ? 6 : 0;
  const tiff = Buffer.from(data.subarray(start));
  const little = tiff.toString("latin1", 0, 2) === "II";
  const u16 = (at) => (little ? tiff.readUInt16LE(at) : tiff.readUInt16BE(at));
  const u32 = (at) => (little ? tiff.readUInt32LE(at) : tiff.readUInt32BE(at));
  if ((!little && tiff.toString("latin1", 0, 2) !== "MM") || u16(2) !== 42) throw new Error("invalid EXIF");
  const directory = (offset) => {
    const end = offset + 2 + u16(offset) * 12;
    const fields = new Map();
    for (let at = offset + 2; at < end; at += 12) fields.set(u16(at), at);
    return { end, fields };
  };
  const root = directory(u32(4));
  const pointer = root.fields.get(0x8769);
  return { tiff, little, u16, u32, directory, root, exif: pointer ? directory(u32(pointer + 8)) : null };
}

function cleanExif(data, width, height) {
  const { tiff, little, u16, u32, directory, root, exif } = openExif(data);
  const set = (at, value) => {
    if (at === undefined || u32(at + 4) !== 1) return;
    if (u16(at + 2) === 3) little ? tiff.writeUInt16LE(value, at + 8) : tiff.writeUInt16BE(value, at + 8);
    else if (u16(at + 2) === 4) little ? tiff.writeUInt32LE(value, at + 8) : tiff.writeUInt32BE(value, at + 8);
  };
  set(root.fields.get(0x0112), 1);
  set(root.fields.get(0x0100), width);
  set(root.fields.get(0x0101), height);
  set(exif?.fields.get(0xa002), width);
  set(exif?.fields.get(0xa003), height);
  set(exif?.fields.get(0xa001), 1); // The pixels are now sRGB.
  // The second directory holds a preview, which still shows the background.
  const second = u32(root.end);
  if (second) {
    const { fields } = directory(second);
    const numbers = (tag) => {
      const at = fields.get(tag);
      if (at === undefined) return [];
      const [read, size] = u16(at + 2) === 3 ? [u16, 2] : [u32, 4];
      const count = u32(at + 4);
      const start = count * size > 4 ? u32(at + 8) : at + 8;
      if (start + count * size > tiff.length) throw new Error("invalid EXIF");
      return Array.from({ length: count }, (_, index) => read(start + index * size));
    };
    // A JPEG preview, or uncompressed strips.
    for (const [starts, lengths] of [[0x0201, 0x0202], [0x0111, 0x0117]]) {
      const sizes = numbers(lengths);
      numbers(starts).forEach((start, index) => tiff.fill(0, start, Math.min(tiff.length, start + (sizes[index] ?? 0))));
    }
    tiff.fill(0, root.end, root.end + 4);
  }
  return tiff;
}

// Returns the time in ms, or null. A time without an offset is the local time of this computer.
function dateTaken(data) {
  const { tiff, u32, exif } = openExif(data);
  const text = (tag) => {
    const at = exif?.fields.get(tag);
    if (at === undefined) return "";
    const length = u32(at + 4);
    const start = length > 4 ? u32(at + 8) : at + 8;
    return tiff.toString("latin1", start, start + length).replace(/\0.*$/s, "").trim();
  };
  const parts = /^(\d{4}):(\d\d):(\d\d) (\d\d:\d\d:\d\d)$/.exec(text(0x9003));
  if (!parts) return null;
  const fraction = /^\d+/.exec(text(0x9291))?.[0].slice(0, 3) ?? "0";
  const offset = /^[+-]\d\d:\d\d$/.exec(text(0x9011))?.[0] ?? "";
  const time = Date.parse(`${parts[1]}-${parts[2]}-${parts[3]}T${parts[4]}.${fraction}${offset}`);
  return Number.isNaN(time) ? null : time;
}

// The edits below find XMP fields by these prefixes.
const XMP_PREFIXES = {
  "http://ns.adobe.com/tiff/1.0/": "tiff",
  "http://ns.adobe.com/exif/1.0/": "exif",
  "http://ns.adobe.com/photoshop/1.0/": "photoshop",
  "http://ns.adobe.com/xmp/note/": "xmpNote",
  "http://ns.adobe.com/hdr-gain-map/1.0/": "hdrgm",
  "http://ns.google.com/photos/1.0/image/": "GImage",
  "http://ns.google.com/photos/1.0/depthmap/": "GDepth",
};

// Returns null if the packet uses other prefixes for these fields.
function cleanXmp(xmp, width, height) {
  const values = { Orientation: 1, ImageWidth: width, ImageLength: height, PixelXDimension: width, PixelYDimension: height, ColorSpace: 1 };
  let text = xmp.toString("utf8");
  for (const [, prefix, space] of text.matchAll(/\sxmlns(?::([\w.-]+))?\s*=\s*["']([^"']*)["']/g)) {
    if (Object.hasOwn(XMP_PREFIXES, space) && XMP_PREFIXES[space] !== prefix) {
      console.error("The XMP data of the photo uses unusual field names. The cutout does not have it.");
      return null;
    }
  }
  for (const [name, value] of Object.entries(values)) {
    text = text
      .replace(new RegExp(`(\\s(?:tiff|exif):${name}\\s*=\\s*)("[^"]*"|'[^']*')`, "g"), (_, start) => `${start}"${value}"`)
      .replace(new RegExp(`(<((?:tiff|exif):${name})\\s*>)[^<]*(</\\2\\s*>)`, "g"), (_, start, _name, end) => start + value + end);
  }
  // The cutout has no extended XMP block.
  text = text.replace(/\sxmpNote:HasExtendedXMP\s*=\s*("[^"]*"|'[^']*')/g, "");
  // Depth maps, second images and previews still show the background.
  text = text.replace(/\s(?:GImage|GDepth):\w+\s*=\s*(?:"[^"]*"|'[^']*')|<((?:GImage|GDepth):\w+)\b[^>]*(?:\/>|>.*?<\/\1\s*>)/gs, "");
  return Buffer.from(text.replace(/<((?:[\w.-]+:)?Thumbnails)\b[^>]*\/>|<((?:[\w.-]+:)?Thumbnails)\b[^>]*>.*?<\/\2\s*>/gs, ""));
}

// Returns the capture time in ms, or null.
function xmpDate(xmp) {
  for (const name of ["exif:DateTimeOriginal", "photoshop:DateCreated"]) {
    const value = new RegExp(`${name}(?:\\s*=\\s*["']|\\s*>)\\s*(\\d{4}-\\d\\d-\\d\\dT\\d\\d:\\d\\d(?::\\d\\d(?:\\.\\d+)?)?(?:Z|[+-]\\d\\d:\\d\\d)?)\\s*["'<]`).exec(xmp.toString("utf8"));
    const time = value ? Date.parse(value[1]) : NaN;
    if (!Number.isNaN(time)) return time;
  }
  return null;
}

function cleanPhotoshop(data) {
  let at = data.subarray(0, PHOTOSHOP.length).equals(PHOTOSHOP) ? PHOTOSHOP.length : 0;
  const kept = [];
  // A damaged block stops the loop. The blocks before it stay.
  while (at + 12 <= data.length && data.toString("latin1", at, at + 4) === "8BIM") {
    const name = data[at + 6] + 1;
    const size = at + 6 + name + (name % 2);
    if (size + 4 > data.length) break;
    const length = data.readUInt32BE(size);
    const end = size + 4 + length + (length % 2);
    if (!PREVIEW_RESOURCES.has(data.readUInt16BE(at + 4))) kept.push(data.subarray(at, end));
    at = end;
  }
  return Buffer.concat(kept);
}

function* chunks(png) {
  for (let at = PNG_START; at + 12 <= png.length; ) {
    const end = at + 12 + png.readUInt32BE(at);
    yield { type: png.toString("latin1", at + 4, at + 8), data: png.subarray(at + 8, end - 4), raw: png.subarray(at, end) };
    at = end;
  }
}

function chunk(type, ...parts) {
  const body = Buffer.concat([Buffer.from(type, "latin1"), ...parts]);
  const size = Buffer.alloc(4);
  size.writeUInt32BE(body.length - 4);
  const check = Buffer.alloc(4);
  check.writeUInt32BE(crc32(body));
  return Buffer.concat([size, body, check]);
}

// PNG has no field for IPTC. ExifTool and ImageMagick read and write this form.
const IPTC_PROFILE = "Raw profile type iptc\0";

function iptcChunk(resources) {
  const profile = `\niptc\n${String(resources.length).padStart(8)}\n${resources.toString("hex").replace(/.{72}/g, "$&\n")}\n`;
  return chunk("zTXt", Buffer.from(`${IPTC_PROFILE}\0`), deflateSync(profile));
}

function readIptcChunk(type, data) {
  const value = data.subarray(IPTC_PROFILE.length);
  const text = type === "zTXt" ? inflateSync(value.subarray(1), { maxOutputLength: 4 * 1024 * 1024 }) : value;
  return Buffer.from(text.toString("latin1").trim().split("\n").slice(2).join("").replace(/\s/g, ""), "hex");
}

function jpegComments(jpeg) {
  const found = [];
  for (let at = 2; at + 4 <= jpeg.length && jpeg[at] === 0xff && jpeg[at + 1] !== 0xda; at += 2 + jpeg.readUInt16BE(at + 2)) {
    if (jpeg[at + 1] === 0xfe) found.push(jpeg.subarray(at + 4, at + 2 + jpeg.readUInt16BE(at + 2)));
  }
  return found;
}

// source: the bytes of the photo. png: the cutout without metadata.
// Returns the cutout with metadata, and the time when the photo was taken in ms or null.
export async function copyMetadata(source, png) {
  const { width, height } = await sharp(png).metadata();
  const { format, exif, xmp, iptc } = await sharp(source).metadata();
  const added = [];
  let taken = null;
  if (exif) {
    try {
      added.push(chunk("eXIf", cleanExif(exif, width, height)));
      taken = dateTaken(exif);
    } catch {
      console.error("The EXIF data of the photo is damaged. The cutout does not have it.");
      added.length = 0;
    }
  }
  if (xmp) taken ??= xmpDate(xmp);
  const packet = xmp && cleanXmp(xmp, width, height);
  if (packet) added.push(chunk("iTXt", Buffer.from("XML:com.adobe.xmp\0\0\0\0\0"), packet));
  const resources = iptc && format !== "png" ? cleanPhotoshop(iptc) : Buffer.alloc(0);
  if (resources.length) added.push(iptcChunk(resources));
  if (format === "jpeg") for (const text of jpegComments(source)) added.push(chunk("tEXt", Buffer.from("Comment\0"), text));
  if (format === "png") {
    for (const { type, data, raw } of chunks(source)) {
      const old = /^(XML:com\.adobe\.xmp|Raw profile type (exif|APP1|xmp|icc|icm))\0/i.test(data.toString("latin1", 0, 40));
      if (["tEXt", "zTXt"].includes(type) && data.toString("latin1", 0, IPTC_PROFILE.length).toLowerCase() === IPTC_PROFILE.toLowerCase()) {
        try {
          const block = cleanPhotoshop(readIptcChunk(type, data));
          if (block.length) added.push(iptcChunk(block));
        } catch {
          console.error("The IPTC data of the photo is damaged. The cutout does not have it.");
        }
      } else if (["tIME", "pHYs"].includes(type) || (["tEXt", "zTXt", "iTXt"].includes(type) && !old)) added.push(raw);
    }
  }
  const [header, ...rest] = chunks(png);
  // sharp writes a pHYs chunk with a default resolution, which is not from the photo.
  const kept = rest.filter(({ type }) => type !== "pHYs").map(({ raw }) => raw);
  return { png: Buffer.concat([png.subarray(0, PNG_START), header.raw, ...added, ...kept]), taken };
}

// Returns the PNG file with the pixels of another PNG file. All other blocks stay as they are.
export function replacePixels(png, other) {
  const [header, ...pixels] = [...chunks(other)].filter(({ type }) => type === "IHDR" || type === "IDAT");
  const rest = [...chunks(png)].slice(1);
  const first = rest.findIndex(({ type }) => type === "IDAT");
  const kept = (part) => part.filter(({ type }) => type !== "IDAT").map(({ raw }) => raw);
  return Buffer.concat([png.subarray(0, PNG_START), header.raw, ...kept(rest.slice(0, first)), ...pixels.map(({ raw }) => raw), ...kept(rest.slice(first))]);
}
