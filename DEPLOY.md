# Deploying Tamlil

This is the runbook for deploying Tamlil to an AWS account you control. It
assumes the CDK infra in `infra/` is already committed (stacks `TamlilCert`
and `TamlilApp` — see `infra/lib/`). Architecture and design rationale live
in `docs/superpowers/specs/2026-07-13-deploy-transcription-hopala.md`.

The deploy is a manual, credentialed step — there is no CI/CD for this
project.

Throughout, `transcription.example.com` / `example.com` /
`<AWS_ACCOUNT_ID>` / `<HOSTED_ZONE_ID>` are placeholders for your own
values. Nothing environment-specific is committed: `infra/config.ts` and
`deploy.sh` read it all from the environment.

## Configure your deployment target

Set these before anything else (`infra/config.ts` and `deploy.sh` both read
them):

```bash
export TAMLIL_DOMAIN_NAME=transcription.example.com   # the app hostname
export TAMLIL_ZONE_NAME=example.com                   # its Route 53 hosted zone
export TAMLIL_HOSTED_ZONE_ID=<HOSTED_ZONE_ID>         # that zone's id
# optional guardrail — deploy.sh warns if your credentials point elsewhere:
export TAMLIL_AWS_ACCOUNT=<AWS_ACCOUNT_ID>
```

The hosted zone must already exist and be the authoritative zone for
`TAMLIL_ZONE_NAME`; the stacks create the subdomain records and the ACM
certificate inside it. The zone is referenced by fixed attributes rather
than a lookup, so `cdk synth` runs with no AWS credentials.

Optional quota tuning (see "Quotas" below):

```bash
export TAMLIL_QUOTA_MAX_RECORDINGS=2   # per-user cap on concurrent recordings
export TAMLIL_QUOTA_MAX_HOURS=2        # per-recording duration cap, hours
export TAMLIL_QUOTA_UNLIMITED=alice    # comma-separated users exempt from both
```

## Prerequisites

- **AWS credentials** for the target account, with permissions to
  deploy CloudFormation/CDK stacks (S3, CloudFront, Lambda, ACM, Route 53,
  IAM, ECR, SageMaker). Verify with:
  ```bash
  aws sts get-caller-identity
  ```
- **Docker**, running locally. `cdk deploy` builds the backend as a Lambda
  container image (`server/Dockerfile`) and pushes it to ECR as part of the
  deploy — Docker must be up for this step to succeed.
- **Node 20+** and npm (for `infra/` and `frontend/`).
- **Install infra dependencies** — required on every fresh clone, since
  the CDK app (`cdk.json` → `npx ts-node bin/app.ts`) imports `aws-cdk-lib`
  and the local `lib/` modules from `infra/node_modules`:
  ```bash
  cd infra && npm ci && cd ..
  ```
  (`deploy.sh` also runs this automatically before `cdk deploy`, so you
  don't strictly need to run it by hand for a deploy — but you do need it
  for the one-time `cdk bootstrap` below, which uses the local CDK CLI.)
- **One-time only** — CDK bootstrap in both regions used by this app
  (`TamlilCert` deploys to us-east-1 because ACM certs for CloudFront must
  live there; `TamlilApp` deploys to eu-central-1):
  ```bash
  cd infra
  ACCT="$(aws sts get-caller-identity --query Account --output text)"
  npx cdk bootstrap "aws://$ACCT/us-east-1"
  npx cdk bootstrap "aws://$ACCT/eu-central-1"
  cd ..
  ```
  Skip this if the account/regions have already been bootstrapped for CDK.
  (Requires the infra deps above; run that step first.)

## Set up the per-user credentials

Tamlil is gated by HTTP Basic Auth enforced at the CloudFront edge, with a
separate `username:password` credential per user (see the security caveat
below). Credentials are read from a **users file** at `cdk synth`/deploy
time only — never hardcoded, never committed.

Create `.users.deploy` at the repo root, one `username:password` per line:

```
alice:her-strong-password
bob:his-strong-password
```

