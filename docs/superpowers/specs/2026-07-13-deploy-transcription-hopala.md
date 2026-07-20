# Deploy Tamlil to transcription.example.com — Design

Date: 2026-07-13
Status: approved by Omer (deploy mode + go-ahead)

## Goal

Put the working Tamlil editor live at `https://transcription.example.com`,
gated by a single shared password, serving the real transcripts. Cost
optimized: backend scales to zero when idle (cold start acceptable).

## Decisions (from user)

- **Access:** one shared password at the edge (HTTP Basic Auth). Not
  multi-user Cognito auth (that remains Plan 3). User accepted that real
  litigation transcripts will live in a private S3 bucket behind one
  shared secret.
- **Data:** the real recordings (server/data + audio), not synthetic.
- **Cost:** scale-to-zero backend → **AWS Lambda container image** (via
  Lambda Web Adapter, so FastAPI/uvicorn runs unchanged), not App Runner
  (which bills a warm instance continuously).

## Existing infra (reused)

- AWS account `<AWS_ACCOUNT_ID>`; site region `eu-central-1`; CloudFront cert
  region `us-east-1`.
- Route 53 hosted zone for `example.com`: `<HOSTED_ZONE_ID>` (already
  delegated). Referenced via `fromHostedZoneAttributes` so `cdk synth`
  runs offline.
- CDK v2 TypeScript, cert-stack + app-stack pattern (mirrors a sibling
  CDK project).

## Architecture

```
                 transcription.example.com
                          │
                   CloudFront distribution
        (viewer-request CloudFront Function = Basic Auth on ALL paths)
        ├── default  → S3 SiteBucket (OAC)         static Vite build
        ├── /api/*   → Lambda Function URL (OAC,    FastAPI container
        │             AWS_IAM; CloudFront signs)
        └── /audio/* → S3 DataBucket (OAC)          rec*.m4a
                          │
                    S3 DataBucket (private, BLOCK_ALL)
                      recordings.json, rec*.json (transcripts)
                      audio/rec*.m4a
```

- **Frontend:** unchanged code. It already fetches same-origin `/api/...`
  and `/audio/...` (relative), so CloudFront path routing needs no client
  change. Built with Vite → S3 SiteBucket.
- **Backend:** FastAPI unchanged, packaged as a Lambda container image
  with the AWS Lambda Web Adapter extension. `TAMLIL_STORAGE=s3`.
  A Hebrew font is bundled so WeasyPrint PDF export renders (not tofu).
- **Storage:** `storage.py` gains an S3 backend (env-switched;
  local-files mode retained for dev). Optimistic concurrency preserved:
  S3 conditional `PutObject` (`IfMatch=ETag`) → `412` maps to the
  existing `409` conflict. Layout: `recordings.json`, `{id}.json` at
  bucket root (read by Lambda); `audio/{id}.m4a` (served by CloudFront).
- **Gate:** a CloudFront Function (viewer-request, JS) checks the
  `Authorization` header against `Basic base64(user:pass)`; missing/wrong
  → `401` + `WWW-Authenticate`. The credential is injected at synth from
  env vars (`TAMLIL_BASIC_AUTH_USER`, `TAMLIL_BASIC_AUTH_PASS`) and lives
  only in the deployed function — **never in git or chat**. Applied to
  every behavior, so nothing (frontend, api, audio) is reachable
  unauthenticated.
- **Function URL hardening:** Lambda Function URL auth = `AWS_IAM`;
  CloudFront uses Origin Access Control to sign requests, so the URL is
  not independently callable even if discovered.
- **DNS/cert:** ACM cert (us-east-1) for `transcription.example.com`,
  DNS-validated in the existing zone; Route 53 A + AAAA alias → the
  distribution.

## Deploy flow (user runs; credentialed)

`infra/scripts/deploy.sh` (mirrors hopala's `deploy.sh`):
1. Preflight: require AWS creds + `TAMLIL_BASIC_AUTH_USER/PASS` set.
2. `cdk deploy` CertStack (us-east-1) then AppStack (eu-central-1) —
   CDK builds & pushes the Lambda container image as an asset (no manual
   ECR steps).
3. Build frontend → `aws s3 sync dist → SiteBucket`.
4. Upload real data: `server/data/*.json → DataBucket/`,
   `frontend/public/audio/*.m4a → DataBucket/audio/`.
5. CloudFront invalidation.

The real data and audio are gitignored, so they never enter the repo;
they are uploaded straight to the private bucket at deploy time.

## Security posture (explicit)

- Real litigation transcripts in a private, encrypted, BLOCK_ALL S3
  bucket; sole access control is the shared Basic Auth password at
  CloudFront. TLS ≥ 1.2 enforced. This is the user's accepted trade-off
  for a fast, usable deploy; upgrading to per-user Cognito auth is Plan 3.
- No secrets in git: password supplied via env at deploy; `.env` and
  data/audio stay gitignored.

## Non-goals (unchanged)

Multi-user auth, upload/transcription engine (Plans 2–3), CI/CD
(manual deploy, like example.com), retained transcript history.

## Validation the build CAN do locally (no AWS creds)

- `storage.py` S3 backend: unit tests with `moto`.
- Container: `docker build`, run it, curl `/api/health`, and exercise
  DOCX + PDF export **in-container** (retires the WeasyPrint-on-Linux +
  Hebrew-font risk).
- Basic Auth CloudFront Function: unit test the JS logic.
- `cdk synth`: offline (zone via attributes), validates the stacks.
- Existing suites stay green.

Final `cdk deploy` + live URL check is the user's step, via the runbook.
