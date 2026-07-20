#!/usr/bin/env bash
# Deploy Tamlil to your own AWS account + domain.
#
#   export TAMLIL_DOMAIN_NAME=transcription.example.com
#   export TAMLIL_ZONE_NAME=example.com
#   export TAMLIL_HOSTED_ZONE_ID=Z0123456789ABCDEFGHIJ
#   bash infra/scripts/deploy.sh
#
# See DEPLOY.md for the full runbook (prerequisites, how to set up the
# per-user credentials file securely, verification, cost, rollback).
#
# Requires: AWS credentials for the target account (optionally pinned via
# TAMLIL_AWS_ACCOUNT, which only warns on mismatch), Docker running (CDK
# builds the backend Lambda container image), Node, and a users file
# (one "username:password" line per user — see TAMLIL_USERS_FILE below;
# never hardcode, never print, never commit).
#
# Deploys two CDK stacks (TamlilCert in us-east-1, TamlilApp in
# eu-central-1), then builds + syncs the frontend, and invalidates
# CloudFront. Does NOT touch transcript/audio data: that lives in the data
# S3 bucket and is edited live by users, so this script only ever pushes
# code (frontend/infra/Lambda) — never data. Safe to re-run: every step is
# idempotent (cdk deploy, s3 sync, CloudFront invalidation).
set -euo pipefail

# --- Paths (robust to being run from anywhere) ------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
INFRA_DIR="$REPO_ROOT/infra"
FRONTEND_DIR="$REPO_ROOT/frontend"
OUTPUTS_FILE="$INFRA_DIR/cdk-outputs.json"
# Must match infra/config.ts (same env var). Only used for the final "deployed
# -> <url>" line and the verification hint; the stacks read it via config.ts.
DOMAIN="${TAMLIL_DOMAIN_NAME:-}"
[ -n "$DOMAIN" ] || { echo "error: TAMLIL_DOMAIN_NAME is not set (e.g. transcription.example.com). See DEPLOY.md." >&2; exit 1; }
# config.ts falls back to non-functional example.com placeholders for these two,
# so an unset value would silently aim the cert + Route 53 records at a zone you
# don't own. Fail here instead, before anything is created.
[ -n "${TAMLIL_ZONE_NAME:-}" ] || { echo "error: TAMLIL_ZONE_NAME is not set (the Route 53 hosted zone, e.g. example.com). See DEPLOY.md." >&2; exit 1; }
[ -n "${TAMLIL_HOSTED_ZONE_ID:-}" ] || { echo "error: TAMLIL_HOSTED_ZONE_ID is not set (that zone's id, e.g. Z0123456789ABCDEFGHIJ). See DEPLOY.md." >&2; exit 1; }
# One "username:password" line per user (blank/`#` lines ignored). Never
# committed — see .gitignore / DEPLOY.md. Same convention app-stack.ts reads
# at synth/deploy time.
USERS_FILE="${TAMLIL_USERS_FILE:-$REPO_ROOT/.users.deploy}"

# The app's home region is fixed: the existing TamlilApp stack, both S3 buckets,
# and the Route 53 records all live in eu-central-1 (only the CloudFront ACM
# cert is in us-east-1, handled by the separate TamlilCert stack). Pin it and
# export it to the AWS SDK's region variables so the worker-image push and
# `cdk deploy` CANNOT resolve different regions. Without this, push-worker-
# image.sh (which reads AWS_REGION) and the CDK CLI (which also honors
# AWS_DEFAULT_REGION and the active profile's region) could target different
# regions -- the image would be pushed to one region while CfnModel references
# it in another, re-breaking the SageMaker image pull. Overridable via
# TAMLIL_REGION for exceptional use. Exporting AWS_REGION dominates the SDK
# chain, so CDK_DEFAULT_REGION (and thus config.appRegion) resolves to it too.
APP_REGION="${TAMLIL_REGION:-eu-central-1}"
export AWS_REGION="$APP_REGION" AWS_DEFAULT_REGION="$APP_REGION" CDK_DEFAULT_REGION="$APP_REGION"

log() { echo "-> $*"; }
die() { echo "error: $*" >&2; exit 1; }

