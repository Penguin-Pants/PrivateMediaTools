// Edge repair of a cutout. The page paints a mask. The colors come from the cutout, because its transparent pixels
// still have the colors of the photo.

import sharp from "sharp";
import { replacePixels } from "./metadata.mjs";

// Returns the full photo as a JPEG, for the screen only.
export function fullPhoto(cutout) {
  return sharp(cutout).removeAlpha().jpeg({ quality: 95, chromaSubsampling: "4:4:4" }).toBuffer();
}

// mask: a PNG of the same size. Its alpha is the new alpha. Returns the cutout with the same metadata.
export async function applyMask(cutout, mask) {
  const { data, info } = await sharp(cutout).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  const { data: alpha, info: size } = await sharp(mask).ensureAlpha().extractChannel(3).raw().toBuffer({ resolveWithObject: true });
  if (size.width !== info.width || size.height !== info.height) throw new Error("the repair does not have the size of the photo");
  for (let i = 0; i < alpha.length; i++) {
    // Without this, a removed part stays in the file and other programs can show it.
    if (alpha[i] === 0) data.fill(0, i * 4, i * 4 + 4);
    else data[i * 4 + 3] = alpha[i];
  }
  const { width, height, channels } = info;
  return replacePixels(cutout, await sharp(data, { raw: { width, height, channels } }).png().toBuffer());
}
