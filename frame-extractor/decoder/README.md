# Included decoder

`ffmpeg-core.pack.js` holds the unchanged files `ffmpeg-core.js` and `ffmpeg-core.wasm` from [`@ffmpeg/core` 0.13.0](https://www.npmjs.com/package/@ffmpeg/core/v/0.13.0), compressed with gzip and written as base64. It is one script, because a page opened from disk can load a script but cannot fetch a `.wasm` file.

## License and source

- The decoder is GPL-2.0-or-later. It contains FFmpeg 9.0.2 and x264. See `LICENSE-GPL-2.0.txt`.
- The ffmpeg.wasm wrapper code is MIT. See `LICENSE-ffmpeg.wasm.txt`.
- Source and build files: [ffmpegwasm/ffmpeg.wasm](https://github.com/ffmpegwasm/ffmpeg.wasm), [FFmpeg](https://ffmpeg.org/download.html) and [x264](https://code.videolan.org/videolan/x264).
- Do not use the older `@ffmpeg/core-st` 0.11.x. It was built with `--enable-nonfree`, so its license does not permit redistribution.

## Rebuild or update

```sh
npm pack @ffmpeg/core@0.13.0
tar xzf ffmpeg-core-0.13.0.tgz
node pack.mjs package
```

`pack.mjs` checks the SHA-256 of both files. For a new version, update the hashes and the version, then run `node tests/app.cjs` from the `frame-extractor` folder.
