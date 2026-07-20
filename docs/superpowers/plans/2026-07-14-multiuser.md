# Multi-user accounts + per-user isolation — Plan (sub-project 1)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development. Steps use checkbox syntax.

**Goal:** Turn the single-shared-password app into real per-user accounts where each user's recordings (transcripts + audio) are private and backend/edge-enforced. owner keeps their existing 3 recordings; the second user starts empty. Foundation for sub-project 2 (upload + quotas).

**Approved design:** multi-credential HTTP Basic Auth at the CloudFront edge; the edge function validates the credential, strips `Authorization`, and stamps a trusted `x-tamlil-user` header; the backend scopes all S3 data by that user; audio (served direct from S3) is isolated by an edge path-check. See the design in the conversation of 2026-07-14.

**Live app** at transcription.example.com (AWS <AWS_ACCOUNT_ID>, dist <CLOUDFRONT_DISTRIBUTION_ID>). Data already in S3 (data bucket `<DATA_BUCKET_NAME>`) at root: `recordings.json`, `rec{1,2,3}.json`, `audio/rec{1,2,3}.m4a`.

## Global Constraints

- **Identity header trust:** the backend trusts `x-tamlil-user` ONLY because every request also carries the `x-origin-verify` origin secret (only CloudFront reaches the Lambda). The edge function MUST unconditionally SET (overwrite) `x-tamlil-user` on the success path so a client can't smuggle it. Unknown/absent credential → 401 (unchanged).
- **Storage layout (data bucket):** transcripts at `users/<user>/recordings.json` and `users/<user>/<rid>.json`; audio at `audio/<user>/<rid>.m4a`. `<user>` and `<rid>` are validated as safe slugs (`^[a-z0-9_-]+$`) everywhere to prevent path traversal / cross-user access.
- **Audio isolation:** CloudFront `/audio/*` serves the data bucket directly. The edge function, on `request.uri` starting `/audio/`, must extract the first path segment after `/audio/` and return 403 unless it equals the authenticated `x-tamlil-user`. So `/audio/owner/rec1.m4a` is only fetchable by owner.
- **Local dev unchanged:** with no `x-tamlil-user` header (local), the backend uses user `local`; existing local file mode + tests keep working. `TAMLIL_STORAGE=s3` still gates S3.
- **No secrets in git:** per-user credentials come from a gitignored users file at deploy; passwords never committed/printed. Reuse the `.env.deploy` convention.
- **Deploy must NOT clobber live data:** routine deploy uploads code (frontend/infra/Lambda) only. Transcript/audio data lives in S3 and is edited live — remove the data-upload step from `deploy.sh`. Seeding/migration is a separate one-time script.
- All existing suites stay green: `cd server && DYLD_LIBRARY_PATH=/opt/homebrew/lib uv run pytest`; `cd frontend && npx vitest run` + `npm run build`; `cd infra && npm test` + offline `cdk synth`.
- RTL Hebrew UI, class names, existing behaviors preserved. Commit per task.

## File Structure

```
server/storage.py, storage_s3.py     # + user param, users/<user>/ keys
server/app.py                         # extract x-tamlil-user -> user; /api/me; pass user to storage
server/tests/*                        # user-scoped tests
infra/functions/basic-auth.js         # multi-cred map + x-tamlil-user stamp + /audio path check
infra/lib/app-stack.ts                # build cred map from users file/env; forward x-tamlil-user
infra/test/basic-auth.test.ts         # multi-user + audio-path tests
infra/scripts/deploy.sh               # drop data-upload; read users file for auth map
infra/scripts/migrate-multiuser.sh    # NEW one-time: root data -> users/owner/, audio/owner/, seed guest, delete old keys
frontend/src/api/client.ts            # + getMe()
frontend/src/App.tsx or a header      # "מחובר: <user>" indicator
DEPLOY.md                             # users-file + migration docs
```

---

### Task 1: Backend user-scoping

**Files:** Modify `server/storage.py`, `server/storage_s3.py`, `server/app.py`; update/add tests in `server/tests/`.