- The file is **gitignored** (`.users.deploy` / `.users.deploy*`) and holds
  **plaintext passwords** — never commit it, and don't type the passwords on
  a command line where they'd land in shell history. Edit it in your editor,
  or write it with a quoted here-doc.
- One entry per line. Blank lines and lines starting with `#` are ignored.
  The username/password split is on the **first** colon, so a password may
  itself contain colons.
- Default path is the repo-root `.users.deploy`. To keep the file elsewhere,
  point `TAMLIL_USERS_FILE` at an absolute path instead.

Both `cdk deploy`/`cdk synth` (`infra/lib/app-stack.ts`) and `deploy.sh` read
this same file to bake each credential into the CloudFront Basic Auth
function (`infra/functions/basic-auth.js`). The deploy never prints the
file's contents, and the file itself never enters git.

## Deploy

From the repo root:

```bash
bash infra/scripts/deploy.sh
```

What it does (all steps are idempotent — safe to re-run):

1. **Preflight** — confirms AWS credentials work, the users file exists and
   is non-empty (`.users.deploy`, or `$TAMLIL_USERS_FILE` if set), and Docker
   is running. Exits with a clear message (the file's contents are never
   printed) if anything is missing.
2. **`cdk deploy TamlilCert TamlilApp`** — deploys the ACM cert stack
   (us-east-1) first, then the app stack (eu-central-1: S3 buckets, the
   Lambda container backend, the CloudFront distribution + Basic Auth
   function, Route 53 records). Writes `infra/cdk-outputs.json` (gitignored).
3. **Reads the stack outputs** (site/data bucket names, CloudFront domain,
   API Function URL) from `cdk-outputs.json`.
4. **Builds and syncs the frontend** — `npm ci && npm run build` in
   `frontend/`, then `aws s3 sync dist/ s3://<SiteBucket> --delete --exclude 'audio/*'`.
5. **Invalidates CloudFront** — the CDK outputs don't include a
   distribution ID, so the script derives it from the distribution's
   domain name via `aws cloudfront list-distributions`, then invalidates
   `/*`.
6. Prints the live URL.

**`deploy.sh` never touches transcript/audio data.** That data lives in the
private DATA bucket under a per-user layout (`users/<user>/…` transcripts,
`audio/<user>/…` audio) and is created/edited **live** by users. A data
upload here would clobber live edits, so routine deploys only ever push code
(frontend / infra / Lambda). Seeding or migrating data is a separate one-time
script — see below.

### One-time: migrate data from the single-tenant layout

**Only relevant if you ran an earlier, single-tenant version of this app.**
A fresh deploy needs no migration — new users simply start empty, and their
recordings are created through the upload flow.

The single-tenant deploy put data at the DATA bucket root
(`recordings.json`, `rec*.json`, `audio/rec*.m4a`). The multi-user backend
expects a per-user layout. Migrate once with:

```bash
TAMLIL_MIGRATE_USER=<owner-username> \
TAMLIL_SEED_USER=<optional-second-username> \
TAMLIL_MIGRATE_RECS="rec1 rec2 rec3" \
  bash infra/scripts/migrate-multiuser.sh
```

It copies the root data into `users/<owner>/…` + `audio/<owner>/…`
(rewriting `audioUrl`s), optionally seeds an empty account for a second
user, and is **non-destructive** (it never deletes the old root keys) and
idempotent (it no-ops if `users/<owner>/recordings.json` already exists).
After verifying the live site under the new layout, it prints the
`aws s3 rm` commands to remove the old root keys.

## Verify

```bash
curl -u your-username:your-password https://transcription.example.com/api/health
# -> {"ok":true}
```

Open `https://transcription.example.com` in a browser — you should get a
native browser Basic Auth prompt before anything loads (the gate applies
to every path: the app shell, `/api/*`, and `/audio/*`).

A `401` with no prompt, or content loading with no prompt, means the Basic
Auth CloudFront Function isn't attached to that behavior — check
`infra/lib/app-stack.ts`.

