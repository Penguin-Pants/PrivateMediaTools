# Codex implementation plan for reliable video pixelation

**Status** • Planned against [PR #7](https://github.com/Penguin-Pants/Local-Video-Pixelator/pull/7). All milestones below are pending. This document describes future work.

## Start here

Read [project context](project-context.md), [current behavior](../README.md) and repository instructions. Work from current main. Recheck each observation before changing code. Implement one milestone at a time in dependency order. Begin each defect with a failing synthetic test. Record the failing assertion, fix, passing command, platform and remaining gaps in the implementation PR. Keep each milestone independently reversible.

| Order | Original request | Depends on | Completion evidence |
| --- | --- | --- | --- |
| A | 5. Regression fixtures | Current baseline | Reproducers and measured baseline |
| B | 1. Face coverage | A | Annotated tracks and browser review |
| C | 3. Export verification | A, B for mask evidence | Deliberately damaged outputs rejected |
| D | 4. Large files | A, C for end-to-end checks | Resource measurements and recovery tests |
| E | 5. Compatibility and delivery | A through D | Platform matrix and verified packages |

Keep one local MP4 or MOV, offline MediaPipe, Chrome and Edge, the existing one-click launcher and five-minute idle exit. Keep block size as the only quality control, pixelation only, existing bitrate matching and per-track toggles. Preserve the source and publish to the same filename under `pixelated/` without overwriting. Retain the current confirmation and unchanged-copy path when no boxes are active. **Item 2 is excluded.** Keep GPS and other requested metadata. Never upload clips, crops, reports or device identifiers.

## A. Establish the baseline

- [ ] Run the commands below before changes. Record Python, PyAV, FFmpeg, FFprobe and ExifTool versions. Generate all fixtures in temporary directories. Keep expected trajectories, packet times and masks independent of the functions under test.
- [ ] In `tests/test_pixelator.py`, feed `Tracker.add` two equal boxes of width 0.17 at horizontal positions 0.2, 0.3, 0.4, 0.6, 0.7 and 0.8. Mirror the second trajectory with 1 minus x. Use equal vertical positions and 30 fps. Select only the first track. Reproduce the first track returning left after crossing. Repeat with distinct moving textures and shuffled detection order.
- [ ] Generate two seconds of H.264 and one second of PCM in MOV. Remux the same video with only audio delayed 500 ms using FFmpeg `-itsoffset` on a second input. Confirm equal packet bytes and distinct start times independently with FFprobe. Demonstrate that current `media.verify` accepts this pair. This demonstrates a verification gap, without implying normal export introduces delay.
- [ ] Record peak process-tree memory, temporary bytes and cancellation latency for small and large inputs. Separate Python allocations from external processes. Land each regression test alongside its fix. Treat missing tools or skipped integration suites as incomplete baseline evidence.

## B. Keep the selected face covered and expose uncertainty

1. **Represent evidence.** In `tracking.py`, retain stable track IDs and normalized upright coordinates. Record the last detector observation separately from optical flow, interpolation and held boxes. Use presentation timestamps (PTS) and the stream time base for elapsed time. Keep a bounded history. A prediction must never reset the detector observation clock.
2. **Associate detections.** Replace greedy distance matching in `Tracker.add` with one-to-one assignment using predicted motion, box overlap, scale and a short-lived appearance descriptor from reliable observations. Include an unmatched option. Reject implausible motion and ambiguous ties. Use deterministic tie handling. Calibrate thresholds on labeled fixtures and record false matches and misses. Keep descriptors in memory only.
3. **Recover gaps.** Extend `Tracker._start`, `finish` and `Clip.track_forward` with bounded backward and forward passes around reliable anchors. Require consistent motion and appearance for reconnection. Interpolate by PTS within a scene. Preserve padding and holds. Flag stale predictions, conflicting directions, exits and gaps beyond the current two-second window. Stop at cuts. Keep ambiguous candidates separate and never enable another track to cover a gap.
4. **Support corrections.** In `media.py`, derive review intervals per track with inclusive start and end frames, reason and evidence. Keep manual boxes authoritative. Allow a correction to propagate over a chosen interval with preview and undo. Commit edits only after success. Preserve disabled tracks and previous edits on cancellation.
5. **Expose review.** Extend `app.py`'s `info` response with intervals and a clip revision. In `local-video-pixelator-index.html`, mark the timeline with text and accessible controls. Add **Jump to next problem** in PTS order, show the selected track and reason and seek to the first affected frame. Refresh after edits and toggles. Discard stale preview responses and clear intervals on file replacement. Summarize unresolved intervals in the existing export confirmation without blocking export.

**Pass when** the distinctive crossing follows the selected subject in every labeled frame, the indistinguishable crossing raises a warning at the point of ambiguity and no disabled track is enabled. Check known face interiors against planned masks, excluding unavoidable geometric overlap. Test late detection, occlusion longer than two seconds, re-entry, scene cuts, fast motion, profiles, dim scenes and variable timing. Verify correction, undo and keyboard navigation in both browsers. Report missed frames and incorrect assignments separately. A completely undetected face can still require manual review.

## C. Verify the temporary export before publication

- [ ] Freeze the edit revision, block size, rotation and enabled tracks at export start. Derive expected regions from `Clip.boxes` for each PTS. Check the actual per-plane block grid in `encode` before encoding against an independent reference, including chroma alignment, partial blocks, overlaps and 10-bit samples. Inject skipped, shifted and wrong-size operations to prove detection.
- [ ] During `verify`, decode the temporary output alongside the source in presentation order. Compare textured regions with a reference mosaic and the original. Calibrate lossy tolerances separately for supported codecs and bit depths with positive and omitted-mask controls. Reject demonstrable missed edits. Surface flat, tiny or inconclusive regions as warnings. Preserve bitrate matching. Distinguish correct rendering from a correct choice of face.
- [ ] Extend `payloads` and `verify` to stream comparisons by mapped track. Check packet count, size, bytes, presentation and decode times and duration for copied streams. Compare exact rational times on a shared movie timeline. Preserve relative offsets, edit lists' playback effects, audio priming and end padding. Never independently zero each stream. Handle absent timestamps explicitly. Test initial delay, midstream drift, missing packets, reordered streams and valid time-base rescaling. Reject the 500 ms case even when hashes agree.
- [ ] For re-encoded video compare presentation order, every PTS, displayed duration and last sample end. Distinguish edit-list duration from sample-table duration as in `video_duration`. Preserve variable timing, average rate, codec, dimensions, pixel format, bit depth, aspect ratio, rotation, color tags, HDR10 mastering and HLG base. Retain chapter and stream checks. Report dropped Dolby Vision metadata separately.
- [ ] Group ExifTool differences by global, stream, QuickTime and filesystem fields. Show original and output values locally, including creation date, GPS, make, model and Live Photo ID. Label generated path and size changes. Check restored modification time and Windows creation time at filesystem precision. Keep successful warnings visible in the report and give failures a stage, track or frame, expected value and observed value.

**Pass when** corrupted controls fail before rename or hard link and leave no published file. Valid controls and the unchanged-copy path pass. Keep the source signature check and final cancellation check. Include one test that retries after failure without rescanning an unchanged clip.

## D. Handle long videos and interrupted exports

1. In `quicktime.py`, replace whole-file reads and repeated byte copies in `repair` with bounded atom header reads and seeks. Validate size, extended size, parent boundaries, nesting and offsets. Locate source metadata regardless of movie header position. Match tracks by verified mapping. Restore sample descriptions, media handlers and media headers without changing sample tables. Refuse ambiguous mappings.
2. For FFmpeg's trailing movie header, rebuild only affected structures in a job-owned temporary file. Recompute ancestor lengths. Keep media data offsets fixed. Reject unsupported layouts before writing. Stream large tables in chunks. Reopen after ExifTool to check restored descriptions and payloads. Test malformed lengths, leading source headers, unsupported leading destination headers and 64-bit offsets.
3. In `media.export`, estimate simultaneous space for the encoded intermediate, remux, repair, ExifTool copy and safety margin on the actual output volume. Show required and available bytes before encoding. Recheck at stage boundaries and handle disk exhaustion mid-write. Preserve originals, existing outputs and unrelated temporary files.
4. Bound frame buffers, packet comparisons and report generation. Measure per-frame PTS, track history and browser response growth separately. Page or spill long-lived records to job-local storage if needed. Expose scan, encode, remux, repair, tag copy, verification and publication stages through `app.py`. Check cancellation between chunks and terminate and reap child processes. Clean up job files on success, failure and cancellation.

**Pass when** a sparse fixture exceeding 4 GiB exercises large offsets without reading media payloads during repair. With equal metadata and 10 times the media bytes, peak repair memory stays within 16 MiB of baseline. Measure real 4K end-to-end memory separately. Inject cancellation at every long stage, disk exhaustion, source replacement and a competing output creation. Verify cleanup, unchanged source hashes and dates, no overwrite and successful retry.

## E. Run compatibility checks and prepare delivery

| Suite | Coverage | Required evidence |
| --- | --- | --- |
| Timing and video | MP4/MOV, H.264/HEVC, 8/10-bit, 24/30/60/120/240 fps, VFR, slow motion, 4K, portrait and landscape | Exact timing and orientation including 1,977 frames at 1/600 with 39,538 sample ticks and 39,537 edit ticks. Retain 593100/19769 |
| Audio and data | AAC, PCM, multiple audio tracks, subtitles, chapters, timecode and six distinct Apple mebx descriptions | Stream mapping, timing, payloads and descriptions intact after tag copy |
| Device-specific | APAC, HDR10, HLG, Dolby Vision base layer, GPS and Live Photo ID | Record actual fixture provenance, base layer playback and differences. Mark unavailable cases untested |
| Recovery | Corrupt files, long Unicode paths, low space, cancellation, existing output and locked files | Actionable errors and clean retry |
| Windows | Fresh portable installation and cumulative update over previous installation, Chrome and Edge offline | Launch, select one file, correct a track, export, inspect report and confirm idle shutdown |

Use representative combinations plus targeted edge cases. Keep expensive real-time and large fixtures separate from fast tests. Use only synthetic fixtures in the repository. Any separately authorized device validation stays local. Never infer APAC support from AAC tests.

### Validation commands and handoff

Run from the repository root in the project virtual environment.

```sh
ffmpeg -version
ffprobe -version
exiftool -ver
python -m unittest discover -s tests -v
python scripts/validate-skills.py
git diff --check
```

Check `packaging/windows/build.py` for new runtime modules. Extend `packaging/windows/verify.ps1` beyond its two named suites to include applicable media and new regression tests. Verify the Portable Windows workflow runs them against the extracted build. Record suite names, counts, skips and reasons. Include synthetic screenshots for UI changes.

For the implementation release, verify a cumulative update ZIP against the full build, list compatible base versions and files, test extraction over the previous version and document rollback from a backup. Include checksums, test evidence, residual privacy risks and unsupported cases in the release PR. Resolve review findings and rerun checks on its final commit. This plan alone authorizes no release.
