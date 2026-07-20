import os
import uuid
from pathlib import PurePosixPath
from typing import Literal

import boto3
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import quotas
import storage
from export.docx_export import build_docx
from export.pdf_export import build_pdf

app = FastAPI()

# Upload extension allowlist (sub-project 2 / Phase A): the only formats the
# GPU worker (Phase B) is set up to decode. Enforced both at presign (so we
# never hand out an uploadUrl for a rejected format) and at transcribe.
_ALLOWED_UPLOAD_EXTS = {"m4a", "mp3", "wav", "ogg", "opus"}


def _ext_from_filename(filename: str) -> str:
    """Extract and validate the extension from a user-supplied filename.
    Raises ValueError (-> 400) for a missing or disallowed extension."""
    ext = PurePosixPath(filename).suffix.lstrip(".").lower()
    if not ext or ext not in _ALLOWED_UPLOAD_EXTS:
        raise ValueError(f"unsupported extension: {ext!r}")
    return ext


def _is_over_quota(user: str, exclude_rid: str | None = None) -> bool:
    """Whether `user` is at/over their recording-count cap. Counts existing
    `ready|processing` entries (a `failed` entry is a free slot). Optionally
    excludes one rid so re-transcribing an entry that already exists (e.g. a
    retry) never trips the cap on itself. `None` limit => unlimited."""
    limit = quotas.max_recordings(user)
    if limit is None:
        return False
    active = sum(
        1 for r in storage.list_recordings(user)
        if r.get("status", "ready") != "failed" and r.get("id") != exclude_rid
    )
    return active >= limit


def _quota_403() -> JSONResponse:
    # Raw {"error":"quota"} body (not FastAPI's {"detail":...}) -- the
    # frontend's QuotaError branch keys off the 403 status.
    return JSONResponse(status_code=403, content={"error": "quota"})


# When deployed, the Lambda Function URL has AuthType NONE (publicly reachable),
# so CloudFront is the only intended caller. CloudFront injects a secret
# `x-origin-verify` header on every origin request; requests without the correct
# value are rejected here, so the Function URL cannot be used directly (bypassing
# the edge Basic Auth gate). `/api/health` is exempt so the Lambda Web Adapter's
# local readiness probe (which has no header) succeeds. No-op when the secret is
# unset — local dev and the test suite run without it.
_ORIGIN_SECRET = os.environ.get("TAMLIL_ORIGIN_SECRET")


@app.middleware("http")
async def _verify_cloudfront_origin(request, call_next):
    if _ORIGIN_SECRET and request.url.path != "/api/health":
        if request.headers.get("x-origin-verify") != _ORIGIN_SECRET:
            return Response("forbidden", status_code=403)
    return await call_next(request)


def current_user(request: Request) -> str:
    """Derive the identity for this request from the x-tamlil-user header.

    Trusted only because the origin-secret middleware above already
    guarantees every request reaching this point came through CloudFront,
    which (per the edge function) unconditionally overwrites this header on
    the success path -- a client cannot smuggle an arbitrary user id past
    the edge. No header (local dev) -> user 'local'. The value is
    slug-validated so it can never be used to escape the per-user storage
    prefix (path traversal / cross-user access).
    """
    user = request.headers.get("x-tamlil-user") or "local"
    try:
        storage._safe(user)
    except ValueError:
        raise HTTPException(400, "invalid user")
    return user


class ExportOptions(BaseModel):
    format: Literal["docx", "pdf"]
    includeTimestamps: bool = True
    includeSpeakers: bool = True


MEDIA = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    return {"user": current_user(request)}


@app.get("/api/recordings")
def recordings(request: Request):
    user = current_user(request)
    return storage.list_recordings(user)


class PresignRequest(BaseModel):
    filename: str
    contentType: str | None = None


@app.post("/api/recordings")
def presign_recording(body: PresignRequest, request: Request):
    """Step 1 of the upload flow: validate the extension, enforce the
    per-user recording-count quota, then hand back a presigned S3 PUT URL
    the browser uploads straight to (bytes never transit our Lambda). Local
    dev has no S3 to presign against, so it returns `local: true` with no
    uploadUrl -- there's no local-upload fallback in Phase A."""
    user = current_user(request)
    try:
        ext = _ext_from_filename(body.filename)
    except ValueError:
        raise HTTPException(400, "invalid filename/extension")

    if _is_over_quota(user):
        return _quota_403()

    rid = uuid.uuid4().hex[:8]
    key = f"users/{user}/uploads/{rid}.{ext}"
    upload_url = storage.presign_upload(user, rid, ext)
    if upload_url is None:
        return {"rid": rid, "uploadUrl": None, "local": True, "key": key}
    return {"rid": rid, "uploadUrl": upload_url, "key": key}


class TranscribeRequest(BaseModel):
    filename: str


