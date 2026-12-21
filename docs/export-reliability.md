# Export reliability

Keep the original movie intact. Publish a pixelated copy only after strict track,
picture and metadata checks. Test with synthetic media and keep user files local.

| Phase | Acceptance gate |
| --- | --- |
| 1 | Inspect movie and track timing before encoding |
| 2 | Preserve the movie clock during assembly |
| 3 | Restore copied timing only for matching physical samples |
| 4 | Diagnose mismatches and recover before discarding encoded video |
| 5 | Rehearse risky copies before expensive encoding |
| 6 | Restore saved work only for unchanged movies and support deletion |
| 7 | Explain progress and offer a local report without personal data |
| 8 | Exercise successful exports and deliberate corruption |
| 9 | Validate the Windows package and document outstanding hardware tests |

Keep release validation separate from synthetic regression results. A real iPhone
recording is never required for cloud tests.

Phase 1. Inspect source clocks, tables and audio padding before encoding. Checked with test_inventory.

Phase 2. Keep original movie timescale when assembling edited video. Checked with test_remux_clock.

Phase 3. Restore matching copied sample timelines without replacing chunk offsets. Checked with 12 synthetic MOV combinations, test_full_export and test_size_and_tracks.

Phase 4. Diagnose timing changes and retry assembly once using the encoded picture. Checked with test_retry_uses_one_encode and test_offset.

Phase 5. Check source structure on open and rehearse complex tracks before encoding. Checked with test_preflight_stops_before_encode and test_full_export.

Phase 6. Save and restore edits locally for content-matched originals. Checked with test_recovery, test_clip_selection and Chrome 159.

Phase 7. Offer local redacted diagnostics after a failed export. Checked with 17 message tests and Chrome 159 download and recovery flow.

Phase 8. Cover timing matrices, HLG, edits and corruption and compare padding per stream. Checked with 69-test suite plus expanded 12-test clock suite.

## Release evidence and limits

The Linux suite passed 73 tests. Chrome 159 exercised opening, drawing, follow
and undo, cancellation, export, local restoration, deletion and a redacted JSON
download. The Windows workflow runs the new recovery and clock tests against
the extracted runtime including the bundled media tools.

First review traced open, save, preflight, retry, verification and exclusive
publication. The rehearsal uses a generated black picture. The retry keeps the
newly encoded picture until verification succeeds. The existing final gates
still reject missing masks and an intentional half-second audio shift.

Second review checked multi-track interleaving and file identity. Per-stream
padding comparison now tolerates changes in physical packet interleaving and
rejects actual padding changes. Matching names alone cannot restore edits.
No timing tolerance or check bypass was added.

### Manual release checks still required

On a Windows machine, back up the existing installation, overlay the update and
open the same original after restarting the app. Check the restored edits,
selected faces and block size. Export and review the first and last seconds and
the points where faces enter or leave. Compare the output audio timing, rotation,
color, tags and file dates against the original. Repeat using an iPhone recording
with spatial audio, a Dolby Vision recording with an HDR base and a real movie
over 4 GiB. Keep recordings and reports local. The sparse large-file test only
exercises header handling. No private phone footage or Edge session was available
for these checks. Do not claim compatibility with every iPhone recording.

Phase 9. Build the Windows update and extend extracted runtime verification. Checked with cross-build, byte comparison against the full package and SHA-256.
