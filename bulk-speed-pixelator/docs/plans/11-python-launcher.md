# Plan 11: Python launcher with HEIC support (one interface)

Status: Implemented (2026-12-20). Phases 1-4 done; manual Windows checks pending.

Execution evidence:
- Phase 1: tests failed before the server existed (`ImportError: Failed to import test module: test_pixelator_server`; e2e `server exited`).
- Phases 2-4: `tests.test_pixelator_server` 28 tests OK; `node tests/pixelator.e2e.cjs` 54 passed, 0 failed; `test_shared_skills.py` OK; `git diff --check` clean.
- `grep -rn keep_dates` also hits `tests/test_pixelator_server.py` (the plan's `GET /keep_dates.py` 404 check). This is expected.
- Not run: tkinter folder dialog, SetFileTime on Windows, Windows Photos opening a lossless HEIC copy (Linux container).
Source: owner request 2026-12-20: "a single all-in-one interface", HEIC originals, keep the original creation date, "change absolutely nothing else", "quality should be the same as originals, not less". Decisions D-003 to D-019 in `docs/decision-log.md`.

## Context

### Goal

R1. One start point: double-clicking `bulk-speed-pixelator.pyw` starts a local server on 127.0.0.1 and opens the existing page in the default browser (D-003, D-017). The user never runs a second script. The server stops after 300 s without the page, never during a save (D-016).
R2. The tool lists `.jpg .jpeg .png .heic .heif` (case-insensitive, natural order, top folder only) and shows HEIC photos upright.
R3. Right Arrow with boxes sends the box list to the server. The server pixelates the original pixels (D-015) and writes `pixelated/<same name>` in the same format (D-004, D-014). The page waits until the write is done (D-010). The server then copies Date created, Date modified and Date accessed from the original (Windows: `SetFileTime`). Originals are never written (D-001).
R4. Nothing changes except the pixels under the boxes and embedded previews (D-008, D-012, D-013, D-018, D-019):
   - JPEG: only the 8x8 blocks a box touches are re-encoded, with the original quantization tables and subsampling. All other blocks are bit-identical. All APP and COM segments are kept in order. Orientation stays as stored.
   - PNG: lossless. All chunks are kept in order. Only IDAT changes.
   - HEIC: lossless RGB 4:4:4. EXIF, XMP, ICC kept. Rotation is applied to the pixels and Orientation is 1 (library limit, E1). Container thumbnails are rebuilt.
   - EXIF without a thumbnail or MakerNote preview stays byte-identical. A thumbnail is replaced by a pixelated one of the same size.
   - HDR gain maps and depth maps are dropped (D-018): HEIC auxiliary and depth images, JPEG MPF secondary images and JPEG Extended XMP segments.
   - Other embedded previews are neutralized (D-019): JPEG data inside MakerNote is zeroed (same length), `xmp:Thumbnails` is removed from XMP, Photoshop thumbnail resources 0x0409 and 0x040C are removed from APP13. JPEG APP0: JFXX thumbnail segments are removed, and a JFIF thumbnail is removed (thumbnail size set to 0x0; all other JFIF fields stay).
R5. No settings panel (D-006). The browser-only mode and `keep_dates.py` are removed (D-005). The page file name stays `bulk-speed-pixelator-index.html` (D-011).

### Open decisions

None. All decisions are made. D-018 (drop gain and depth maps) and D-019 (neutralize embedded previews) were accepted by the owner on 2026-12-20.

Background for D-018 and D-019 (do not re-verify):
- iPhone HEIC files can hold an HDR gain map and a depth map as auxiliary images (E27). pillow-heif 1.9.0 cannot write them (E26), so a HEIC copy never has them.
- JPEG files (Ultra HDR, some portrait modes) hold a gain map as a second JPEG after the main EOI, listed in an APP2 segment whose payload starts with `MPF\0`. Google portrait JPEGs hold depth and original images as base64 in Extended XMP APP1 segments (payload starts with `http://ns.adobe.com/xmp/extension/\0`).
- Camera MakerNotes (for example Olympus, Canon) can hold `PreviewImageData` or `ThumbnailImage` JPEGs ([ExifTool Olympus table](https://raw.githubusercontent.com/exiftool/exiftool/master/lib/Image/ExifTool/Olympus.pm)). XMP can hold base64 `xmp:Thumbnails`. Photoshop APP13 (`Photoshop 3.0\0` then `8BIM` resource blocks) can hold thumbnail resources 0x0409 and 0x040C.
- All of these can show the unpixelated face.
- Main XMP that refers to a dropped gain map (`hdrgm:` or `GContainer:` tags) is kept unchanged (D-012). Viewers then show the copy as a normal SDR photo.

### Setup

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

- Use `.venv/bin/python` for every Python command below. `.venv/` is already covered by `.gitignore`.
- Node and Playwright with Chromium are preinstalled (`require("playwright")` works from any directory).
- Known gap: `tkinter` is not installed in the Linux container (`ModuleNotFoundError: No module named 'tkinter'`). Tests use `--pick` mode, which never imports tkinter. The real folder dialog is a manual Windows check.
- Known gap: Windows `SetFileTime` cannot run on Linux. Tests use a fake setter plus `os.utime`.
- Known gap: Windows Photos support for lossless RGB 4:4:4 HEIC is not verified. Manual Windows check.

### Verified evidence (do not re-verify)

Library facts, verified with Pillow 13.0.0, pillow-heif 1.9.0 (libheif 1.23.7, x265 encoder included), piexif 1.1.3, jpeglib 1.0.2 and numpy on Python 3.13:

- E1. `pillow_heif.register_heif_opener()` lets `Image.open` read HEIC. It applies HEIC rotation on open, sets EXIF Orientation to 1 and puts the old value in `info["original_orientation"]`.
- E2. `PIL.ImageOps.exif_transpose(im)` rotates a JPEG with Orientation 6 from 400x300 to 300x400. Pillow maps Orientation 2 to `FLIP_LEFT_RIGHT`, 3 to `ROTATE_180`, 4 to `FLIP_TOP_BOTTOM`, 5 to `TRANSPOSE`, 6 to `ROTATE_270`, 7 to `TRANSVERSE`, 8 to `ROTATE_90`.
- E3. `Image.Exif.tobytes()` keeps GPS and dates but drops the IFD1 thumbnail.
- E4. `piexif.load(raw)` / `piexif.dump(d)` keep GPS, Make and MakerNote, and write a new `d["thumbnail"]`. It parses the `info["exif"]` bytes of JPEG, PNG and HEIC (they start with `Exif\0\0`).
- E5. A JPEG APP1 segment holds at most 65 533 payload bytes.
- E6. HEIC save keeps `icc_profile=`, `exif=` and `xmp=` (XMP bytes read back equal). `info["thumbnails"]` is a list of sizes such as `[96]`. Saving with `thumbnails=[96]` builds the container thumbnail from the saved pixels.
- E7. Timing on a 4-core container, 4032x3024 photo-like image: HEIC encode at `quality=90` 7.6 s (10.2 MB); lossless (`quality=-1, chroma=444, matrix_coefficients=0`) 5.5 s (19.8 MB, decoded pixels identical, max difference 0); `quality=95` 9.7 s (max difference 3). JPEG block edit (decode, re-encode, block copy, write) 1.1 s.
- E8. Pillow's PNG writer falls back to `im.info["icc_profile"]` when no `icc_profile` argument is given ([PngImagePlugin.py](https://raw.githubusercontent.com/python-pillow/Pillow/main/src/PIL/PngImagePlugin.py)). The display PNG keeps the source profile on purpose so Chrome shows correct colors. Saved pixels never come from the browser (D-015), so browser color conversion cannot reach a copy.
- E23. `jpeglib.read_dct(path)` returns `Y`, `Cb`, `Cr` arrays shaped `(block_rows, block_cols, 8, 8)`, `qt`, `samp_factor` (for 4:2:0 `[[2,2],[1,1],[1,1]]`) and `markers`. `jpeglib.read_spatial(path).spatial` is the decoded `(H, W, 3)` uint8 array in stored orientation.
- E24. `o = jpeglib.from_spatial(arr)`; `o.samp_factor = src.samp_factor`; `o.write_spatial(path, qt=src.qt)` writes a JPEG with the same tables and subsampling (verified for 4:2:0 and 4:4:4). `write_spatial` has no `samp_factor` argument.
- E25. Copying blocks from that file into `src.Y/Cb/Cr` and calling `src.write_dct(path)` gives: blocks outside the copied range bit-identical, decoded pixels more than 8 px from the edited area identical, `qt` identical, EXIF bytes identical. `write_dct` keeps APP and COM segments, but adds a JFIF APP0 in front and writes baseline (SOF0) even for a progressive source (decoded pixels still identical). So the server rebuilds the header from the original bytes (Phase 2 step 9).
- E26. pillow-heif 1.9.0 can read auxiliary and depth images but has no function to add them to a file. `pillow_heif.options` has `AUX_IMAGES` and `DEPTH_IMAGES` (read options only).
- E27. `pillow_heif.open_heif(f).info` has keys `bit_depth`, `exif`, `xmp`, `thumbnails`, `depth_images`, `aux`, `chroma`, `nclx_profile`.
- E28. Browser rule (`bulk-speed-pixelator-index.html` lines 276-307): `blockSize(box) = max(2, round(max(box.w, box.h) / box.n))`; small size `sw = max(1, ceil(box.w / b))`, `sh = max(1, ceil(box.h / b))`; each box samples the original bitmap, not earlier boxes; the clip area is replaced, not blended (alpha included). Ellipse: center `(x + w/2, y + h/2)`, radii `w/2`, `h/2`.

Repository facts (`bulk-speed-pixelator-index.html`, 670 lines, at commit f9ec382):

- E9. Line 6: CSP `default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; base-uri 'none'; form-action 'none'`. It blocks `fetch`, so it must allow `connect-src 'self'`.
- E10. Lines 51-59: start screen markup. Lines 56-58: fine-print text that names `keep_dates.py`.
- E11. Lines 90-95: Done screen with `#savedCount`, `#skippedCount`, `#againBtn`.
- E12. Line 103: `IMAGE_EXT = /\.(jpe?g|png)$/i`. Line 104: `OUT_DIR = "pixelated"`.
- E13. Lines 112-129: state object `S` (`dir`, `files` with `handle`).
- E14. Lines 144-149: `showDirectoryPicker` feature check. Lines 151-185: `openFolder()` uses `showDirectoryPicker` and handles.
- E15. Lines 206-222: `load(i)` reads `handle.getFile()` and `createImageBitmap(file, { imageOrientation: "from-image" })`.
- E16. Lines 310-323: `renderFull(bmp, list, type)` encodes JPEG or PNG with `toBlob`. Its only caller is `next()`.
- E17. Lines 325-417: EXIF date code (`readExifDates`, `readTiffDates`, `buildExifSegment`, `withExifDates`). The server replaces it.
- E18. Lines 561-607: `next()` writes with `createWritable`, `queryPermission` and `removeEntry`.
- E19. Lines 660-663: `beforeunload` warning. Lines 665-667: button listeners.
- E20. `tests/pixelator.e2e.cjs` (387 lines) drives the page against an OPFS folder and a fake `showDirectoryPicker`. Sections are marked `// 1.` to `// 10.` (lines 225-372). Its pixelation and keyboard checks stay valid; its folder and file access must be replaced.
- E21. `keep_dates.py` holds `created_ns`, `to_filetime`, `set_windows_times` and `set_other_times` (move these into the server). `tests/test_keep_dates.py` tests them.
- E22. CI (`.github/workflows/template-check.yml`) runs only `test_shared_skills.py`. New tests are not run in CI. Do not change CI (needs owner approval).

### Read budget

- `bulk-speed-pixelator-index.html` (all)
- `tests/pixelator.e2e.cjs` (all)
- `keep_dates.py` (lines 22-75 only, to move code)
- `README.md`, `docs/project-context.md`, `AGENTS.md`, `docs/decision-log.md`
- `.gitignore`

Do not explore beyond these.

## Work

### Phase 1: failing tests

1. Create `requirements.txt`:

   ```text
   Pillow==13.0.0
   pillow-heif==1.9.0
   piexif==1.1.3
   jpeglib==1.0.2
   numpy
   ```

2. Create `tests/make_fixtures.py` with `make_fixtures(folder: Path) -> None`. It is also runnable: `python tests/make_fixtures.py <folder>`. Use `numpy.random.default_rng(7)` noise textures so blocks are measurable. The "face" is a 60x60 black and white checkerboard of 2 px cells. Files:
   - `IMG_2.jpg` 640x480, no EXIF, `quality=90, subsampling=0` (4:4:4).
   - `IMG_10.JPG` 640x480, EXIF with DateTimeOriginal only (no thumbnail), `quality=90`.
   - `phone.HEIC` 400x300 stored pixels, EXIF Orientation 6 (shows as 300x400), face at stored top-left. EXIF: Make `LEAKMAKE`, DateTimeOriginal `2024:05:06 07:08:09`, OffsetTimeOriginal `+02:00`, GPSLatitudeRef `N`, GPSLatitude `((52,1),(30,1),(0,1))`, a 160x120 red EXIF thumbnail. XMP `XMP_PACKET` (constant below). Save with `quality=90, thumbnails=[96]`.
   - `rotated_phone.jpeg` 400x300, the same EXIF and face, `quality=90, subsampling=2, progressive=True`, `icc_profile` = Pillow sRGB profile bytes, `xmp=XMP_THUMB`, and EXIF MakerNote `MAKERNOTE`. Then insert after SOI an APP13 segment with payload `b"Photoshop 3.0\0" + resource(0x0404, b"IPTC-TEST") + resource(0x040C, TINY_JPEG)` and a COM segment `b"keep me"`. `resource(id, data)` = `b"8BIM" + id.to_bytes(2, "big") + b"\0\0" + len(data).to_bytes(4, "big") + data` plus one `\0` when `len(data)` is odd.
   - `ultra_hdr.jpg` is not in the folder. Helper `make_gain_map_jpeg(path)` writes a 320x240 JPEG with an APP2 `b"MPF\0" + b"\0" * 40` segment and an APP1 `b"http://ns.adobe.com/xmp/extension/\0" + b"DEPTH" * 10` segment after SOI, and `TINY_JPEG` appended after its EOI. Tests write it into the folder when needed.
   - `screenshot.png` 500x400 RGBA, noise, alpha 128 everywhere, with a `tEXt` chunk `Comment` = `keep me` (Pillow `PngInfo`) and `dpi=(144, 144)`.
   - `Zebra.PNG` 320x240 RGB noise.
   - `notes.txt` and `sub/inner.jpg` (both must be ignored).
   - `XMP_PACKET = b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"/></x:xmpmeta>'`
   - `XMP_THUMB = b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Rating="5"><xmp:Thumbnails><rdf:Alt><rdf:li>FACE</rdf:li></rdf:Alt></xmp:Thumbnails></rdf:Description></rdf:RDF></x:xmpmeta>'`
   - `TINY_JPEG`: an 8x8 red JPEG (Pillow, `quality=90`) as bytes.
   - `MAKERNOTE = b"TESTMAKER\0" + b"A" * 20 + TINY_JPEG + b"B" * 10`.
   - Helpers in the same file, used by tests: `jpeg_segments(data: bytes) -> list[tuple[int, bytes]]` (marker byte and payload of each segment from SOI up to SOS, without SOS) and `png_chunks(data: bytes) -> list[tuple[bytes, bytes]]` (type and data).
3. Create `tests/test_pixelator_server.py` (`unittest`). It imports `pixelator_server` from the repo root (`sys.path.insert(0, repo_root)`) and uses `tempfile.TemporaryDirectory` plus `make_fixtures`. Shared values: `FACE_BOX = {"x": 230, "y": 0, "w": 70, "h": 70, "n": 12, "shape": "rect"}` (upright coordinates of the face in the two Orientation-6 files). `stored_mask(box, orientation, stored_size)`: draw the box in an upright `L` image, then apply the inverse transpose (6 → `ROTATE_90`, 8 → `ROTATE_270`, others self-inverse, E2). Class `ServerCoreTest`:
   - `test_list_images`: `list_images(folder)` returns names `["IMG_10.JPG", "IMG_2.jpg", "Zebra.PNG", "phone.HEIC", "rotated_phone.jpeg", "screenshot.png"]` in any order, with types `jpeg`, `jpeg`, `png`, `heif`, `jpeg`, `png`. `notes.txt` and `sub` are absent.
   - `test_display_png_is_upright`: `display_png` for `rotated_phone.jpeg` and `phone.HEIC` returns PNG bytes of size (300, 400). For `rotated_phone.jpeg`, `info["icc_profile"]` equals the source profile. A palette PNG with a transparent index gives mode `RGBA` with alpha 0 at that index.
   - `test_validate_boxes`: `validate_boxes` raises `ValueError("bad boxes")` for each of: shape `"star"`, `n` 2, `n` 65, `w` 0, `x` `float("nan")`, a non-list, 201 boxes. It accepts `[FACE_BOX]`.
   - `test_pixelation_rule`: `save_copy(folder, "Zebra.PNG", [{"x": 10, "y": 10, "w": 120, "h": 60, "n": 12, "shape": "rect"}], setter=fake)`. In the output, block size is 10: each 10x10 cell from (10, 10) is one color; pixels outside the box equal the original.
   - `test_ellipse_corner_untouched`: the same with shape `ellipse` on `Zebra.PNG`. Pixel (10, 10) equals the original; pixel (70, 40) is the mean color of its cell.
   - `test_jpeg_untouched_blocks_identical`: `save_copy(folder, "rotated_phone.jpeg", [FACE_BOX], setter=fake)`. With `jpeglib.read_dct` on source and copy: `qt` and `samp_factor` equal; every Y block whose 8x8 footprint has no pixel of `stored_mask` is equal; every Cb/Cr block whose `8*v x 8*h` footprint has no mask pixel is equal; at least one Y block differs. Decoded with Pillow, pixels more than 16 px from the stored mask are equal.
   - `test_jpeg_metadata_unchanged`: for the same copy, `jpeg_segments` of source and copy are equal for every APP and COM segment except APP1 starting with `Exif\0\0`, APP1 XMP and APP13 (order kept, the COM present, no extra APP0). `piexif.load` of both gives equal `0th` and `GPS` dicts (Orientation still 6) and equal `Exif` dicts after removing MakerNote (37500) from both; MakerNote is checked in `test_embedded_previews_neutralized`. The new thumbnail has the same pixel size as the old one and different bytes.
   - `test_jpeg_444_kept`: save a box on `IMG_2.jpg`; the copy's `samp_factor` is `[[1, 1], [1, 1], [1, 1]]`.
   - `test_exif_without_thumbnail_byte_identical`: save a box on `IMG_10.JPG`; the APP1 Exif payload is byte-identical.
   - `test_exif_too_long_drops_thumbnail_first`: write a variant of `rotated_phone.jpeg` with a MakerNote of 64 000 bytes (the source with its small red thumbnail fits; with a new noise thumbnail it does not); the save succeeds, the copy has no thumbnail and MakerNote is kept.
   - `test_embedded_previews_neutralized`: for the same `rotated_phone.jpeg` copy: MakerNote has the same length as `MAKERNOTE`, contains no `b"\xff\xd8\xff"`, and its first 30 and last 10 bytes are unchanged. The XMP payload has no `xmp:Thumbnails` and still has `xmp:Rating="5"`. The APP13 payload still has resource 0x0404 with `IPTC-TEST` and has no resource 0x040C.
   - `test_gain_map_dropped`: write `ultra_hdr.jpg` with `make_gain_map_jpeg`, save a box on it. The copy has no APP2 segment starting with `MPF\0`, no APP1 starting with `http://ns.adobe.com/xmp/extension/\0`, and ends with `b"\xff\xd9"` (no trailing image).
   - `test_heic_lossless_outside_boxes`: save `[FACE_BOX]` on `phone.HEIC`. The copy opens with `format == "HEIF"`, size (300, 400). Pixels outside the box equal the decoded source exactly. `info["xmp"] == XMP_PACKET`. EXIF has Make, GPS and Orientation 1. `info["thumbnails"] == [96]`. The container thumbnail differs from the source thumbnail. `pillow_heif.open_heif(copy).info["depth_images"]` and `["aux"]` are empty.
   - `test_png_chunks_kept`: save a box on `screenshot.png`. The chunk type list equals the source list (IDAT count may differ, at the same position). `tEXt` and `pHYs` data equal. Mode RGBA. Pixels outside the box equal the source. Inside, alpha is 128.
   - `test_unsupported_types_refused`: a palette PNG (`Image.new("P", ...)`) and a 16-bit grayscale PNG written into the folder raise `ValueError` starting with `This PNG type is not supported`, and write no file in `pixelated/`.
   - `test_original_unchanged`: SHA-256 of every source file is the same after saving each of the six photos.
   - `test_animated_png_refused`: a two-frame RGBA PNG (`frames[0].save(path, save_all=True, append_images=[frames[1]])`) raises `ValueError` starting with `Animated PNG files are not supported` and writes nothing.
   - `test_png_orientation`: a 400x300 RGB noise PNG with `exif` Orientation 6 and the face at stored top-left. Saving `[FACE_BOX]` changes pixels only inside `stored_mask(FACE_BOX, 6, (400, 300))` and the face std drops; the `eXIf` Orientation is still 6.
   - `test_overlapping_boxes`: on `rotated_phone.jpeg` save `[{"x": 200, "y": 100, "w": 64, "h": 64, "n": 8, "shape": "rect"}, {"x": 220, "y": 120, "w": 64, "h": 64, "n": 8, "shape": "ellipse"}]`. Decode the copy upright: the pixel at (204, 104) (first box, outside the ellipse's bounding box) and at (222, 122) (first box, inside the ellipse's corner) both differ from the source by more than 8 in at least one channel (the noise is averaged there).
   - `test_xmp_other_prefix`: `strip_xmp_thumbnails` on `XMP_THUMB` with `xmp:` replaced by `xap:` (and `xmlns:xmp` by `xmlns:xap`) removes the `xap:Thumbnails` element and keeps `xap:Rating="5"`.
   - `test_output_link_refused`: (skip with `unittest.skipUnless(hasattr(os, "symlink"))`) make `pixelated` a symlink to the folder itself. `save_copy` on `IMG_2.jpg` raises `ValueError("The pixelated folder must be a normal subfolder.")` and `IMG_2.jpg` keeps its SHA-256. Second case: a normal `pixelated/`, with `pixelated/.IMG_2.jpg.partial` a symlink to `../IMG_2.jpg`: the save succeeds and the original keeps its SHA-256.
   - `test_failed_encode_leaves_no_file`: patch `pixelator_server.encode_copy` to raise `OSError("disk full")`. `save_copy` raises. Neither `pixelated/IMG_2.jpg` nor any `pixelated/.*.partial` file exists.
   - `test_dates_copied`: set the original mtime to 30 days ago with `os.utime`. After `save_copy` with the default setter on Linux, the copy has the same `st_mtime_ns`. With a fake setter, it is called with `(copy_path, created_ns(st), st.st_atime_ns, st.st_mtime_ns)`.
   - `test_filetime_conversion`: `to_filetime(0) == 116_444_736_000_000_000` and `to_filetime(1_000_000_000) == 116_444_736_010_000_000`.
   Class `HttpTest` (starts `make_server(pick=folder, port=0)` in a thread):
   - `test_requires_token`: `POST /api/pick` without the header gives 401.
   - `test_rejects_foreign_host`: the same request with `Host: evil.example` gives 403.
   - `test_serves_page`: `GET /` gives 200, `Content-Type: text/html; charset=utf-8`, and a body that contains `Bulk Speed Pixelator`. `GET /keep_dates.py` gives 404.
   - `test_save_rejects_bad_body`: after `/api/pick`, `POST /api/save?name=IMG_2.jpg` with body `{"boxes": "x"}` gives 400 `{"error": "bad boxes"}`.
4. Rewrite `tests/pixelator.e2e.cjs` against the Python server (keep the `check()` helper, `ready()`, `drag()` and the section order). Changes:
   - `startServer()` runs `[PY, "-u", "pixelator_server.py", "--no-browser", "--port", "0", "--pick", folder, "--idle-exit", "600", "--save-delay", "0.8"]` with `cwd: ROOT`. `PY` is `process.env.PYTHON || path.join(ROOT, ".venv/bin/python")`. Parse stdout for `/(http:\/\/127\.0\.0\.1:\d+\/#t=[0-9a-f]+)/`.
   - Before the server starts, create a temp folder with `fs.mkdtempSync`. Run `PY tests/make_fixtures.py <folder>` with `execFileSync`. Hash the originals with Node `crypto`.
   - Remove `seedFixtures`, every OPFS helper, the `showDirectoryPicker` override and the `createWritable` patch.
   - Pixel checks run `PY tests/inspect_output.py <file> <x> <y> <size>`, which prints JSON `{"w":..,"h":..,"std":..,"format":..,"exif":{"make":..,"gps":bool,"orientation":..,"date":..}}`. Create that helper. It opens the file upright (`exif_transpose` for JPEG), uses Pillow and piexif, with `std` taken over the luminance of the square.
   - Write failure: create `pixelated/screenshot.png` as a directory before the first save of `screenshot.png`, so `os.replace` fails. Expect the red banner text `Could not save screenshot.png:` and position `5 / 6`. Then remove the directory and press Right Arrow again.
   - Expected list order: `IMG_2.jpg`, `IMG_10.JPG`, `phone.HEIC`, `rotated_phone.jpeg`, `screenshot.png`, `Zebra.PNG` (6 photos).
   - Save boxes on `IMG_2.jpg`, `phone.HEIC`, `rotated_phone.jpeg` (over the face) and `screenshot.png`. Skip `IMG_10.JPG` and `Zebra.PNG`. Done screen: `Saved: 4`, `Skipped: 2`. The face square std in the two Orientation-6 copies is lower than in the originals.
   - Block-size lock and ignored Right Arrow presses during a save: the server runs with `--save-delay 0.8`. Keep the old checks (`#busy` visible, Up Arrow does not change `#info`, two extra Right Arrow presses move only one photo).
   - Keep the checks for: no requests outside `http://127.0.0.1:<port>/` (the page, `/api/*`), no page errors, the app file name, unchanged originals, Done Left Arrow, a new session that marks earlier copies (`#againBtn` again with `--pick`) and the block-size lock during a save.
5. Run `.venv/bin/python -m unittest tests.test_pixelator_server -v` and `node tests/pixelator.e2e.cjs`. Both must fail (the module does not exist yet). Record the failures.

### Phase 2: server (`pixelator_server.py`, new file)

Standard library plus `PIL`, `pillow_heif`, `piexif`, `jpeglib` and `numpy`. Module constants:

```python
OUT_DIR = "pixelated"
IMAGE_EXT = re.compile(r"\.(jpe?g|png|heic|heif)$", re.IGNORECASE)
APP1_LIMIT = 65533
MAX_BOXES = 200
MIN_BLOCKS, MAX_BLOCKS = 3, 64
PAGE = "bulk-speed-pixelator-index.html"
EPOCH_AS_FILETIME = 116_444_736_000_000_000
INVERSE = {2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180, 4: Image.Transpose.FLIP_TOP_BOTTOM,
           5: Image.Transpose.TRANSPOSE, 6: Image.Transpose.ROTATE_90, 7: Image.Transpose.TRANSVERSE,
           8: Image.Transpose.ROTATE_270}
FORWARD = {**INVERSE, 6: Image.Transpose.ROTATE_270, 8: Image.Transpose.ROTATE_90}
```

Functions, in this order:

1. `created_ns`, `to_filetime`, `set_windows_times`, `set_other_times`: move them unchanged from `keep_dates.py` lines 22-75.
2. `default_setter()`: return `set_windows_times` when `os.name == "nt"`, else `set_other_times`.
3. `image_type(name)`: `"png"` for `.png`, `"heif"` for `.heic`/`.heif`, else `"jpeg"`.
4. `list_images(folder)`: `os.scandir`, files only, matching `IMAGE_EXT`, returning `[{"name": n, "type": image_type(n)}]`. Sorting is done in the page.
5. `saved_names(folder)`: file names in `folder/OUT_DIR` if it exists, else `[]`.
6. `display_png(path)`: `Image.open`; for `heif` use as is (E1), else `ImageOps.exif_transpose`. Convert `P` to `RGBA` when `"transparency" in im.info`, else to `RGB`. Convert `CMYK`/`I;16` to `RGB`, `LA` to `RGBA`, `L` to `RGB`. Save PNG `compress_level=1` with `icc_profile=im.info.get("icc_profile")` (explicit, E8); return bytes. Display only: palette PNGs are still refused on save (D-014).
7. `validate_boxes(value)`: `value` must be a list of 1 to `MAX_BOXES` dicts. Each has finite numbers `x`, `y`, `w > 0`, `h > 0`, an int `n` in `MIN_BLOCKS..MAX_BLOCKS` and `shape` in `{"rect", "ellipse"}`. On any failure raise `ValueError("bad boxes")`. Return the list.
8. `pixelate(src_img, boxes) -> (out_img, mask)`: rule E28. Comment: `# D-015: same rule as blockSize() and pixelate() in the page.` For each box, all reads from `src_img`:
   1. `b = max(2, floor(max(w, h) / n + 0.5))` (JS `Math.round`); `sw = max(1, ceil(w / b))`; `sh = max(1, ceil(h / b))`.
   2. `x0, y0 = floor(x), floor(y)`; `x1, y1 = ceil(x + w), ceil(y + h)`; clamp to the image; skip if empty.
   3. `small = src_img.crop((x0, y0, x1, y1)).resize((sw, sh), Image.Resampling.BOX)`; `big = small.resize((x1 - x0, y1 - y0), Image.Resampling.NEAREST)`.
   4. Box mask `L`: rect fills all; ellipse `ImageDraw.ellipse((0, 0, x1 - x0 - 1, y1 - y0 - 1), fill=255)`.
   5. `out_img.paste(big, (x0, y0), box_mask)` (replaces every band, alpha included); add the box to the full-size `mask` as a union: `mask.paste(255, (x0, y0), box_mask)`. Never paste `box_mask` itself: its zero corners would clear earlier boxes and leave their JPEG blocks unedited.
9. `save_jpeg(src_bytes, boxes) -> bytes`. Comment: `# D-013: re-encode only the blocks a box touches; all other blocks stay bit-identical.`
   1. Write `src_bytes` to a temp file (jpeglib reads paths). `dct = jpeglib.read_dct(tmp)`; `spatial = jpeglib.read_spatial(tmp).spatial`. A 1-component (grayscale) `spatial` has shape `(H, W, 1)`: squeeze it to `(H, W)` for Pillow and add the axis back before `from_spatial`. If the component count is not 1 or 3, raise `ValueError("This JPEG type is not supported (CMYK). No copy was written.")`.
   2. `orientation` from EXIF (`Image.open(...).getexif().get(0x0112, 1)`). `upright = Image.fromarray(spatial)` transposed with `FORWARD[orientation]` when not 1.
   3. `(out_up, mask_up) = pixelate(upright, boxes)`. Transpose both back with `INVERSE[orientation]` when not 1. `new = numpy.asarray(out)`; `changed = numpy.asarray(mask) > 0`.
   4. `o = jpeglib.from_spatial(new)`; `o.samp_factor = dct.samp_factor`; `o.write_spatial(tmp2, qt=dct.qt)`; `enc = jpeglib.read_dct(tmp2)` (E24).
   5. For each component (`Y`, then `Cb`, `Cr` when present), with `v, h` = its block footprint in pixels (`8 * max_v / v_c`, `8 * max_h / h_c` from `samp_factor`): for each block, if `changed` has a true pixel in its footprint, copy the block from `enc` to `dct`.
   6. `dct.write_dct(tmp3)`; return `splice_jpeg(src_bytes, read(tmp3), lambda raw: new_exif(raw, out, "jpeg"))`, where `raw` is each source APP1 Exif payload and `out` the stored-orientation result of step 3.
   7. Delete the temp files in `finally`.
10. `splice_jpeg(src, enc, fix_exif) -> bytes`: header = SOI + every APPn (0xE0-0xEF) and COM (0xFE) segment of `src` in order, with the APP1 segment whose payload starts with `Exif\0\0` replaced by `fix_exif(payload)` (unchanged when that returns `None`). Body = `enc` from its first segment that is not APPn or COM, to its EOI. Drop from the header every APP2 segment whose payload starts with `MPF\0` and every APP1 segment whose payload starts with `http://ns.adobe.com/xmp/extension/\0`, and drop all bytes after the EOI of `src` (comment: `# D-018: gain maps and depth maps show faces; drop them.`). Replace the payload of the APP1 segment that starts with `http://ns.adobe.com/xap/1.0/\0` with that prefix + `strip_xmp_thumbnails(rest)`, and the APP13 payload with `strip_app13_thumbnails(payload)` (drop the segment if that returns `None`). Comment: `# D-012: keep every original APP and COM segment in order.` APP and COM segments of `src` after its first SOS (between scans or before EOI) get the same rules and go just before the EOI of the copy (Codex review on PR 5).
11. `new_exif(raw, out_img_stored, fmt) -> bytes | None`: raw EXIF payload (`Exif\0\0...`). For `fmt == "heif"` only, if `PixelXDimension`/`PixelYDimension` exist and differ from `out_img_stored.size`, set them to it (the rotation is applied to the pixels, E1); this counts as a change, so dump even without a thumbnail.
    1. If `raw` is empty, return `None` (no change).
    2. `d = piexif.load(raw)`. If `MakerNote` (`d["Exif"][37500]`) exists, set it to `blank_jpegs(makernote)`. If `d["thumbnail"]` is falsy and nothing changed, return `raw` unchanged (byte-identical). If only the MakerNote or HEIC dimensions changed, return `piexif.dump(d)`.
    3. `size = Image.open(io.BytesIO(d["thumbnail"])).size`; `t = out_img_stored.convert("RGB").resize(size, Image.Resampling.LANCZOS)`; save JPEG `quality=90`; `d["thumbnail"] = bytes`. `b = piexif.dump(d)` (it starts with `Exif\0\0`, E4).
    4. If the format is JPEG and `len(b) > APP1_LIMIT`: set `d["thumbnail"] = None`, `d["1st"] = {}` and dump again. If still too long, raise `ValueError("EXIF is too large for a JPEG file")`. Comment: `# D-008: a face in the old thumbnail must not survive.`
    5. If `piexif.load` or `dump` raises (other than the message above): use `Image.Exif` (`load(raw)`, `tobytes()`), which drops the thumbnail (E3). Comment: `# piexif failed; Pillow keeps EXIF but drops the thumbnail (D-008).`
12. Embedded preview helpers (D-019). Comment on each: `# D-019: embedded previews can show the unpixelated face.`
    1. `blank_jpegs(data) -> bytes`: repeat: find `b"\xff\xd8\xff"` from the current position; find the next `b"\xff\xd9"` after it (if none, use the end of `data`); replace those bytes, both markers included, with zero bytes of the same length; continue after them. Return the result (same length).
    2. `strip_xmp_thumbnails(xmp) -> bytes`: match by namespace, not prefix. `prefixes = set(re.findall(rb'xmlns:([A-Za-z_][\w.-]*)\s*=\s*["\']http://ns\.adobe\.com/xap/1\.0/["\']', xmp))`. For each prefix `p` (escaped with `re.escape`), remove `<p:Thumbnails\b.*?</p:Thumbnails>` and `<p:Thumbnails\b[^>]*/>` with `re.S`. Return the result.
    3. `strip_app13_thumbnails(payload) -> bytes | None`: payload must start with `b"Photoshop 3.0\0"`. Parse `8BIM` blocks: 4-byte signature, 2-byte ID, Pascal name (length byte + name, padded to even total), 4-byte size, data padded to even. Keep every block except IDs 0x0409 and 0x040C, unchanged and in order. If parsing fails, return `None` (drop the segment: an unreadable segment could hide a preview).
    4. HEIC and PNG aux images: pillow-heif writes only the primary image and thumbnails, so HEIC copies have no gain or depth maps (E26). Comment in `save_heif`: `# D-018: auxiliary and depth images are not written.`
13. `save_png(src_bytes, boxes) -> bytes`. Comment: `# D-012: keep every chunk; only IDAT (and eXIf thumbnail) changes.`
    1. `im = Image.open`; read IHDR. Require bit depth 8 and color type 0, 2, 4 or 6, else raise `ValueError("This PNG type is not supported (palette or 16-bit). No copy was written.")`. If an `acTL` chunk exists, raise `ValueError("Animated PNG files are not supported. No copy was written.")` (later frames in `fdAT` would keep the faces).
    2. Orientation: `orientation = im.getexif().get(0x0112, 1)`. Transpose `im` with `FORWARD[orientation]` when not 1 (boxes are upright, because `display_png` applied `exif_transpose`). `(out_up, _) = pixelate(upright, boxes)`; transpose back with `INVERSE[orientation]` to get `out`. The `eXIf` Orientation stays unchanged (D-012). Encode `out` to PNG with `compress_level=9` and no metadata. Its IHDR must match the source width, height, bit depth and color type, else raise the same error.
    3. Rebuild: signature + source chunks in order; IHDR replaced by the new one; all source IDAT chunks replaced by the new IDAT chunks at the first IDAT position; `eXIf` data replaced by `new_exif(b"Exif\0\0" + exif_chunk, out, "png")[6:]` when it changed; an `iTXt` chunk with keyword `XML:com.adobe.xmp` gets `strip_xmp_thumbnails` on its text (decompress with `zlib` first when its compression flag is 1, then compress again).
14. `save_heif(src_path, boxes) -> bytes`:
    1. `hf = pillow_heif.open_heif(src_path)`; if `hf.info["bit_depth"] > 8`, raise `ValueError("HEIC files with more than 8 bits are not supported. No copy was written.")`.
    2. `im = Image.open(src_path)` (upright, E1). `(out, _) = pixelate(im, boxes)`.
    3. Save `"HEIF"` with `quality=-1, chroma=444, matrix_coefficients=0`, `exif=new_exif(info["exif"], out, "heif")` if any, `icc_profile`, `xmp=strip_xmp_thumbnails(info["xmp"])` and `thumbnails=info["thumbnails"]` when present (E6, E7). When the source has `nclx_profile`, also pass its `color_primaries` and `transfer_characteristics` with `full_range_flag=1` (Codex review on PR 5). Comment: `# D-013: lossless so pixels outside the boxes do not change.`
15. `encode_copy(src, fmt, boxes) -> bytes`: dispatch to `save_jpeg`, `save_png` or `save_heif`.
16. `save_copy(folder, name, boxes, setter=None)`:
    1. `src = folder / name`. Refuse if `name` contains `/` or `\` or is not in `list_images(folder)` names (`ValueError("unknown photo")`). `boxes = validate_boxes(boxes)`.
    2. `data = encode_copy(src, image_type(name), boxes)`.
    3. `out = folder / OUT_DIR`; `out.mkdir(exist_ok=True)`. Comment: `# D-001: never write originals, even through a link.` Refuse with `ValueError("The pixelated folder must be a normal subfolder.")` if `out.is_symlink()`, or `not out.is_dir()`, or `os.path.realpath(out) != os.path.join(os.path.realpath(folder), OUT_DIR)` (this also catches Windows junctions), or `os.path.samefile(out, folder)`.
    4. `tmp = out / f".{name}.partial"`. Remove `tmp` first if `os.path.lexists(tmp)`. Write with `fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o644)` so a link planted at `tmp` is never followed. `os.replace(tmp, out / name)` (replaces a link at the destination, never its target). On any exception, delete `tmp` if it exists, then re-raise.
    5. `st = src.stat()`; `(setter or default_setter())(out / name, created_ns(st), st.st_atime_ns, st.st_mtime_ns)`.
17. HTTP server: `make_server(pick=None, port=0, idle_exit=300, save_delay=0.0)` returns a `ThreadingHTTPServer` bound to `127.0.0.1` with attributes `token = secrets.token_hex(16)`, `folder = None`, `files = []`, `save_lock = threading.Lock()`, `last_ping = time.monotonic()`, `pick_path = pick`, `save_delay = save_delay`. Handler rules:
    - Every request: `Host` header must equal `127.0.0.1:<port>`, else 403 JSON `{"error": "forbidden"}`.
    - `GET /` and `GET /bulk-speed-pixelator-index.html`: serve `PAGE` from the module folder with `text/html; charset=utf-8` and `Cache-Control: no-store`. All other GET paths outside `/api/` give 404.
    - All `/api/*`: header `X-Pixelator-Token` must equal `token`, else 401 `{"error": "missing or wrong token"}`.
    - `POST /api/ping`: set `last_ping`; 204.
    - `POST /api/pick`: in `--pick` mode use `pick_path`. Otherwise ask the main thread to open the folder dialog (step 18) and wait. If cancelled, return `{"cancelled": true}`. Else set `folder` and `files = list_images(folder)` and return `{"folder": str(folder), "files": files, "saved": saved_names(folder)}`.
    - `GET /api/image?name=<name>`: the name must be in `files`. Return `display_png`, `image/png`, `Cache-Control: no-store`. Error: 500 `{"error": str(err)}`.
    - `POST /api/save?name=<name>`: body JSON `{"boxes": [...]}`, at most 1 MB (else 413). Invalid JSON or boxes: 400 `{"error": "bad boxes"}`. Then `with save_lock:` sleep `save_delay` seconds, `save_copy(...)`, return `{"ok": true}`. Other errors: 500 `{"error": str(err)}`.
    - `POST /api/open-output`: on Windows `os.startfile(folder / OUT_DIR)`; elsewhere 204 without action.
    - Log nothing to stderr for requests (override `log_message` to `pass`).
18. `main(argv=None)`: arguments `--no-browser`, `--port` (int, default 0), `--pick PATH`, `--idle-exit SECONDS` (int, default 300), `--save-delay SECONDS` (float, default 0, help `testing only`).
    1. If `sys.version_info < (3, 10)`, exit with message `Bulk Speed Pixelator needs Python 3.10 or newer.`
    2. If importing PIL, pillow_heif, piexif, jpeglib or numpy failed (catch the `ImportError` at module top and store it), show `Missing packages. Open a terminal in this folder and run: python -m pip install -r requirements.txt` with `tkinter.messagebox.showerror` if tkinter imports, else print it, then exit with code 1.
    3. Start the server in a daemon thread (`serve_forever`). `url = f"http://127.0.0.1:{port}/#t={token}"`. Print `Bulk Speed Pixelator: {url}`. Unless `--no-browser`, `webbrowser.open(url)`.
    4. Without `--pick`: create `tkinter.Tk()`, `withdraw()`, and poll a `queue.Queue` every 100 ms with `after`. A pick request runs `filedialog.askdirectory(title="Choose a photo folder", mustexist=True, parent=root)` after `root.attributes("-topmost", True)`. With `--pick`: loop `time.sleep(0.1)` instead of tkinter.
    5. Each poll: if `time.monotonic() - last_ping > idle_exit` and `not save_lock.locked()`, shut down the server and exit (D-016).
19. Create `bulk-speed-pixelator.pyw`:

    ```python
    """Double-click to start Bulk Speed Pixelator."""
    import pixelator_server

    pixelator_server.main()
    ```

### Phase 3: page (`bulk-speed-pixelator-index.html`)

1. Line 6 CSP: replace `img-src data: blob:;` with `img-src data: blob:; connect-src 'self';`.
2. Lines 56-58 fine print: `<p class="fine">Runs on this computer only. Nothing is uploaded. Originals are never changed.<br>Copies keep the same name, format, quality, metadata (including GPS) and file dates. Only the boxes change.<br>HDR and depth data and hidden previews are not copied, because they show faces.</p>`. Line 53 stays.
3. Status bar (lines 62-68): add `<span id="folder" class="m"></span>` after `#pos`, with CSS `#folder { color: var(--muted); overflow: hidden; text-overflow: ellipsis; }`.
4. Done screen (lines 90-95): before `#againBtn` add `<button id="openOutBtn" type="button">Open pixelated folder</button>`. Give `#againBtn` the CSS class `secondary` (`button.secondary { background: #333; color: #eee; }`).
5. Script top: add
   ```js
   const TOKEN = new URLSearchParams(location.hash.slice(1)).get("t");
   async function api(path, options = {}) {
     const res = await fetch(path, { ...options, headers: { "X-Pixelator-Token": TOKEN, ...(options.headers || {}) } });
     if (!res.ok) {
       let msg = `${res.status}`;
       try { msg = (await res.json()).error || msg; } catch (_) { /* not JSON */ }
       throw new Error(msg);
     }
     return res;
   }
   ```
   Set `IMAGE_EXT` (line 103) to `/\.(jpe?g|png|heic|heif)$/i`. Remove `dir` from `S` and add `folder: ""`. Change the `files` comment to `// { name, type: "jpeg" | "png" | "heif" }`.
6. Replace lines 144-149 with: if `!TOKEN`, disable `#openBtn` and set `#startMsg` to `Start the tool by double-clicking bulk-speed-pixelator.pyw.`. Add `setInterval(() => api("/api/ping", { method: "POST" }).catch(() => {}), 20000);` when `TOKEN` is set.
7. Replace `openFolder()` (lines 151-185): `const res = await (await api("/api/pick", { method: "POST" })).json();`. If `res.cancelled`, return. Filter with `IMAGE_EXT`. If no files, show `This folder has no .jpg, .jpeg, .png or .heic files.`. Sort with `collator`. Call `resetSession(files)`, set `S.folder = res.folder` and `S.saved = new Set(res.saved)`, then `setView("viewer"); show(0);`. On error: `Could not open the folder: ${err.message}`.
8. `load(i)` (lines 206-222): replace the `getFile`/`createImageBitmap` chain with `api("/api/image?name=" + encodeURIComponent(S.files[i].name)).then((r) => r.blob()).then((b) => createImageBitmap(b))`.
9. Delete `renderFull` (lines 310-323) and the EXIF block (lines 325-417). Proof: `grep -n "renderFull\|readExifDates\|readTiffDates\|buildExifSegment\|withExifDates\|EXIF_IFD\|toBlob" bulk-speed-pixelator-index.html` returns nothing.
10. `next()` (lines 561-607): replace the body inside `try` with:
    ```js
    const boxes = list.map(({ x, y, w, h, n, shape }) => ({ x, y, w, h, n, shape }));
    await api("/api/save?name=" + encodeURIComponent(f.name), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ boxes }) });
    ```
    followed by the existing `S.saved.add`, `S.savedBoxes.set`, `S.skipped.delete` and `hideError()` lines. Keep the error banner text `Could not save ${f.name}: ${err.message}. The photo stays open. Press Right Arrow to try again.`. Proof: `grep -n "createWritable\|queryPermission\|removeEntry\|getDirectoryHandle\|showDirectoryPicker\|getFileHandle\|S\.dir" bulk-speed-pixelator-index.html` returns nothing.
11. `updateStatus()`: set `$("folder").textContent = S.folder`.
12. Listeners (lines 665-667): add `$("openOutBtn").addEventListener("click", () => api("/api/open-output", { method: "POST" }).catch((err) => showError(err.message)));`.

### Phase 4: remove the old mode, docs

1. `git rm keep_dates.py tests/test_keep_dates.py`. Proof: `grep -rn "keep_dates" --exclude-dir=.git .` returns only `docs/decision-log.md` and this plan.
2. `README.md`: replace sections `Use`, `Keep file dates (Windows)` and `Test` with:
   - **Install once:** install Python 3.10+ from python.org (keep "tcl/tk and IDLE" checked). Then run `python -m pip install -r requirements.txt` in this folder.
   - **Start:** double-click `bulk-speed-pixelator.pyw`. Your browser opens the tool.
   - **Rules:** R2 to R4 in plain words, plus: "Copies keep GPS location and all other metadata. Anyone who gets a copy can see where it was taken." and "HEIC copies are lossless, so they are about twice the size of the original."
   - **Licenses:** "pillow-heif bundles the x265 HEVC encoder (GPL). jpeglib is MPL-2.0. This tool is for personal use."
   - **Test:** `python -m unittest tests.test_pixelator_server` and `node tests/pixelator.e2e.cjs` (set `PYTHON` if not using `.venv`).
3. `docs/project-context.md`: update Stack (Python 3.10+, the five packages, the browser page), Run, Test, Key paths (`bulk-speed-pixelator.pyw`, `pixelator_server.py`, `bulk-speed-pixelator-index.html`, `requirements.txt`, `tests/make_fixtures.py`, `tests/inspect_output.py`), the gotchas E1, E5, E24 and E25, and the privacy line: "Local server on 127.0.0.1 with a random token. Copies keep GPS and all metadata (D-007, D-012)."
4. `AGENTS.md`: under the existing bullet, add `- Start point is bulk-speed-pixelator.pyw. Server code is pixelator_server.py. Copies change only the pixels under the boxes and the EXIF thumbnail. Record product decisions in docs/decision-log.md.`

### Regenerate and validate

Run in this order:

1. `.venv/bin/python -m unittest tests.test_pixelator_server -v`: all pass.
2. `node tests/pixelator.e2e.cjs`: all pass.
3. `python3 -m unittest discover -s tests -p 'test_shared_skills.py'`: OK.
4. `git diff --check HEAD`: no output.
5. The proof searches in Phase 3 steps 9-10 and Phase 4 step 1.

Checks this environment cannot run (report them, do not work around them):

- Folder dialog: report `Not run: tkinter folder dialog (tkinter not installed in the Linux container). Manual check on Windows needed.`
- Windows dates: report `Not run: SetFileTime on Windows (Linux container). Covered by a fake setter and os.utime on Linux.`
- HEIC viewers: report `Not run: opening a lossless RGB 4:4:4 HEIC copy in Windows Photos. Manual check on Windows needed.`
- CI: report `New tests are not in CI. CI change needs owner approval (Python packages must be installed in CI).`

## Guardrails

### Stop and ask

- A line cited in Evidence no longer matches the file.
- `pip install -r requirements.txt` fails, or a pinned version is not available.
- A library behaves differently from E1 to E8 or E23 to E28.
- Any test needs a rule change (output folder, format, quality, metadata, GPS, waiting on save).
- A 12 MP save takes more than 15 s, or the full e2e run takes more than 5 minutes.
- The manual Windows check shows that Windows Photos cannot open a HEIC copy.

### Never

- Never write, rename or delete an original photo. Never write outside `pixelated/`.
- Never bind to anything but `127.0.0.1`. Never serve a file other than the page.
- Never rename `bulk-speed-pixelator-index.html` or create `index.html`.
- Never re-encode a whole JPEG, or a HEIC with lossy settings. Never drop or reorder a metadata segment or chunk, except as D-008, D-018 and D-019 state.
- Never keep `keep_dates.py`, the browser EXIF code or File System Access code as a fallback.
- Never skip or weaken an existing check to make a test pass.
- Never change `.github/workflows/*`.
- Never commit `.venv/`, fixtures or test output.

## Finish

### Commits and PR

1. `test: add server and fixture tests for the Python launcher` (Phase 1).
2. `feat: add Python launcher with HEIC support and exact-quality copies` (Phases 2 and 3).
3. `refactor: remove browser-only mode and keep_dates.py` (Phase 4 step 1).
4. `docs: document the Python launcher` (Phase 4 steps 2-4).

PR title: `feat: one-click Python launcher with HEIC support`. Body: follow `.github/pull_request_template.md`. List D-003 to D-019, the commands and results from "Regenerate and validate", the four "Not run" lines, the GPS-kept warning, the HEIC size note and the license notes.

### Done when

- `tests.test_pixelator_server`: all tests named in Phase 1 step 3 pass.
- `node tests/pixelator.e2e.cjs` ends with `0 failed`.
- The proof searches in Phase 3 steps 9-10 and Phase 4 step 1 return the expected results.
- `git ls-files | grep -c "keep_dates"` prints `0`.
- `.venv/bin/python pixelator_server.py --no-browser --pick <fixture folder>` prints a `http://127.0.0.1:` URL, and opening that URL shows the start screen with an enabled Open folder button.

### Model and effort

Sonnet, high effort: several layers (server, page, e2e), binary format work (JPEG blocks, PNG chunks) and expected "Not run" checks.
