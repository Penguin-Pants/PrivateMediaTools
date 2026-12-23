// Edge repair of a cutout. The page paints a mask. The colors come from the photo.

import sharp from "sharp";
import { replacePixels } from "./metadata.mjs";
import { dropHiddenColors, openPhoto } from "./pixels.mjs";

// Returns the photo as an upright JPEG, for the screen only.
export function photoForScreen(source) {
  return openPhoto(source).jpeg({ quality: 95, chromaSubsampling: "4:4:4" }).toBuffer();
}

// mask: a PNG of the size of the photo. Its alpha is the new alpha. cutout: the PNG that gives the metadata.
export async function applyMask(source, cutout, mask) {
  const alpha = await sharp(mask).ensureAlpha().extractChannel(3).raw().toBuffer({ resolveWithObject: true });
  const { data, info: { width, height, channels } } = await openPhoto(source).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  if (alpha.info.width !== width || alpha.info.height !== height) throw new Error("the repair does not have the size of the photo");
  for (let i = 0; i < alpha.data.length; i++) data[i * 4 + 3] = alpha.data[i];
  dropHiddenColors(data);
  return replacePixels(cutout, await sharp(data, { raw: { width, height, channels } }).png().toBuffer());
}
