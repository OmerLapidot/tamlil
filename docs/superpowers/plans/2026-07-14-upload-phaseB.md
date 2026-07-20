# Sub-project 2, Phase B — GPU worker + SageMaker async infra

> REQUIRED SUB-SKILL: superpowers:subagent-driven-development.

**Goal:** The real transcription: a GPU worker container + a scale-to-zero SageMaker async endpoint + the S3 CORS the upload needs + wiring the backend's real `invoke_endpoint_async`. Validated locally (logic + container build + cdk synth); NOT deployed (Phase C deploys, with the user's explicit GPU-cost go-ahead). Spec: `docs/superpowers/specs/2026-07-14-upload-transcription-design.md`.

## Global Constraints
- Worker output must match the app's schema and layout exactly: transcript at `users/<user>/<rid>.json` = `{version:1, speakers:{<SPKR>:"דובר N"}, segments:[{id,start,end,speaker,text,confidence}]}`; playable audio copied to `audio/<user>/<rid>.<ext>`; the `users/<user>/recordings.json` entry updated to `status:"ready"` (or `"failed"` + `error`), with `title`, `durationSec`, `audioUrl:"/audio/<user>/<rid>.<ext>"`. Reuse the max-overlap speaker-merge + <2% noise-filter logic from `server/convert_fixtures.assign_speakers` (factor into a shared module or copy verbatim; keep it identical so uploaded and seeded transcripts look the same).
- Duration guard: ffprobe the real length; if > `TAMLIL_QUOTA_MAX_HOURS` (passed in the job) → write `status:"failed", error:"exceeds 2h"`, do not produce a transcript.
- Models bundled in the image (no Hugging Face at runtime): `ivrit-ai/whisper-large-v3-turbo-ct2` (faster-whisper) + `ivrit-ai/pyannote-speaker-diarization-3.1` (+ its segmentation/embedding deps). These are ungated (used locally without a token).
- recordings.json updates from the worker must be concurrency-safe against user edits — read-modify-write with the same optimistic pattern (retry on conflict a few times; the worker only touches its own entry).
- No secrets in git. cdk synth stays offline. NO deploy in Phase B.

## Tasks

### B1 — GPU worker container (SageMaker BYOC inference)
Files: `worker/` (new): `worker/Dockerfile`, `worker/serve.py` (or `app.py`), `worker/transcribe.py` (pipeline), `worker/merge.py` (shared speaker-merge, or import server's), `worker/tests/`.
- SageMaker inference contract: an HTTP server (Flask/FastAPI + uvicorn/gunicorn) with `GET /ping` → 200, `POST /invocations` → does the job. Async SageMaker downloads the S3 InputLocation object and POSTs its bytes to `/invocations`; the body is JSON `{user, rid, audioKey, ext, maxHours, dataBucket}`.
- `/invocations` handler: download `audioKey` from S3 → ffprobe duration (guard) → ffmpeg → 16 kHz mono wav → faster-whisper (`language="he"`, word timestamps, the ivrit-ai turbo ct2 model, `device="cuda"` with CPU fallback) → pyannote diarization → merge (shared logic) → build transcript.json → write `users/<user>/<rid>.json`, copy audio → `audio/<user>/<rid>.<ext>`, update `recordings.json` entry `status:"ready"`. On guard/exception → `status:"failed"` + `error`. Return `{"status": "..."}`.
- Base image: an NVIDIA CUDA runtime (e.g. `nvidia/cuda:12.*-runtime-ubuntu22.04`) + python + ffmpeg + faster-whisper (ctranslate2) + pyannote.audio (torch) + boto3. Bundle models into the image (COPY from a build stage that downloads them, or `huggingface-cli download` at build). Pin the torch/pyannote/huggingface_hub compat set that worked locally (torch 2.7, huggingface_hub<1, the weights_only=False patch).
- **Local validation (no GPU):** `docker build worker/` succeeds; and prove the pipeline logic on CPU against a SHORT real Hebrew clip (≤30s; reuse a slice of a fixture or a tiny sample) — run `transcribe.py` (device cpu) and assert it yields a valid transcript.json with ≥1 segment and Hebrew text, and the merge produces דובר-N speakers. (CUDA can't run on the Mac; CPU proves the logic.) Capture evidence.
- Tests: unit-test the merge (matches assign_speakers), the schema of the produced transcript, the duration guard (mock ffprobe > limit → failed), the recordings.json update.

### B2 — SageMaker CDK + S3 CORS + IAM + wire invoke
Files: `infra/lib/worker-stack.ts` (new) or extend app-stack; `infra/bin/app.ts`; `server/app.py` (real invoke behind the flag); `infra/lib/app-stack.ts` (data bucket CORS + Lambda env/IAM).
- **S3 data bucket CORS** (REQUIRED for the presigned browser upload): `dataBucket.addCorsRule({allowedMethods:[PUT,GET,HEAD], allowedOrigins:['https://transcription.example.com'], allowedHeaders:['*'], maxAge})`.
- SageMaker: `CfnModel` (from the worker ECR image asset — build via `ecr_assets.DockerImageAsset` for `../worker`), `CfnEndpointConfig` with **AsyncInferenceConfig** (OutputConfig S3 = `s3://dataBucket/sm-output/`, optional SNS), instance `ml.g5.xlarge`, initialInstanceCount 1; `CfnEndpoint`. Application Auto Scaling: register the endpoint variant, **min capacity 0**, max 1; target-tracking on `ApproximateBacklogSizePerInstance` (=1) + a step policy on `HasBacklogWithoutCapacity` to scale 0→1 (this is the scale-to-zero recipe). SageMaker execution role: S3 read/write on the data bucket + ECR pull + CloudWatch logs.
- App wiring: the Lambda gets `TAMLIL_TRANSCRIBE_ENABLED=true`, `TAMLIL_SM_ENDPOINT=<name>`, and `sagemaker:InvokeEndpointAsync` on the endpoint. `transcribe` (flag on) writes the job JSON to `users/<user>/uploads/<rid>.job.json` and calls `sagemaker-runtime invoke_endpoint_async(EndpointName, InputLocation=<that s3 uri>, InvocationTimeoutSeconds=...)`. Keep the flag-off path (unit tests) working.
- Region/availability: verify ml.g5.xlarge + SageMaker async in eu-central-1 at deploy (fallback note). cdk synth offline (worker image asset may defer its build to deploy, like the Lambda image — acceptable).
- Validate: `cd infra && npm test` + offline synth OK; confirm the synthesized template has the CORS rule, the async endpoint config, min-capacity-0 autoscaling, and the Lambda's invoke permission.

### B3 — local validation sweep + whole-phase review (NO deploy)
- worker: docker build OK + CPU pipeline smoke (valid transcript.json). infra: synth OK + template assertions. server/frontend suites still green. Whole-phase review (worker correctness, IAM least-privilege, scale-to-zero config, CORS scoped to the app origin, no secrets). Merge to main. Then STOP and present the Phase C deploy + GPU cost to the user for explicit go-ahead.