**The `/api/health` GET above only proves reads work.** Reads and writes go
through the same CloudFront → Lambda Function URL origin path, but writes
(PUT/POST with a JSON body) additionally carry a body digest header
(`x-amz-content-sha256`, see `frontend/src/api/sign.ts`) — a bug in that
origin path would make GETs succeed while every PUT/POST 403s. That 403 can also come back disguised as a
normal-looking HTML page if the distribution has a SPA-style error fallback
that rewrites 403/404 to 200 `/index.html` (this app deliberately has none —
see `infra/lib/app-stack.ts` — precisely so a real API failure surfaces as
an error, not as HTML masquerading as success). So verification is
incomplete without exercising the write paths directly:

1. **Autosave (PUT).** Open the site, pick a recording, edit a segment's
   text. Watch for the save indicator to show "נשמר ✓" (saved). Reload the
   page and confirm your edit is still there — this proves the
   `PUT /api/recordings/{id}/transcript` returned 200 and was persisted to
   S3, not silently dropped or 403'd.
2. **Export — DOCX (POST).** Open the export dialog, choose Word (DOCX),
   download it, and open the file in Word/LibreOffice/Pages — it should
   open as a normal document, not an error page.
3. **Export — PDF (POST).** Same, but choose PDF. Confirm the downloaded
   file actually starts with the `%PDF-` magic bytes and isn't HTML:
   ```bash
   head -c 5 ~/Downloads/תמלול.pdf
   # -> %PDF-
   ```
   If it opens as garbled text or a browser error page, or `head` shows
   `<!doctype ` / `<html` instead of `%PDF-`, the export POST 403'd and
   what got downloaded is an HTML error body mislabeled as a PDF — the
   write path is broken even though `/api/health` looked fine.

## Cost

- **Lambda (backend):** scales to zero — no charge when idle. Cold start
  after idle periods is on the order of a few seconds (container image,
  Lambda Web Adapter). No cost for sitting unused overnight/between uses.
- **S3 + CloudFront:** pennies per month at low data volume and traffic
  (a handful of transcripts + audio files, low request volume). CloudFront
  invalidations beyond the free tier are also negligible at this scale.
- **SageMaker async endpoint (the GPU worker):** this is the one line item
  that is *not* pennies. The endpoint runs on `ml.g5.xlarge` and is
  configured to scale to **zero** instances when idle (see the
  Application Auto Scaling policies in `infra/lib/app-stack.ts`), so you
  pay only while a transcription job is in flight — plus a cold start of
  several minutes to bring an instance up from zero. Check current
  `ml.g5.xlarge` pricing in your region before deploying, and confirm on
  the SageMaker console that the endpoint actually returned to 0 instances
  after your first job.
- No always-on compute (no App Runner, no EC2, no Fargate) — this was the
  explicit reason for choosing a Lambda container image over App Runner.

## Security caveat

Transcripts and audio sit in a private, encrypted S3 bucket (`BLOCK_ALL`
public access) behind HTTP Basic Auth enforced at the CloudFront edge, with
**one credential per user** (from `.users.deploy`). The edge function tags
each request with the authenticated username; the backend scopes every
transcript read/write to that user's private `users/<user>/…` prefix, and
the edge isolates `/audio/*` so a user can only fetch their own audio. So
no user can see another's recordings. Access is granted or revoked per user
by editing the users file and redeploying.

Know what this is *not* before you put anything sensitive behind it:

- **No audit log.** There is no request-level record of who accessed what.
- **Basic Auth caveats.** No sessions, no logout, no lockout or rate
  limiting on failed attempts; credentials are sent on every request.
- **Plaintext credential store.** `.users.deploy` holds passwords in
  plaintext on the deploying machine, and they are baked into the
  CloudFront Function source at deploy time — anyone who can read the
  function's configuration in your AWS account can read every password.
  Treat them as shared secrets, not as real user credentials, and never
  reuse a password from anywhere else.
- **No encryption beyond S3-managed at rest + TLS in transit.**

This edge gate was an explicit, accepted trade-off to get a working deploy
quickly — see
`docs/superpowers/specs/2026-07-13-deploy-transcription-hopala.md`. A real
identity system (self-service accounts, SSO, audit log) is out of scope.

