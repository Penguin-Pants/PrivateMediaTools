// The colors of the photo, and what a cutout may keep of them.

import sharp from "sharp";

// Phones store the rotation of a photo in its metadata. This applies it to the pixels, because the output is stored upright.
export const openPhoto = (source) => sharp(source).autoOrient().toColorspace("srgb").removeAlpha();

// Changes RGBA pixels in place. A transparent pixel still has the color of the photo, so other programs can show the
// removed background. This keeps only the color that is visible: none at alpha 0, and coarse steps at a low alpha.
export function dropHiddenColors(data) {
  for (let i = 0; i < data.length; i += 4) {
    const alpha = data[i + 3];
    if (alpha === 255) continue;
    for (let c = i; c < i + 3; c++) data[c] = alpha ? Math.round((Math.round((data[c] * alpha) / 255) * 255) / alpha) : 0;
  }
}
