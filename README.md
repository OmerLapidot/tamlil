# Tamlil — Hebrew transcription editor

Tamlil (תמליל) turns Hebrew audio into a speaker-labelled transcript you can
correct by hand and export to Word or PDF with correct right-to-left layout.

It is a small, complete system rather than a library: a React editor, a
FastAPI backend, a GPU transcription worker (Whisper + speaker diarization),
and the CDK infrastructure to run all of it serverlessly on AWS.

**This repo ships with no audio and no transcripts.** See
[Bring your own audio](#bring-your-own-audio).

---

## Table of contents

- [What it does](#what-it-does)
- [The transcription pipeline](#the-transcription-pipeline)
- [Repository layout](#repository-layout)
- [Local development](#local-development)
- [Bring your own audio](#bring-your-own-audio)
- [Export formats](#export-formats)
- [Testing](#testing)
- [AWS deployment](#aws-deployment)
- [Limits and caveats](#limits-and-caveats)
- [License](#license)
- [בעברית](#בעברית)

---

## What it does

The editor UI is entirely in Hebrew, RTL.

- **Synced playback** — audio player with speed control (0.75×–2×); clicking a
  segment's timestamp seeks to it, and the active segment is highlighted as
  the audio plays.
- **Segment editing** — edit text in place, reassign a segment to a different
  speaker, merge adjacent segments, or split one at the caret.
- **Speaker names** — rename the diarizer's `SPEAKER_00` labels to real names;
  the mapping applies across the transcript and into exports.
- **Confidence hints** — segments whose Whisper `avg_logprob` maps to low
  confidence are visually flagged so you know where to check.
- **Autosave with conflict detection** — every save carries a version; a
  stale write gets HTTP 409 rather than silently clobbering a newer edit.
- **Export** — DOCX or PDF, with optional timestamps and speaker names.
- **Upload and transcribe** (deployed mode only) — upload an audio file from
  the browser, watch it move through `processing` → `ready`, delete it when
  done. Per-user quotas apply.

Multi-user, when deployed: each user authenticates with their own HTTP Basic
Auth credential and sees only their own recordings and audio.

## The transcription pipeline

`worker/` is a self-contained GPU container. Given a job, it runs:

```
source audio (m4a/mp3/wav/ogg/opus)
  → ffprobe            duration guard against the user's quota
  → ffmpeg             transcode to 16 kHz mono WAV
  → faster-whisper     Hebrew ASR  → segments + avg_logprob
  → pyannote.audio     diarization → speaker turns
  → merge.py           overlap-match each ASR segment to a speaker,
                       drop speakers below a 2% share of total speech,
                       map avg_logprob → a confidence score
  → transcript JSON    {version, speakers, segments}
```

Both models default to the [ivrit.ai](https://www.ivrit.ai/) Hebrew releases:

| Role | Default model | Override |
| --- | --- | --- |
| ASR | `ivrit-ai/whisper-large-v3-turbo-ct2` | `TAMLIL_WHISPER_MODEL` |
| Diarization | `ivrit-ai/pyannote-speaker-diarization-3.1` | `TAMLIL_DIARIZATION_MODEL` |

Weights are **not** in this repo. `worker/Dockerfile` downloads them into the
image's `HF_HOME` at build time, so the runtime container needs no Hugging
Face network access (`HF_HUB_OFFLINE=1`).

The worker runs on CUDA when a GPU is present (`float16`) and falls back to
CPU (`int8`) otherwise. CPU is for proving the pipeline logic locally — it is
not meant to be fast.

In deployed mode the worker is a SageMaker **asynchronous inference**
endpoint that scales to zero: `server/app.py` writes a small job JSON to S3
and calls `invoke_endpoint_async`; the worker picks it up, transcribes, and
writes the transcript back to the data bucket, flipping the recording's
status to `ready` (or `failed`).

## Repository layout

```
frontend/   React 19 + TypeScript + Vite. RTL Hebrew UI, zustand state.
server/     FastAPI backend. Transcript CRUD, presigned uploads, quotas,
            DOCX/PDF export. Runs locally with uvicorn, deployed as an
            ARM64 Lambda container image behind the Lambda Web Adapter.
worker/     GPU transcription container (faster-whisper + pyannote), served
            over SageMaker's /ping + /invocations contract.
infra/      AWS CDK (TypeScript): S3, CloudFront + Basic Auth edge function,
            Lambda, SageMaker async endpoint, ACM, Route 53.
e2e/        Playwright end-to-end tests.
docs/       Design specs and implementation plans written during the build.
```

Storage has two interchangeable backends behind `server/storage.py`: local
filesystem for development, S3 for deployment (`TAMLIL_STORAGE=s3`). Both use
the same per-user key layout — `users/<user>/recordings.json`,
`users/<user>/<rid>.json`, `audio/<user>/<rid>.<ext>`.

## Local development

Local mode runs the **editor and exports only**. It does not transcribe:
there is no local upload path, and the GPU worker is not wired into the local
server. You bring pre-computed Whisper + diarization output and load it as
fixtures (next section).

### Prerequisites

- **uv** — [install](https://docs.astral.sh/uv/getting-started/installation/)
- **Node 20+**
- **pango**, required by WeasyPrint for PDF export:
  ```bash
  brew install pango          # macOS
  ```

On macOS, WeasyPrint needs `DYLD_LIBRARY_PATH=/opt/homebrew/lib` to find
libpango. It is required whenever you run the server or pytest.

### Setup

```bash
cd server && uv sync && cd ..
cd frontend && npm install && cd ..
```

### Run

Two terminals:

```bash
# backend, port 8500
cd server
DYLD_LIBRARY_PATH=/opt/homebrew/lib uv run uvicorn app:app --port 8500
```

```bash
# frontend, port 5173 (proxies /api to the backend)
cd frontend
npm run dev
```

Open <http://localhost:5173>. With no `x-tamlil-user` header, the backend
serves the user `local`, reading from `server/data/users/local/`.

## Bring your own audio

There is no sample audio in this repository and no fixture generator that
invents one. `server/convert_fixtures.py` converts *your* ASR + diarization
output into the transcript JSON the app reads.

Create these two directories (both gitignored):

```
fixtures/raw/whisper1.txt        whisper.cpp stdout for recording 1
fixtures/raw/audio1_diar.json    pyannote diarization output for recording 1
fixtures/audio/rec1.m4a          the audio itself
```

**`whisperN.txt`** — whisper.cpp stdout format, one segment per line:

```
[00:00:00.000 --> 00:00:04.120]  שלום, אפשר להתחיל?
[00:00:04.120 --> 00:00:09.880]  כן, בבקשה.
```

**`audioN_diar.json`** — a JSON array of diarization turns:

```json
[
  {"start": 0.0,  "end": 4.2,  "speaker": "SPEAKER_00"},
  {"start": 4.2,  "end": 9.9,  "speaker": "SPEAKER_01"}
]
```

Then edit the `FIXTURES` list at the bottom of `server/convert_fixtures.py`
so the ids, filenames, and titles match what you created, and run:

```bash
cd server
uv run python convert_fixtures.py
```

This writes transcripts to `server/data/users/local/` and copies the audio to
`frontend/public/audio/` for Vite to serve. Re-run it after the e2e suite,
which edits fixtures as it goes.

To generate that input from scratch, run the worker's pipeline directly —
`worker/transcribe.py`'s `run_pipeline()` takes an audio path and returns the
finished transcript dict, skipping the whisper.cpp/pyannote file formats
entirely.

## Export formats

Both formats group consecutive segments by the same speaker into a single
turn, then render each turn as one paragraph:

```
‫דובר 1 [02:14]: הטקסט של הדובר, מחובר משאר המקטעים הרצופים שלו.‬
```

Speaker name and timestamp are each independently toggleable in the export
dialog; with both off you get clean prose.

- **DOCX** (`python-docx`) — sets `w:bidi` on the section and RTL paragraph
  direction on every paragraph, so Word treats the document as right-to-left
  rather than merely right-aligned. Title as Heading 1.
- **PDF** (`WeasyPrint`) — A4, 22 mm/18 mm margins, `dir="rtl"`, Hebrew font
  stack (David → Arial Hebrew → Noto Sans Hebrew).

The layout is a conventional Israeli interview/deposition transcript —
speaker-prefixed turns with optional timecodes. It is not certified for any
court's filing requirements; check your own before relying on it.

## Testing

```bash
cd frontend && npx vitest run                                          #  33 tests
cd server   && DYLD_LIBRARY_PATH=/opt/homebrew/lib uv run pytest -v    # 149 tests
cd worker   && uv run pytest -v                                        #  57 tests
cd infra    && npx vitest run                                          #  10 tests, edge auth fn
cd e2e      && npx playwright test                                     # end-to-end
```

The first four suites run on a fresh clone with no extra setup. The Python
suites use `moto` to fake S3, so no AWS credentials are needed anywhere in the
test suite, and the worker tests stub the models rather than downloading them.

**The Playwright suite is the exception:** it drives the real editor against
recording `rec1`, so it only runs once you have supplied your own audio and
run `convert_fixtures.py` (see [Bring your own audio](#bring-your-own-audio)).
On a clone with no fixtures it will fail at the first selector. Playwright
starts both dev servers itself.

`cd infra && TAMLIL_PREVIEW=1 npx cdk synth` validates the whole stack offline
— no AWS credentials, no domain, no users file.

## AWS deployment

Full runbook: **[DEPLOY.md](DEPLOY.md)**. Shape of it:

```
                    Route 53 + ACM
                          │
                   CloudFront distribution
       ┌──────────────────┼──────────────────┐
       │   every behavior runs a viewer-request
       │   CloudFront Function: Basic Auth +
       │   per-user /audio/* isolation
       │                  │                  │
   /  (SPA)           /api/*             /audio/*
   S3 site bucket   Lambda (FastAPI,    S3 data bucket
                    ARM64 container)    (private, OAC)
                          │
              invoke_endpoint_async
                          │
              SageMaker async endpoint
              ml.g5.xlarge, scales to ZERO
              (faster-whisper + pyannote)
```

Notable pieces:

- **Auth is per-user Basic Auth at the edge**, not a shared password.
  Credentials come from a gitignored `.users.deploy` file (one
  `username:password` per line) read at synth time and baked into the
  CloudFront Function. The function overwrites an `x-tamlil-user` header with
  the authenticated username, which the backend uses to scope every read and
  write; a client cannot spoof it.
- **The Lambda Function URL is `AuthType: NONE`** but CloudFront injects a
  secret `x-origin-verify` header that the app requires, so the URL cannot be
  used to bypass the edge gate.
- **Scale to zero**, both tiers. Lambda is idle-free by nature; the GPU
  endpoint uses a target-tracking policy on backlog plus a step-scaling
  policy on `HasBacklogWithoutCapacity` to get from 0 → 1 instance, which
  target tracking alone cannot do.
- **Buckets are `RETAIN`** — `cdk destroy` leaves your data intact.

Deploy with:

```bash
export TAMLIL_DOMAIN_NAME=transcription.example.com
export TAMLIL_ZONE_NAME=example.com
export TAMLIL_HOSTED_ZONE_ID=Z0123456789ABCDEFGHIJ
bash infra/scripts/deploy.sh
```

Nothing environment-specific is committed: `infra/config.ts` reads all of it
from the environment and falls back to non-functional placeholders.

## Limits and caveats

Worth knowing before you build on this:

- **No audio ships with the repo**, and local mode cannot transcribe. Local
  development is editor + export only.
- **Basic Auth is the whole authorization story.** No sessions, no logout
  (beyond a browser-hack button), no rate limiting, no audit log. Passwords
  live in plaintext in `.users.deploy` and are baked into the CloudFront
  Function source at deploy time — anyone with read access to your AWS
  account can recover them. Treat them as shared secrets.
- **The GPU endpoint is the real cost.** It scales to zero, but an
  `ml.g5.xlarge` is not cheap while running, and a cold start from zero takes
  several minutes. Confirm it returned to zero after your first job.
- **Hebrew only.** The ASR call passes `language="he"` unconditionally.
- **Quotas are simple counts**, defaulting to 2 concurrent recordings of ≤2h
  each per user. Duration is enforced in the worker, after upload, so an
  over-long file is uploaded and *then* rejected.
- **No CI/CD.** Deployment is a manual, credentialed step.
- **Single-region assumptions.** The app stack pins `eu-central-1`; only the
  ACM certificate lives in `us-east-1`, as CloudFront requires.
- **`docs/` is a build log, not a manual.** Those specs and plans were
  written while building and describe intent at the time; where they and the
  code disagree, the code is right.

## Why I built this

I wrote up how this was built and what it taught me:
[English](https://hopala.io/en/blog/hebrew-legal-transcription.html) · [עברית](https://hopala.io/blog/hebrew-legal-transcription.html)

## License

MIT — see [LICENSE](LICENSE). Copyright (c) 2026 Omer Lapidot.

---

## בעברית

**תמליל** היא אפליקציית ווב לתמלול, עריכה וייצוא של הקלטות בעברית. היא הופכת
קובץ אודיו לתמליל מסומן־דוברים, נותנת לתקן אותו ידנית בעורך, ולייצא ל‑Word או
ל‑PDF בפריסת RTL תקינה.

### מה יש כאן

- **עורך בעברית מלאה (RTL)** — נגן מסונכרן עם בקרת מהירות (0.75×–2×), קפיצה
  לפי חותמת זמן, עריכת טקסט במקום, שינוי שיוך דובר, מיזוג ופיצול מקטעים,
  ושינוי שמות הדוברים.
- **סימון ביטחון נמוך** — מקטעים שהמודל היה פחות בטוח בהם מסומנים ויזואלית.
- **שמירה אוטומטית** עם זיהוי התנגשויות (HTTP 409), כך שעריכה ישנה לא דורסת
  חדשה.
- **ייצוא ל‑DOCX ול‑PDF** עם חותמות זמן ושמות דוברים — כל אחד מהם ניתן לכיבוי.

### צינור התמלול

ffmpeg ← faster-whisper ← pyannote ← מיזוג. שני המודלים הם מודלי
[ivrit.ai](https://www.ivrit.ai/) לעברית:
`ivrit-ai/whisper-large-v3-turbo-ct2` לתמלול ו‑
`ivrit-ai/pyannote-speaker-diarization-3.1` להפרדת דוברים. המשקלים אינם
נמצאים ב‑repo — הם נצרבים לתוך ה‑image של ה‑worker בזמן ה‑build.

### חשוב לדעת

- **ה‑repo לא כולל שום קובץ אודיו ושום תמליל.** יש להביא הקלטות משלכם — ראו
  [Bring your own audio](#bring-your-own-audio).
- **הרצה מקומית אינה מתמללת.** מקומית רצים רק העורך והייצוא; התמלול עצמו רץ
  ב‑worker על GPU בענן.
- **ההגנה היא HTTP Basic Auth בלבד**, ברמת ה‑CloudFront, עם משתמש וסיסמה לכל
  אדם. אין ניהול משתמשים אמיתי, אין לוג גישה, והסיסמאות נשמרות כטקסט גלוי
  בקובץ מקומי שאינו נכנס ל‑git. אל תסתמכו על זה לחומר רגיש באמת.
- **העלות המשמעותית היחידה** היא ה‑endpoint של SageMaker על GPU. הוא יורד
  לאפס מכונות במנוחה, אבל עולה כסף כל עוד הוא רץ.

הוראות הפריסה המלאות ל‑AWS נמצאות ב‑[DEPLOY.md](DEPLOY.md).