- [ ] **Step 1 (TDD):** Extend tests. storage_s3 tests: seed `users/owner/recordings.json` + `users/owner/r1.json`; `list_recordings('owner')`, `load_transcript('owner','r1')`, `save_transcript('owner','r1',body)` operate under `users/owner/`; a different user `guest` with no data → `list_recordings('guest')` raises FileNotFoundError (or returns [] — pick: return [] for a missing user list so a new user sees an empty list cleanly; keep load/save FileNotFoundError for a missing rid). Cross-user: `load_transcript('guest','r1')` (owner's rid) → FileNotFoundError. app tests (TestClient): requests with header `x-tamlil-user: owner` scope to owner; missing header → user `local`; `GET /api/me` returns `{"user": "owner"}`; a bad user/rid slug (e.g. `../`) → 400/404, never escapes the prefix.
- [ ] **Step 2:** Implement. storage functions gain a leading `user: str` param. Local mode: `DATA_DIR/users/<user>/...` (so local dev can also exercise it; keep back-compat default user `local`). S3 mode: keys `users/<user>/recordings.json`, `users/<user>/<rid>.json`. Add a slug guard `_safe(seg)` raising ValueError on anything not `^[a-z0-9_-]+$`. `list_recordings(user)` returns `[]` if the user's `recordings.json` is missing (new user). app.py: a helper `current_user(request)` = `request.headers.get('x-tamlil-user') or 'local'`, slug-validated (invalid → 400). Every route takes the Request, derives the user, passes to storage; map ValueError→400, FileNotFoundError→404. Add `GET /api/me -> {"user": user}`.
- [ ] **Step 3:** `DYLD_LIBRARY_PATH=/opt/homebrew/lib uv run pytest -q` green. Commit `feat: user-scoped storage + identity from x-tamlil-user`.

### Task 2: Edge multi-user auth + audio isolation + infra wiring

**Files:** Modify `infra/functions/basic-auth.js`, `infra/lib/app-stack.ts`, `infra/test/basic-auth.test.ts`, `infra/scripts/deploy.sh`.

- [ ] **Step 1 (TDD):** basic-auth.test.ts — the function is built by substituting a users map placeholder `__USERS_JSON__` with `{"Basic <b64owner>":"owner","Basic <b64guest>":"guest"}`. Cases: valid owner cred on `/` → returns request, `x-tamlil-user`=owner, no `authorization`; valid guest cred → guest; unknown cred → 401; a client-supplied `x-tamlil-user: owner` while authenticating as guest → header is overwritten to guest (anti-spoof); on `/audio/owner/rec1.m4a` authenticated as owner → passes; on `/audio/owner/rec1.m4a` authenticated as guest → 403; on `/audio/guest/x.m4a` as guest → passes.
- [ ] **Step 2:** Rewrite `basic-auth.js`: `var USERS = __USERS_JSON__;` map keyed by full `"Basic <b64>"` → username. handler: read `authorization`; `user = USERS[auth]`; if none → 401 (+ www-authenticate). Else `delete request.headers.authorization; request.headers['x-tamlil-user'] = {value:user};`. Then if `request.uri.indexOf('/audio/') === 0`: parse the segment after `/audio/` (`request.uri.split('/')[2]`); if it !== user → return `{statusCode:403, statusDescription:'Forbidden'}`. Return request.
- [ ] **Step 3:** app-stack.ts: build the users map from env. Convention: read a users file whose path is `TAMLIL_USERS_FILE` (default `../.users.deploy` relative to infra, i.e. repo-root `.users.deploy`), each line `username:password` (skip blank/`#`). Build `{ "Basic "+base64(u:p): u }`. Throw if empty and not preview (preview → a single `{"Basic <preview>":"preview"}`). Substitute `__USERS_JSON__` (JSON.stringify) into the function source. Keep the `x-tamlil-user` stripping/stamping compatible with the existing Authorization strip. Ensure `/api/*` and `/audio/*` behaviors keep the function; `/api` origin request policy already forwards the function-set `x-tamlil-user`.
- [ ] **Step 4:** deploy.sh: REMOVE the transcript/audio data-upload block entirely (data lives in S3, edited live; re-upload would clobber). Keep frontend build+sync (add `--exclude 'audio/*'` to the site sync so the redundant bundled audio isn't pushed) + cdk deploy + invalidation. Preflight: replace the single BASIC_AUTH check with "users file exists and non-empty" (path from `TAMLIL_USERS_FILE` or default). Update the ok-log.
- [ ] **Step 5:** `cd infra && npm test` green; `TAMLIL_USERS_FILE=/dev/null`… (use preview) `TAMLIL_PREVIEW=1 npx cdk synth` and a real synth with a temp users file both succeed offline; `bash -n infra/scripts/deploy.sh`. Commit `feat: multi-user edge auth + audio isolation; deploy no longer uploads data`.

### Task 3: Frontend "logged in as" indicator

**Files:** Modify `frontend/src/api/client.ts`, and the header area (e.g. `frontend/src/components/RecordingList.tsx` and/or `EditorScreen.tsx`, or a tiny shared header in `App.tsx`).

- [ ] **Step 1:** client.ts: add `getMe(): Promise<{user:string}>`.
- [ ] **Step 2:** Show "מחובר: <user>" subtly in the app header (on the list screen at least). Fetch once on load; ignore errors (show nothing on failure). Keep it minimal and on-brand (muted text). No test required beyond `npm run build` clean + existing vitest green; if trivial, add a tiny render test.
- [ ] **Step 3:** `npx vitest run` + `npm run build` green. Commit `feat: show logged-in user in header`.

### Task 4: Migration script + deploy + live verify + merge

**Files:** Create `infra/scripts/migrate-multiuser.sh`; Modify `DEPLOY.md`.

- [ ] **Step 1:** `migrate-multiuser.sh` (idempotent, one-time): args/env for the data bucket (resolve from stack output). For owner: for each of recordings.json + rec1/2/3.json, `aws s3 cp s3://$B/<f> s3://$B/users/owner/<f>` (copy). Download recordings.json, rewrite each `audioUrl` from `/audio/<rid>.m4a` to `/audio/owner/<rid>.m4a`, upload to `users/owner/recordings.json`. Copy `audio/rec{1,2,3}.m4a` → `audio/owner/rec{1,2,3}.m4a`. Seed guest: put `[]` to `users/guest/recordings.json`. Delete the OLD root keys (`recordings.json`, `rec*.json`, `audio/rec*.m4a`) so they're not orphaned/reachable. Print a summary. Guard: refuse to re-run destructively if `users/owner/recordings.json` already exists (idempotent skip of the copy, but safe).
- [ ] **Step 2:** DEPLOY.md: document the users file (`.users.deploy`, `username:password` lines, gitignored, mode 600), that deploy.sh no longer uploads data, and the one-time `migrate-multiuser.sh`. Update the security caveat (now per-user isolation, still Basic Auth passwords you manage).
- [ ] **Step 3 (controller does the deploy):** the controller: creates `.users.deploy` with owner's existing password + a generated guest password; runs deploy.sh; runs migrate-multiuser.sh; then live-verifies: as owner → 3 recordings, `/api/me`=owner, can load rec1 + fetch `/audio/owner/rec1.m4a`; as guest → 0 recordings, `/api/me`=guest, `GET /api/recordings/rec1/transcript` → 404, `GET /audio/owner/rec1.m4a` → 403; unauth → 401. Then merge to main.