@app.post("/api/recordings/{rid}/transcribe")
def transcribe(rid: str, body: TranscribeRequest, request: Request):
    """Step 3 of the upload flow: write the `processing` placeholder entry
    the frontend polls on, then (Phase B only) kick off the actual GPU
    transcription. TAMLIL_TRANSCRIBE_ENABLED defaults off, so Phase A never
    touches SageMaker -- this just creates the entry.

    This is the AUTHORITATIVE quota gate: transcribe (not presign) creates
    the counting `processing` entry and accepts a client-chosen rid, so a
    client could otherwise bypass the presign-time cap by calling it with a
    made-up id. So we (a) require a real prior upload object for this rid and
    (b) re-check the count here. Together: no counted entry exists without a
    genuine upload behind it, and the cap holds at the entry-creating step.
    """
    user = current_user(request)
    try:
        storage._safe(rid)
    except ValueError:
        raise HTTPException(400, "invalid recording id")

    # (b) Bind to a real upload: derive the audio extension from the object
    # that was actually PUT to S3, NOT from the client-supplied filename
    # (which a caller could lie about). No upload => nothing to transcribe.
    ext = storage.find_upload(user, rid)
    if ext is None:
        return JSONResponse(status_code=400, content={"error": "no upload"})

    # (a) Authoritative count cap. Exclude this rid so a legitimate re-call
    # (retry of an existing entry) is never blocked by its own count.
    if _is_over_quota(user, exclude_rid=rid):
        return _quota_403()

    title = PurePosixPath(body.filename).stem
    entry = {
        "id": rid,
        "title": title,
        "status": "processing",
        "durationSec": 0,
        "audioUrl": f"/audio/{user}/{rid}.{ext}",
    }
    try:
        storage.add_or_update_recording(user, entry)
    except storage.VersionConflict as e:
        raise HTTPException(409, str(e))

    if os.environ.get("TAMLIL_TRANSCRIBE_ENABLED", "").lower() in ("1", "true", "yes"):
        # ---- Phase B: kick off the real GPU transcription -----------------
        # Write the small job-input JSON the worker (server/../worker/serve.py)
        # expects as its /invocations body, then point the SageMaker async
        # endpoint at it. SageMaker downloads InputLocation itself and POSTs
        # its bytes to the container -- this call just registers the job and
        # returns immediately (the worker updates recordings.json when done).
        #
        # maxHours: unlimited users get float('inf') from quotas.max_hours,
        # but json.dumps(inf) emits the non-standard `Infinity` token (the
        # worker parses this JSON, and strict parsers reject it). Substitute
        # a large finite sentinel instead -- the worker's guard
        # (duration > maxHours*3600) never trips at 1e9 hours, so an
        # unlimited user is still effectively unbounded.
        mh = quotas.max_hours(user)
        job = {
            "user": user,
            "rid": rid,
            "audioKey": f"users/{user}/uploads/{rid}.{ext}",
            "ext": ext,
            "maxHours": 1e9 if mh == float("inf") else mh,
            "dataBucket": os.environ["TAMLIL_DATA_BUCKET"],
        }
        # Enqueue is best-effort but must not orphan the `processing` entry:
        # if put_job_input or invoke_endpoint_async raises (throttle, endpoint
        # updating, transient AWS error), flip the just-written entry to
        # `failed` so it stops counting against the quota and the user can
        # delete/retry -- otherwise it hangs `processing` forever, burning a
        # quota slot. Then surface a 502 so the frontend shows the failure.
        try:
            input_uri = storage.put_job_input(user, rid, job)
            sagemaker_runtime = boto3.client(
                "sagemaker-runtime", region_name=os.environ.get("AWS_REGION", "eu-central-1"))
            sagemaker_runtime.invoke_endpoint_async(
                EndpointName=os.environ["TAMLIL_SM_ENDPOINT"],
                InputLocation=input_uri,
                ContentType="application/json",
            )
        except Exception:
            failed_entry = {**entry, "status": "failed", "error": "השירות לא זמין כרגע"}
            try:
                storage.add_or_update_recording(user, failed_entry)
            except storage.VersionConflict:
                # A concurrent writer (e.g. the worker, or a racing retry)
                # already moved this entry on. Don't mask the enqueue failure
                # with a 409 -- still report the 502 below.
                pass
            raise HTTPException(502, "transcription enqueue failed")

    return entry


@app.delete("/api/recordings/{rid}", status_code=204)
def delete_recording(rid: str, request: Request):
    user = current_user(request)
    try:
        storage.delete_recording(user, rid)
    except ValueError:
        raise HTTPException(400, "invalid recording id")
    except storage.VersionConflict as e:
        # recordings.json read-modify-write lost the IfMatch race with a
        # concurrent writer -- surface as 409, not an unhandled 500.
        raise HTTPException(409, str(e))
    return Response(status_code=204)


@app.get("/api/recordings/{rid}/transcript")
def get_transcript(rid: str, request: Request):
    user = current_user(request)
    try:
        return storage.load_transcript(user, rid)
    except ValueError:
        raise HTTPException(400, "invalid recording id")
    except FileNotFoundError:
        raise HTTPException(404, "recording not found")


@app.put("/api/recordings/{rid}/transcript")
def put_transcript(rid: str, body: dict, request: Request):
    user = current_user(request)
    try:
        return {"version": storage.save_transcript(user, rid, body)}
    except ValueError:
        raise HTTPException(400, "invalid recording id")
    except FileNotFoundError:
        raise HTTPException(404, "recording not found")
    except storage.VersionConflict as e:
        raise HTTPException(409, str(e))


@app.post("/api/recordings/{rid}/export")
def export(rid: str, opts: ExportOptions, request: Request):
    user = current_user(request)
    try:
        tr = storage.load_transcript(user, rid)
        title = next(r["title"] for r in storage.list_recordings(user) if r["id"] == rid)
    except ValueError:
        raise HTTPException(400, "invalid recording id")
    except (FileNotFoundError, StopIteration):
        raise HTTPException(404, "recording not found")
    build = build_docx if opts.format == "docx" else build_pdf
    data = build(tr, title, opts.includeTimestamps, opts.includeSpeakers)
    return Response(data, media_type=MEDIA[opts.format], headers={
        "Content-Disposition": f'attachment; filename="{rid}.{opts.format}"'})
