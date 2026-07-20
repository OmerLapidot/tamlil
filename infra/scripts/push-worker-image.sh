#!/usr/bin/env bash
# Build the SageMaker GPU worker image, push it to a dedicated ECR repo, and
# register a Docker v2-schema-2 manifest for it -- then print the image tag.
#
#   TAG="$(bash infra/scripts/push-worker-image.sh)"
#   npx cdk deploy ... --context workerImageTag="$TAG"
#
# Why this exists (not a CDK DockerImageAsset): SageMaker only accepts a
# Docker v2-schema-2 image manifest and rejects the OCI manifest
# ("Unsupported manifest media type application/vnd.oci.image.manifest.v1+json")
# that the local Docker (BuildKit + containerd image store, no buildx plugin)
# produces. Lambda accepts OCI so its image can stay a DockerImageAsset; the
# worker cannot. So we build + push here, then rewrite the pushed OCI manifest
# to v2-schema-2 in-registry (no blob re-upload) via oci-to-v2s2.py + ECR
# put-image, and hand the resulting tag to CDK.
#
# Idempotent: the tag is a content hash of worker/, so re-running with an
# unchanged worker/ finds the v2s2 image already present and skips the ~9GB
# build/push entirely.
#
# All human-readable progress goes to stderr; the ONLY thing on stdout is the
# final image tag, so `TAG="$(...)"` captures exactly that.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
WORKER_DIR="$REPO_ROOT/worker"
REGION="${AWS_REGION:-${CDK_DEFAULT_REGION:-eu-central-1}}"
REPO="tamlil-worker"

DOCKER_MANIFEST_TYPE="application/vnd.docker.distribution.manifest.v2+json"
OCI_MANIFEST_TYPE="application/vnd.oci.image.manifest.v1+json"

log() { echo "-> [worker-image] $*" >&2; }
die() { echo "error: [worker-image] $*" >&2; exit 1; }

command -v aws >/dev/null 2>&1 || die "aws CLI not found"
command -v docker >/dev/null 2>&1 || die "docker not found"
[ -f "$WORKER_DIR/Dockerfile" ] || die "worker Dockerfile not found at $WORKER_DIR"

ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
REGISTRY="${ACCOUNT_ID}.dkr.ecr.${REGION}.amazonaws.com"

# Content-addressed tag: hash (path + bytes) of the files that actually make up
# the Docker build context. The prune list MIRRORS worker/.dockerignore
# (.venv/, tests/, __pycache__/, *.pyc, .pytest_cache/, uv.lock, .env*) plus
# .git -- those are NOT sent to the daemon and are volatile/machine-local
# (worker/.venv alone is ~30k files), so hashing them would make the tag depend
# on state that never reaches the image, spuriously busting the fast-path skip
# below and forcing needless ~9GB rebuilds. Changes iff the real image inputs
# change, so an unchanged worker/ reuses the already-pushed image.
CONTENT_HASH="$(
  find "$WORKER_DIR" -type f \
    -not -path '*/.venv/*' \
    -not -path '*/tests/*' \
    -not -path '*/__pycache__/*' \
    -not -path '*/.pytest_cache/*' \
    -not -path '*/.git/*' \
    -not -name '*.pyc' \
    -not -name 'uv.lock' \
    -not -name '.env' -not -name '.env.*' \
    | LC_ALL=C sort \
    | while IFS= read -r f; do
        printf '%s\0' "${f#"$WORKER_DIR"/}"
        cat "$f"
      done \
    | shasum -a 256 | cut -c1-16
)"
[ -n "$CONTENT_HASH" ] || die "failed to compute worker content hash"
FINAL_TAG="v2s2-${CONTENT_HASH}"

# Ensure the dedicated repo exists (idempotent).
if ! aws ecr describe-repositories --region "$REGION" --repository-names "$REPO" >/dev/null 2>&1; then
  log "creating ECR repo $REPO"
  aws ecr create-repository --region "$REGION" --repository-name "$REPO" \
    --image-scanning-configuration scanOnPush=false >/dev/null
fi

# Fast path: the v2s2 image for this exact worker/ content already exists.
if aws ecr describe-images --region "$REGION" --repository-name "$REPO" \
     --image-ids imageTag="$FINAL_TAG" >/dev/null 2>&1; then
  log "image $REPO:$FINAL_TAG already present -- skipping build/push"
  echo "$FINAL_TAG"
  exit 0
fi

log "logging in to $REGISTRY"
aws ecr get-login-password --region "$REGION" \
  | docker login --username AWS --password-stdin "$REGISTRY" >/dev/null

OCI_TAG="${FINAL_TAG}-oci"
log "building worker image (linux/amd64) -- this is slow the first time (CUDA + bundled models, ~9GB)"
docker build --platform linux/amd64 -t "${REGISTRY}/${REPO}:${OCI_TAG}" "$WORKER_DIR" >&2

log "pushing OCI image to $REPO:$OCI_TAG"
docker push "${REGISTRY}/${REPO}:${OCI_TAG}" >&2

log "converting manifest OCI -> Docker v2-schema-2 (in-registry, no re-upload)"
OCI_MANIFEST="$(aws ecr batch-get-image --region "$REGION" --repository-name "$REPO" \
  --image-ids imageTag="$OCI_TAG" \
  --accepted-media-types "$OCI_MANIFEST_TYPE" "$DOCKER_MANIFEST_TYPE" \
  --query 'images[0].imageManifest' --output text)"
[ -n "$OCI_MANIFEST" ] || die "could not fetch pushed manifest for $REPO:$OCI_TAG"

V2S2_MANIFEST="$(printf '%s' "$OCI_MANIFEST" | python3 "$SCRIPT_DIR/oci-to-v2s2.py")" \
  || die "manifest conversion failed"

log "registering v2s2 manifest as $REPO:$FINAL_TAG"
aws ecr put-image --region "$REGION" --repository-name "$REPO" \
  --image-manifest "$V2S2_MANIFEST" \
  --image-manifest-media-type "$DOCKER_MANIFEST_TYPE" \
  --image-tag "$FINAL_TAG" >/dev/null

# Drop the staging OCI tag -- its blobs are shared (same digests) with the
# v2s2 image, so removing the tag frees no blobs and keeps the repo tidy.
aws ecr batch-delete-image --region "$REGION" --repository-name "$REPO" \
  --image-ids imageTag="$OCI_TAG" >/dev/null 2>&1 || true

log "done: $REPO:$FINAL_TAG"
echo "$FINAL_TAG"
