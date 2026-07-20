# Tamlil Plan 2–3 Backlog — Carried-Forward Items

**Context:** These items were identified during Plan 1 (Local Editor + Backend) implementation and are ready for Plan 2 (GPU Worker Container) and Plan 3 (AWS Infrastructure).

## Plan 2: GPU Worker Container

### Data Validation & Error Handling

- **Pydantic Transcript validation on PUT:** Add a Pydantic `TranscriptModel` to `server/app.py` that validates the incoming transcript structure on `PUT /api/recordings/{rid}/transcript`. This also provides automatic 422 responses for malformed bodies (currently only 409 for version conflicts).

- **Correct 409 vs. 422 status codes:** Currently, missing `version` in a PUT body gets a 409. Should return 422 (validation error) for malformed requests and 409 only for stale-version conflicts.

### Cross-Recording Integrity

- **Pass `rid` to `markSaved()`:** The store's `markSaved(version)` should accept an optional `recordingId` parameter so that autosave can verify it's saving the correct recording. Guards against stale fetches that complete out-of-order when user rapidly switches recordings.

### EditorScreen Load & Fetch Robustness

- **Load-effect stale-fetch cleanup:** `EditorScreen` loads the transcript in a `useEffect`. If the user navigates back and forth between recordings quickly, multiple fetches can race. Add an AbortController to cancel in-flight requests on cleanup (when recording.id changes or component unmounts).

- **Fetch timeout for PUT:** Autosave's `api.putTranscript()` has no timeout. Add a 10s timeout so that hung network requests don't hang the UI indefinitely; fail gracefully to `setSaveState('idle')` to let the user retry.

### Speaker Assignment Hardening

- **`assign_speakers` empty-segment case:** The fixture conversion handles empty-diarization segments (noise clusters filtered by min_share). Test this explicitly: a transcript with zero diarization segments should fall back to SPEAKER_00 cleanly.

- **`assign_speakers` speaker-inheritance branch:** When a segment has no diarization overlap, it currently inherits from `prev`. Test the edge case: first segment with no overlap should use the most-spoken speaker globally, not `None`.

- **Full unit test suite for `assign_speakers`:** Expand `server/tests/test_convert.py` with cases for: (a) empty diarization; (b) diarization-only (no whisper segments); (c) 100% overlapping diarization; (d) multiple noise clusters.

### UI Export Error Handling

- **Export failure UI:** Currently, if the export POST fails, `run()` sets `setBusy(false)` and swallows the error. Add a per-dialog error state and display: "ייצוא נכשל — בדוק את החיבור ונסה שוב" with a retry button.

### Confidence Threshold Fixture

- **Add a confidence < 0.75 segment:** Fixture transcripts currently carry `confidence: 1.0` for all segments (Whisper's default for passing segments). When the real Whisper worker lands in Plan 2, add a single low-confidence segment (e.g., `confidence: 0.6`) to `fixtures/raw/whisper{1,2,3}.txt` output so that the wavy-underline UI is exercised by the e2e test.

## Plan 3: AWS Infrastructure

### Deployment & Asset Management

- **Bundle Hebrew font for WeasyPrint in Lambda:** `server/export/pdf_export.py` uses `font-family: "David"` (system-installed on dev machines). Lambda functions have no system fonts. Plan 3 must: (a) bundle a Hebrew TTF (e.g., Noto Sans Hebrew) in the Lambda layer; (b) update the CSS to reference it; (c) test PDF rendering in a Lambda-local environment.

### Security & Validation

- **Slug-validate `rid` and per-route owner enforcement:** Currently, any `rid` (e.g., `rec1`) can be accessed by anyone. Plan 3 adds Cognito auth and per-user recording ownership. Validate that `rid` is a safe URL slug and that the authenticated user owns the recording before serving or modifying transcripts.

### Transcript Versioning & Legal Holds

- **Consider retained transcript version snapshots:** Tamlil's transcripts are legal documents (court deposition recordings). Plan 3 should explore: (a) keeping a changelog of all versions on DynamoDB for audit trails; (b) optional "lock" flag to prevent edits (legal hold); (c) per-version timestamp + editor identity for compliance. This is a future consideration; defer detailed design to Plan 3 kickoff.
- New Recording button + upload flow (accepted formats: m4a/mp3/wav/ogg/opus) — user-approved deferral to after Plan 2; wire to the worker when it exists.
