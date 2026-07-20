# Tamlil — Hebrew Transcription Web App: Design

Date: 2026-07-13
Status: approved by Omer (architecture, editor UX, worker/error/testing sections)

## Purpose

A hosted web app for Omer, colleagues, and clients that turns Hebrew audio
recordings into speaker-labeled, timestamped transcripts that can be
validated against the audio, edited in place, and exported to DOCX/PDF.
Replaces the manual pipeline run locally on 2026-07-12/13 (whisper.cpp +
pyannote + python-docx) with a self-serve product.

## Decisions made during brainstorming

- **Hosted for multiple users** (not a local tool). Invite-only accounts;
  each user sees only their own recordings.
- **Engine: self-hosted ivrit.ai Whisper** (best Hebrew accuracy; legal
  content makes accuracy the priority). Amazon Transcribe rejected on
  Hebrew quality; Bedrock Data Automation rejected — English-only today,
  Bedrock has no ASR. Bedrock may later serve auxiliary LLM features
  (summaries, speaker-name suggestions); it is not in v1 scope.
- **Scale target: light** — a few files/week. GPU must scale to zero.
- **Architecture: all-AWS serverless** (Approach A) — one AWS account
  holds all client data; sensitive legal audio stays in one place.

## Architecture

| Piece | Service | Role |
|---|---|---|
| Frontend | React SPA (Vite) on S3 + CloudFront | Hebrew RTL UI: upload, job list, editor, export |
| Auth | Cognito user pool | Invite-only; admin page creates users |
| API | API Gateway + Lambda (Python) | Presigned uploads, job CRUD, transcript save, export |
| Metadata | DynamoDB (single table) | Recordings, jobs, ownership, transcript version |
| Files | S3, private, KMS-encrypted | Audio, transcript.json, exports |
| Worker | SageMaker async inference endpoint, ml.g5.xlarge, min instances 0 | faster-whisper (ivrit-ai turbo CT2) + pyannote diarization |
| Export | Lambda container image | DOCX (python-docx RTL logic) + PDF (WeasyPrint) |

**Region:** il-central-1 (Tel Aviv) preferred for data residency; verify
SageMaker async + g5 availability at implementation time, fall back to
eu-central-1.

**Cost at target scale:** ~$2–8/month; GPU ~$1–2 per audio-hour;
zero GPU cost while idle.

## Data flow

1. Browser requests presigned multipart URL → uploads audio directly to S3.
2. API creates job record (DynamoDB), invokes SageMaker async endpoint
   with `{s3_key, job_id}`.
3. Worker: ffmpeg → 16 kHz mono WAV → faster-whisper (he, word timestamps)
   → pyannote diarization → merge (max-overlap speaker assignment; drop
   speaker clusters under 2% of speaking time; gaps inherit previous
   speaker) → write `transcript.json` to S3.
4. S3 event Lambda flips job to `ready`. UI polls job status (no
   WebSockets at this scale).
5. Editor loads `transcript.json` + presigned audio URL.
6. Saves PUT the full transcript JSON with a version number.
7. Export Lambda renders DOCX/PDF from current JSON → presigned download.

### transcript.json schema

```json
{
  "version": 3,
  "speakers": {"SPEAKER_00": "דובר 1"},
  "segments": [
    {"id": "s1", "start": 0.0, "end": 2.9, "speaker": "SPEAKER_00",
     "text": "...", "confidence": 0.91}
  ]
}
```

## Editor UX (core screen)

- Sticky top audio player: waveform strip, play/pause, ±5s, speed
  0.75×–2×. Native `<audio>` + presigned S3 URL (byte-range seeking works
  natively).
- Transcript: scrollable segment rows — timestamp, colored speaker chip,
  text. RTL layout throughout.
- **Click-to-seek:** click timestamp/chip → seek to `segment.start` and
  play. Reverse sync: `timeupdate` + binary search highlights and
  auto-scrolls the current segment (toggle to disable auto-scroll).
- **Editing:** contenteditable per segment (RTL); Enter/blur commits, Esc
  cancels. Speaker reassign per segment; global speaker rename; merge
  with previous; split at cursor. Debounced autosave (2s) with
  "נשמר / שומר..." indicator.
- **Validation aid:** segments with low Whisper confidence get an amber
  underline.
- **Export:** DOCX or PDF; toggles for timestamps and speaker names;
  exports current edited state.

## Worker container

One Docker image: faster-whisper + ivrit-ai/whisper-large-v3-turbo-ct2 and
pyannote.audio 3.x + ivrit-ai diarization pipeline, models baked in at
build time (no runtime HuggingFace pulls). Pin the compatibility set
discovered 2026-07-13: python 3.12, torch==2.7.1, torchaudio==2.7.1,
huggingface_hub<1.0, and the torch.load weights_only=False patch for
pyannote checkpoints.

## Error handling

- Upload: client-side type/size validation (500 MB cap), multipart with
  retry.
- Worker: failures mark job `failed` with Hebrew human-readable reason;
  SageMaker async retries once; CloudWatch alarm emails Omer on failure.
- Long files: async endpoint timeout set to maximum (~1h processing
  ≈ 10× realtime headroom for 3h+ recordings).
- Edit conflicts: version number; stale PUT → 409 → UI offers reload.
- Security: private KMS-encrypted buckets; short-lived presigned URLs;
  every API route enforces `owner` from the Cognito claim.

## Testing

- Unit: merge/diarization logic; DOCX RTL run-splitting; export options.
- Integration: worker container locally against a 1-minute Hebrew fixture;
  asserts valid transcript JSON with ≥2 speakers.
- E2E (Playwright): upload fixture → ready → click segment → player time
  jumps → edit text → export DOCX downloads.
- Build order: editor first, running locally against the three existing
  transcripts from 2026-07-12/13 as fixtures, before AWS wiring.

## Out of scope (v1)

- Live/streaming transcription; mobile apps; team/sharing features;
  Bedrock LLM extras (summaries, speaker-name suggestions); billing;
  self-signup; languages other than Hebrew.
