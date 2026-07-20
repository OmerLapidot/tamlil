#!/usr/bin/env bash
# ONE-TIME migration: single-tenant data (bucket root) -> per-user layout.
#
#   TAMLIL_MIGRATE_USER=<owner> \
#   TAMLIL_SEED_USER=<new-user> \
#   TAMLIL_MIGRATE_RECS="rec1 rec2 rec3" \
#     bash infra/scripts/migrate-multiuser.sh
#
# Only relevant if you ran the original SINGLE-TENANT version of this app.
# It moves data that lived at the DATA bucket root (`recordings.json`,
# `rec*.json`, `audio/rec*.m4a`) into the per-user layout the multi-user
# backend expects:
#   users/<owner>/recordings.json       (audioUrls rewritten to /audio/<owner>/...)
#   users/<owner>/rec*.json
#   audio/<owner>/rec*.m4a
# and optionally seeds an empty account for a second user
# (users/<new-user>/recordings.json = []).
#
# NON-DESTRUCTIVE: it only COPIES to the new keys and seeds the new account; it
# never deletes the old root keys. After you've verified the live site works
# under the new layout, delete the old keys with the printed cleanup command.
# Safe to re-run: if users/<owner>/recordings.json already exists the script
# assumes migration is done and exits without touching anything (so a re-run
# can't clobber live-edited data).
set -euo pipefail

REGION="${TAMLIL_REGION:-eu-central-1}"
# The existing single-tenant owner these root keys belong to, and (optionally)
# a second account to seed empty. Both must be valid slugs: ^[a-z0-9_-]+$
OWNER="${TAMLIL_MIGRATE_USER:-}"
SEED_USER="${TAMLIL_SEED_USER:-}"
# Space-separated recording ids present at the bucket root.
read -r -a RECS <<< "${TAMLIL_MIGRATE_RECS:-rec1 rec2 rec3}"

[ -n "$OWNER" ] || { echo "error: set TAMLIL_MIGRATE_USER to the existing single-tenant owner's username." >&2; exit 1; }

log() { echo "-> $*"; }
die() { echo "error: $*" >&2; exit 1; }

# --- Resolve the data bucket ---------------------------------------------------
B="${TAMLIL_DATA_BUCKET:-}"
if [ -z "$B" ]; then
  log "resolving data bucket from the TamlilApp stack..."
  B="$(aws cloudformation describe-stacks --stack-name TamlilApp --region "$REGION" \
    --query "Stacks[0].Outputs[?OutputKey=='DataBucketName'].OutputValue" --output text)"
fi
[ -n "$B" ] && [ "$B" != "None" ] || die "could not resolve data bucket (set TAMLIL_DATA_BUCKET)"
log "data bucket: $B"

exists() { aws s3api head-object --bucket "$B" --key "$1" >/dev/null 2>&1; }

# --- Idempotency guard ---------------------------------------------------------
if exists "users/$OWNER/recordings.json"; then
  log "users/$OWNER/recordings.json already exists — migration already done. Nothing to do."
  exit 0
fi

# Everything below runs BEFORE the completion marker
# (users/$OWNER/recordings.json) is written — that write is LAST, so if any step
# throttles/fails and `set -e` aborts, the guard above won't trip and a re-run
# retries from the top rather than declaring a half-done migration "done".

# --- Migrate the owner's transcripts (the per-rid files) ----------------------------
log "copying transcripts -> users/$OWNER/ ..."
for r in "${RECS[@]}"; do
  aws s3 cp "s3://$B/$r.json" "s3://$B/users/$OWNER/$r.json"
done

# --- Migrate the owner's audio ------------------------------------------------------
log "copying audio -> audio/$OWNER/ ..."
for r in "${RECS[@]}"; do
  aws s3 cp "s3://$B/audio/$r.m4a" "s3://$B/audio/$OWNER/$r.m4a"
done

# --- Seed the second account (empty), if requested --------------------------------------------------
if [ -z "$SEED_USER" ]; then
  log "TAMLIL_SEED_USER not set — skipping the empty-account seed."
elif exists "users/$SEED_USER/recordings.json"; then
  log "users/$SEED_USER/recordings.json already exists — leaving it untouched."
else
  log "seeding empty account for $SEED_USER ..."
  printf '[]' | aws s3 cp - "s3://$B/users/$SEED_USER/recordings.json" --content-type application/json
fi

# --- owner recordings.json LAST (completion marker) -----------------------------
# Rewrite audioUrls /audio/<rid>.m4a -> /audio/<owner>/<rid>.m4a. Always sourced
# from the untouched ROOT recordings.json, so re-runs can't double-prefix.
log "writing recordings.json (audioUrls -> /audio/$OWNER/) [completion marker] ..."
tmp="$(mktemp)"; trap 'rm -f "$tmp" "$tmp.out"' EXIT
aws s3 cp "s3://$B/recordings.json" "$tmp"
python3 - "$tmp" "$tmp.out" "$OWNER" <<'PY'
import json, sys
src, out, user = sys.argv[1], sys.argv[2], sys.argv[3]
with open(src, encoding="utf-8") as f:
    recs = json.load(f)
for r in recs:
    if r.get("audioUrl", "").startswith("/audio/"):
        r["audioUrl"] = r["audioUrl"].replace("/audio/", f"/audio/{user}/", 1)
with open(out, "w", encoding="utf-8") as f:
    json.dump(recs, f, ensure_ascii=False)
print(f"rewrote {len(recs)} audioUrls")
PY
aws s3 cp "$tmp.out" "s3://$B/users/$OWNER/recordings.json" --content-type application/json

log "migration complete (non-destructive)."
echo
echo "Verify the live site as $OWNER (all recordings present), then remove the old root keys:"
echo "  aws s3 rm s3://$B/recordings.json"
for r in "${RECS[@]}"; do echo "  aws s3 rm s3://$B/$r.json"; done
for r in "${RECS[@]}"; do echo "  aws s3 rm s3://$B/audio/$r.m4a"; done