# --- Preflight ---------------------------------------------------------------
log "preflight checks..."

if ! aws sts get-caller-identity >/dev/null 2>&1; then
  die "AWS credentials not found or invalid. Configure credentials for the target account (e.g. via 'aws configure' or SSO login) and re-run."
fi

ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
# Optional guardrail: set TAMLIL_AWS_ACCOUNT to the account you mean to deploy
# into and this warns if the active credentials point somewhere else.
if [ -n "${TAMLIL_AWS_ACCOUNT:-}" ] && [ "$ACCOUNT_ID" != "$TAMLIL_AWS_ACCOUNT" ]; then
  echo "warning: current AWS identity is account $ACCOUNT_ID, expected $TAMLIL_AWS_ACCOUNT — continuing, but double-check your credentials/profile." >&2
fi

# Never echo file contents (passwords). Only check it exists and is non-empty.
if [ ! -f "$USERS_FILE" ] || [ ! -s "$USERS_FILE" ]; then
  die "users file not found or empty: $USERS_FILE. Set TAMLIL_USERS_FILE to a file with one \"username:password\" line per user, or create $REPO_ROOT/.users.deploy. See DEPLOY.md for how to set it up securely (it must not be committed or appear in shell history)."
fi

# TAMLIL_ORIGIN_SECRET is a machine secret (not user-facing): CloudFront injects
# it as an x-origin-verify header and the app requires it, so the AuthType-NONE
# Function URL can't be used directly. The operator need not manage it — generate
# one if unset. (CloudFront header + Lambda env are set together in one deploy.)
if [ -z "${TAMLIL_ORIGIN_SECRET:-}" ]; then
  export TAMLIL_ORIGIN_SECRET="$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 40)"
  log "generated a fresh TAMLIL_ORIGIN_SECRET for this deploy"
fi

if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
  die "Docker must be installed and running — 'cdk deploy' builds the backend Lambda container image (ARM64; Colima or Docker Desktop on Apple Silicon builds it natively)."
fi

log "ok: AWS identity ($ACCOUNT_ID), users file present ($USERS_FILE), Docker running"

# --- CDK deploy ----------------------------------------------------------------
# Install infra deps first — cdk.json runs `npx ts-node bin/app.ts`, which
# imports aws-cdk-lib/constructs/the local lib modules, so infra/node_modules
# must exist (a fresh clone against an already-bootstrapped account would
# otherwise hit an unclear module-resolution error here). Mirrors the
# frontend `npm ci` before its build. Idempotent — safe to re-run.
log "installing infra dependencies (npm ci)..."
(
  cd "$INFRA_DIR"
  npm ci
)

# --- Worker image (SageMaker GPU) ----------------------------------------------
# Built + pushed OUTSIDE CDK (see push-worker-image.sh for why: SageMaker
# rejects the OCI manifest a CDK DockerImageAsset would push; this script
# pushes a Docker v2-schema-2 image to the dedicated `tamlil-worker` ECR repo).
# Must run BEFORE `cdk deploy`, because the stack update that creates SmModel
# needs the image already present. Prints the content-addressed tag, which we
# pass to CDK as context so CfnModel references this exact image.
log "building/pushing SageMaker worker image (skips if unchanged)..."
WORKER_TAG="$(bash "$SCRIPT_DIR/push-worker-image.sh")"
[ -n "$WORKER_TAG" ] || die "push-worker-image.sh did not return an image tag"
log "  worker image tag: $WORKER_TAG"

log "deploying CDK stacks (TamlilCert, TamlilApp)..."
(
  cd "$INFRA_DIR"
  npx cdk deploy TamlilCert TamlilApp --require-approval never \
    --context workerImageTag="$WORKER_TAG" \
    --outputs-file "$OUTPUTS_FILE"
)

[ -f "$OUTPUTS_FILE" ] || die "cdk deploy finished but $OUTPUTS_FILE was not written."

# --- Parse stack outputs -------------------------------------------------------
# Prefer python3 (guaranteed present); fall back to jq if python3 is missing.
log "reading stack outputs from $OUTPUTS_FILE ..."

