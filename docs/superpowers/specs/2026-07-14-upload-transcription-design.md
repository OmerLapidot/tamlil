# Sub-project 2: Upload + GPU Transcription + Quotas — Design

Date: 2026-07-14
Status: approved by Omer (SageMaker async; owner unlimited / guest 2×2h / new users 2×2h; + logout button)

## Goal

Let a logged-in user upload their own audio, have it transcribed in the cloud
(the ivrit.ai Whisper + pyannote pipeline on a scale-to-zero GPU), and manage
their recordings — all within their isolated per-user space (sub-project 1).
the second user is capped at 2 recordings × ≤2h each. Plus a header log-out button.

## Decisions

- **GPU:** SageMaker **async** inference endpoint, ml.g5.xlarge, min instances 0
  (scale to zero; ~few-min cold start). Audio never leaves the AWS account.
- **Quotas:** default 2 recordings × ≤2h; `owner` overridden to unlimited.
  Count enforced at upload (presign); duration enforced in the worker (ffprobe).
- **Logout:** best-effort Basic Auth logout (browser re-prompt), labeled.

## Storage layout (extends sub-project 1)

- Raw upload (private, not web-served): `users/<user>/uploads/<rid>.<ext>`
- Playable audio (served by CloudFront `/audio/<user>/*`): `audio/<user>/<rid>.<ext>`
- Transcript: `users/<user>/<rid>.json`
- `users/<user>/recordings.json` entries gain: `status` ∈ {processing, ready,
  failed}, optional `error`, `audioUrl` `/audio/<user>/<rid>.<ext>`.

## Flow

1. **Presign:** `POST /api/recordings` `{filename, contentType}` → backend
   slug-safe rid, **count-quota check** (403 if at limit) → returns
   `{rid, uploadUrl}` (presigned S3 PUT to `users/<user>/uploads/<rid>.<ext>`).
2. **Upload:** browser PUTs the file straight to S3 (presigned; ≤5GB single PUT).
   Client-side pre-check warns on likely-too-long files (best-effort duration
   via an `<audio>` element).
3. **Transcribe:** `POST /api/recordings/<rid>/transcribe` → backend writes a
   `status: processing` placeholder entry to `recordings.json`, then
   `sagemaker-runtime invoke_endpoint_async` with an S3 input pointer to a small
   JSON `{user, rid, audioKey, ext}`.
4. **Worker (GPU container):** reads the input JSON, downloads the audio,
   ffprobe **duration ≤2h guard**, ffmpeg → 16 kHz mono, faster-whisper
   (ivrit-ai turbo CT2, `language=he`, word timestamps), pyannote diarization,
   merge via the existing `assign_speakers` logic, build `transcript.json`
   (start/end/speaker/text/confidence per segment), then: write
   `users/<user>/<rid>.json`, copy audio → `audio/<user>/<rid>.<ext>`, and
   update the `recordings.json` entry to `status: ready` (title from filename,
   real durationSec). On any handled failure (duration exceeded, decode error)
   → `status: failed` + `error`.
5. **Status:** the frontend list polls while any entry is `processing`; ready
   entries open normally; failed entries show an error with delete/retry.
6. **Delete:** `DELETE /api/recordings/<rid>` removes transcript + audio +
   uploads object + the `recordings.json` entry (frees a quota slot).

Known limitation (v1): a hard worker crash (vs. a handled failure) leaves the
entry `processing`; the user deletes + retries. A later SNS→Lambda failure
hook can auto-mark such jobs failed.

## Quota policy (backend)

Env-driven: `TAMLIL_QUOTA_MAX_RECORDINGS` (default 2),
`TAMLIL_QUOTA_MAX_HOURS` (default 2), `TAMLIL_QUOTA_UNLIMITED` (comma list,
e.g. `owner`). Count checked at presign; duration in the worker.

## Security / isolation

All new paths are under `users/<user>/…` and `audio/<user>/…`; the presigned
URL is scoped to the caller's own upload key; the worker writes only to the
job's user prefix; the edge already 403s cross-user `/audio`. `rid` and
`<ext>` are slug/allowlist-validated. The SageMaker execution role is scoped
to the data bucket.

## Build phases (each its own plan + implement/review cycle)

- **Phase A — backend + logout:** presign/transcribe(stub)/delete endpoints,
  quota policy, `status` in recordings.json, DELETE; frontend upload +
  status + delete + **logout button**. Transcription invocation is stubbed
  (feature-flagged) so this ships and is testable without the GPU.
- **Phase B — GPU worker + SageMaker infra:** the worker container (transcription
  logic validated locally), the CDK SageMaker async endpoint (scale-to-zero,
  IAM, autoscaling), and wiring the real `invoke_endpoint_async`.
- **Phase C — deploy + live verify:** deploy, upload a real short clip as guest,
  confirm it transcribes into their space, owner can't see it, quota enforced.

## Non-goals (v1)

Multipart resumable uploads; SNS crash-recovery; transcode normalization
(serve the original container); editing quotas via UI; audit log (Plan 3+).