**Add, remove, or rotate a user** by editing `.users.deploy` and
re-running the deploy:

```bash
# Edit .users.deploy — add or remove a `username:password` line, or change
# an existing password — then redeploy:
bash infra/scripts/deploy.sh
```

This redeploys the CloudFront Function with the current set of credentials;
anyone whose line you removed (or whose password you changed) loses access
the moment the deploy completes, without affecting the other users.

### Quotas

Upload limits are per-user and read from the Lambda's environment (set by
`infra/lib/app-stack.ts` from the `TAMLIL_QUOTA_*` variables above, with
`server/quotas.py` supplying the fallbacks):

| Variable | Default | Meaning |
| --- | --- | --- |
| `TAMLIL_QUOTA_MAX_RECORDINGS` | `2` | Max `ready`+`processing` recordings a user may hold at once. A `failed` entry frees its slot. |
| `TAMLIL_QUOTA_MAX_HOURS` | `2` | Max duration of a single recording, in hours. Enforced by the worker via `ffprobe`, not at upload time. |
| `TAMLIL_QUOTA_UNLIMITED` | *(empty)* | Comma-separated usernames exempt from both caps. |

`TAMLIL_QUOTA_UNLIMITED` **replaces** the list rather than adding to it, so
it must name every user who should be uncapped. It defaults to empty: every
account is capped unless you opt one out.

The count cap is checked twice — at presign and again at transcribe, which
is the authoritative gate, since transcribe is what creates the entry that
counts.

### How the backend is protected

The backend is a Lambda **container image built for ARM64** (the image
bundles the Lambda Web Adapter binary, so the function architecture must
match the machine that builds it — Colima or Docker Desktop on Apple
Silicon build ARM64 natively). Its Function URL is `AuthType: NONE`
(publicly reachable), but CloudFront injects a secret `x-origin-verify`
header on every origin request and the FastAPI app rejects anything
without it — so the Function URL cannot be used directly to bypass the
edge Basic Auth gate. `deploy.sh` generates that machine secret
(`TAMLIL_ORIGIN_SECRET`) automatically if it is unset; you don't need to
manage it.

## Rollback / teardown

To remove the app stack while **keeping the data**:

```bash
cd infra
npx cdk destroy TamlilApp
```

`SiteBucket` and `DataBucket` are created with `RemovalPolicy.RETAIN`, so
`cdk destroy` will tear down the CloudFront distribution, Lambda function,
and Route 53 records but **leave both S3 buckets and their contents
intact**. Re-running `deploy.sh` restores service and does not touch the
data at all — the per-user transcripts/audio in the retained data bucket
are reused as-is (deploy only pushes code, never data), and
`migrate-multiuser.sh` is not needed again since the `users/<user>/…` keys
already exist.

To fully remove everything, including the retained buckets and the cert:

```bash
cd infra
npx cdk destroy TamlilApp
# then empty + delete the buckets manually (RETAIN means CDK won't do this):
aws s3 rm "s3://<SiteBucketName>" --recursive
aws s3 rb "s3://<SiteBucketName>"
aws s3 rm "s3://<DataBucketName>" --recursive
aws s3 rb "s3://<DataBucketName>"
npx cdk destroy TamlilCert
```

Bucket names are in `infra/cdk-outputs.json` from the last deploy, or via
`aws cloudformation describe-stacks --stack-name TamlilApp --region eu-central-1`.

## One-time DNS/cert notes

- The Route 53 A/AAAA alias records for `transcription.example.com` and the
  ACM certificate (DNS-validated) are both created **by the CDK stacks
  themselves** (`TamlilCert` issues the cert in us-east-1;
  `TamlilApp` creates the alias records in the existing `example.com` hosted
  zone, `<HOSTED_ZONE_ID>`). No manual DNS steps are required.
- First deploy: ACM certificate validation via DNS can take a few minutes
  after `TamlilCert` creates the validation record — `cdk deploy` waits for
  it automatically before proceeding, so the first deploy may take longer
  than subsequent ones.