parse_outputs() {
  local outputs_file="$1"
  if command -v python3 >/dev/null 2>&1; then
    python3 - "$outputs_file" <<'PY'
import json
import sys

path = sys.argv[1]
with open(path) as f:
    data = json.load(f)

app = data.get("TamlilApp")
if not app:
    print("no 'TamlilApp' key found in cdk-outputs.json", file=sys.stderr)
    sys.exit(1)

required = [
    "SiteBucketName",
    "DataBucketName",
    "DistributionDomainName",
    "ApiFunctionUrl",
]
missing = [k for k in required if not app.get(k)]
if missing:
    print(f"missing outputs in TamlilApp: {missing}", file=sys.stderr)
    sys.exit(1)

for k in required:
    print(f"{k}={app[k]}")
PY
  elif command -v jq >/dev/null 2>&1; then
    local k v
    for k in SiteBucketName DataBucketName DistributionDomainName ApiFunctionUrl; do
      v="$(jq -r --arg k "$k" '.TamlilApp[$k] // empty' "$outputs_file")"
      [ -n "$v" ] || { echo "missing output $k in TamlilApp" >&2; return 1; }
      echo "$k=$v"
    done
  else
    echo "need python3 or jq to parse cdk-outputs.json (neither found on PATH)" >&2
    return 1
  fi
}

OUTPUTS_RAW="$(parse_outputs "$OUTPUTS_FILE")" || die "failed to parse $OUTPUTS_FILE"

SITE_BUCKET=""
DATA_BUCKET=""
DIST_DOMAIN=""
API_FN_URL=""
while IFS='=' read -r key value; do
  case "$key" in
    SiteBucketName) SITE_BUCKET="$value" ;;
    DataBucketName) DATA_BUCKET="$value" ;;
    DistributionDomainName) DIST_DOMAIN="$value" ;;
    ApiFunctionUrl) API_FN_URL="$value" ;;
  esac
done <<< "$OUTPUTS_RAW"

[ -n "$SITE_BUCKET" ] || die "could not read SiteBucketName from outputs"
[ -n "$DATA_BUCKET" ] || die "could not read DataBucketName from outputs"
[ -n "$DIST_DOMAIN" ] || die "could not read DistributionDomainName from outputs"
[ -n "$API_FN_URL" ] || die "could not read ApiFunctionUrl from outputs"

log "  SiteBucket=$SITE_BUCKET  DataBucket=$DATA_BUCKET  Distribution=$DIST_DOMAIN"

# --- Frontend build + sync ------------------------------------------------------
log "building frontend..."
(
  cd "$FRONTEND_DIR"
  npm ci
  npm run build
)

log "syncing frontend build to s3://$SITE_BUCKET ..."
# --exclude 'audio/*': the bundled frontend/dist may carry sample/fixture
# audio under an audio/ prefix, but the real per-user audio lives (and is
# edited live) in the DATA bucket, not the site bucket. Never push it here.
aws s3 sync "$FRONTEND_DIR/dist" "s3://$SITE_BUCKET" --delete --exclude 'audio/*'

# NOTE: this script intentionally does NOT touch $DATA_BUCKET. Transcript
# and audio data live there and are created/edited live by users — a data
# upload/sync step here would clobber it. Seeding/migrating data is a
# separate one-time script, not part of routine deploys.

# --- CloudFront invalidation -----------------------------------------------------
# cdk-outputs.json has no DistributionId — derive it from the domain name.
log "deriving CloudFront distribution id for $DIST_DOMAIN ..."
DIST_ID="$(aws cloudfront list-distributions \
  --query "DistributionList.Items[?DomainName=='${DIST_DOMAIN}'].Id | [0]" \
  --output text)"
[ -n "$DIST_ID" ] && [ "$DIST_ID" != "None" ] || die "could not resolve a CloudFront distribution id for domain $DIST_DOMAIN"
log "  distribution id: $DIST_ID"

log "invalidating CloudFront cache..."
aws cloudfront create-invalidation --distribution-id "$DIST_ID" --paths '/*' \
  --query 'Invalidation.Status' --output text

echo ""
echo "✓ deployed -> https://$DOMAIN"
echo "  (CloudFront domain: https://$DIST_DOMAIN, API Function URL: $API_FN_URL)"
