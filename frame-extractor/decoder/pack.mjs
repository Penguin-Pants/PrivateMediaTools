// Packs the official ffmpeg.wasm core into one classic script. A page opened from
// disk can load a script next to it, but it cannot fetch a .wasm file.
// Usage: npm pack @ffmpeg/core@0.13.0 && tar xzf ffmpeg-core-0.13.0.tgz && node pack.mjs package
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { gzipSync } from "node:zlib";

const HASHES = {
  "ffmpeg-core.js": "620c14438d1c05ca7dab489417b64fb272218b985921e5ab8b0a725d94117505",
  "ffmpeg-core.wasm": "835a6df221f059011db44c2d3a77bdfc3028518e505e9deb05c380ccc6fd5996"
};

const packed = Object.entries(HASHES).map(([name, expected]) => {
  const bytes = readFileSync(path.join(process.argv[2], "dist", "umd", name));
  const actual = createHash("sha256").update(bytes).digest("hex");
  if (actual !== expected) throw new Error(`${name}: SHA-256 is ${actual}, expected ${expected}`);
  return `${JSON.stringify(name)}:"${gzipSync(bytes, { level: 9 }).toString("base64")}"`;
});
writeFileSync(new URL("ffmpeg-core.pack.js", import.meta.url),
  `/* @ffmpeg/core 0.13.0, GPL-2.0-or-later. See README.md in this folder. */\nself.FE_DECODER={${packed.join(",\n")}};\n`);
