# Sub-project 2, Phase A — Upload backend + UI (transcription stubbed)

> REQUIRED SUB-SKILL: superpowers:subagent-driven-development.

**Goal:** Ship the upload/quota/status/delete plumbing (backend + frontend), with the actual GPU transcription **stubbed behind a flag** so it's built and unit-tested without any GPU. Phase B adds the real worker; Phase C deploys everything together. Spec: `docs/superpowers/specs/2026-07-14-upload-transcription-design.md`.

## Global Constraints
- Builds on the multi-user layout: all keys under `users/<user>/…` + `audio/<user>/…`; every route derives the user via `current_user(request)` (x-tamlil-user; 'local' locally) and passes it to storage. Slug-validate `rid`; allowlist the upload extension (`m4a|mp3|wav|ogg|opus`).
- `recordings.json` entries gain `status` ∈ {processing, ready, failed} and optional `error`. Existing entries (no status) are treated as `ready` (back-compat).
- Quota policy from env: `TAMLIL_QUOTA_MAX_RECORDINGS` (default 2), `TAMLIL_QUOTA_MAX_HOURS` (default 2), `TAMLIL_QUOTA_UNLIMITED` (comma list, e.g. `owner`). Count checked at presign; a `ready|processing` recording counts toward the limit, `failed` does not.
- Transcription invocation is behind `TAMLIL_TRANSCRIBE_ENABLED` (default off). Off → `transcribe` just creates the `processing` entry and does not invoke SageMaker (Phase B wires the real invoke). No SageMaker/boto sagemaker calls in Phase A code paths when the flag is off.
- All suites green: server pytest, frontend vitest + build, infra unchanged. NO deploy in Phase A. Commit per task.

## Tasks

### A1 — Backend: quota + presign + status + transcribe(stub) + delete
Files: server/storage.py, storage_s3.py (entry helpers + status), server/app.py (routes + quota), server/quotas.py (new), server/tests/*.
- storage: `add_or_update_recording(user, entry)` and `delete_recording(user, rid)` that read-modify-write `users/<user>/recordings.json` (S3: under the existing lock/IfMatch pattern; local: file). `delete_recording` also removes `users/<user>/<rid>.json`, `audio/<user>/<rid>.*`, and `users/<user>/uploads/<rid>.*` (best-effort, ignore missing). `list_recordings` unchanged (returns entries incl. status; injects `status:'ready'` default if absent).
- quotas.py: `max_recordings(user) -> int|None` (None = unlimited), `max_hours(user) -> float`, from env with defaults; `owner` (or TAMLIL_QUOTA_UNLIMITED) → None.
- app.py routes (all user-scoped, ValueError→400):
  - `POST /api/recordings` `{filename, contentType}` → validate ext from filename; count current `ready|processing` entries; if `max_recordings(user)` is not None and count ≥ it → 403 `{"error":"quota"}`; gen rid (uuid8, slug); presigned S3 PUT URL to `users/<user>/uploads/<rid>.<ext>` (boto3 `generate_presigned_url('put_object', ..., ExpiresIn=900)`; local mode → a stub URL + a note that local upload isn't supported, or a local `PUT /api/local-upload/<rid>` fallback — keep local simple: return `{rid, uploadUrl: null, local:true}` and skip). Return `{rid, uploadUrl, key}`.
  - `POST /api/recordings/{rid}/transcribe` `{filename}` → write a `processing` entry `{id:rid, title: filename-stem, status:'processing', durationSec:0, audioUrl: "/audio/<user>/<rid>.<ext>"}`; if `TAMLIL_TRANSCRIBE_ENABLED` → (Phase B) invoke; else no-op. Return the entry.
  - `DELETE /api/recordings/{rid}` → `delete_recording(user, rid)`; 204.
- Tests (moto + TestClient with x-tamlil-user): presign returns a URL whose key is `users/<user>/uploads/<rid>.<ext>`; bad ext → 400; quota: seed 2 entries for guest, 3rd presign → 403; owner (unlimited) → no 403; transcribe creates a processing entry; delete removes entry+transcript+audio; cross-user delete of another's rid → 404/no-op; status default 'ready' for legacy entries.

### A2 — Frontend: upload + status + delete
Files: frontend/src/api/client.ts (presignUpload, startTranscribe, deleteRecording), frontend/src/components/RecordingList.tsx (New Recording button, status, delete, polling), styles.
- client: `presignUpload({filename,contentType})`, `uploadToS3(url, file)` (PUT), `startTranscribe(rid, filename)`, `deleteRecording(rid)`.
- RecordingList: "＋ הקלטה חדשה" button → hidden file input (accept audio/*). On pick: client-side best-effort duration check via an `<audio>`/`URL.createObjectURL` (warn if > maxHours*3600, but let backend be the source of truth); presign → PUT to S3 → startTranscribe → optimistic add to the list as "מתמלל…". Handle 403 quota → alert "הגעת למכסה (N הקלטות)". 
- Status per row: `processing` → "מתמלל…" muted + spinner, not clickable; `failed` → error + retry/delete; `ready` → normal. Poll `listRecordings` every ~5s while any row is `processing`.
- Delete button per row (confirm) → deleteRecording → refresh.
- Tests: a small test that presign→upload→transcribe is called on file pick (mock fetch), and a processing row renders "מתמלל…" and isn't a link. Keep proportionate.

### A3 — Verify + review + merge (NO deploy)
- server pytest + frontend vitest + build green. Whole-phase review. Merge to main. (Deploy waits for Phase B's worker so uploads don't stick "processing" in prod.)
