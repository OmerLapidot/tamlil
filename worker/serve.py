"""SageMaker "bring your own container" async-inference HTTP server.

Contract (SageMaker hosting spec): GET /ping -> 200 (health check the
hosting service polls before routing traffic), POST /invocations -> does
the job. For an ASYNC endpoint specifically, SageMaker downloads the S3
object at the request's InputLocation and POSTs its raw bytes as the
/invocations body -- in this app's design that S3 object IS the small job
JSON {user, rid, audioKey, ext, maxHours, dataBucket} the backend writes
at users/<user>/uploads/<rid>.job.json, so the POST body here is just that
JSON.
"""
import json
import logging
import os
import re
import tempfile
from pathlib import Path

import boto3
from botocore.exceptions import ClientError
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from transcribe import DurationExceeded, check_duration_guard, resolve_device, run_pipeline

logger = logging.getLogger("tamlil-worker")
logging.basicConfig(level=logging.INFO)

app = FastAPI()

_RECORDINGS_RMW_RETRIES = 5
_PRECONDITION_FAILED_CODES = {"PreconditionFailed", "412"}
_NOT_FOUND_CODES = {"NoSuchKey", "404"}

# This worker is a separately-invocable SageMaker endpoint: a POST to
# /invocations does NOT necessarily come through server/app.py's own
# validation first (a job could be invoked directly against the endpoint,
# or the "input" is really just whatever S3 object an async-inference
# request points at -- see the module docstring). So the job body's
# user/rid/ext/audioKey -- which get spliced straight into S3 keys and a
# local temp filename -- must be re-validated here, independently, before
# any of that happens. Mirrors server/storage.py's _SLUG_RE/_safe and
# server/app.py's _ALLOWED_UPLOAD_EXTS exactly, so the worker never
# accepts something the backend itself would have rejected.
_SLUG_RE = re.compile(r"[a-z0-9_-]+")
_ALLOWED_EXTS = {"m4a", "mp3", "wav", "ogg", "opus"}


class InvalidJobInput(Exception):
    """Raised by _validate_job_input when the /invocations body fails
    defense-in-depth validation. Deliberately NOT a subclass of anything
    run_job's broad `except Exception` catches for the normal pipeline-
    failure path (see run_job) -- an invalid user/rid can't be trusted
    to safely address a recordings.json entry either, so this must
    short-circuit BEFORE any S3/filesystem/model work, not be turned
    into a 'failed' entry."""


def _safe(seg: str) -> str:
    """Validate a user/rid slug segment, raising InvalidJobInput if
    unsafe. Copied from server/storage.py's `_safe` (see its comment on
    why `fullmatch` is used instead of a `$`-anchored `re.match`: `$`
    also matches just before a trailing newline, which would let
    something like "user\\n" slip through)."""
    if not _SLUG_RE.fullmatch(seg):
        raise InvalidJobInput(f"invalid slug: {seg!r}")
    return seg


def _validate_job_input(user: str, rid: str, ext: str, audio_key: str) -> None:
    """Defense-in-depth guard for the /invocations job body. Validates
    that `user` and `rid` are safe path/key segments, `ext` is one of
    the formats this worker can decode, and -- critically -- that
    `audio_key` is EXACTLY the upload location a legitimate job for this
    user/rid/ext would have (`users/<user>/uploads/<rid>.<ext>`). That
    last check is what stops a crafted job from pointing the S3
    download/CopySource at an arbitrary or another user's object: even a
    job with slug-valid user/rid can't smuggle a different audioKey past
    this.
    """
    _safe(user)
    _safe(rid)
    if ext not in _ALLOWED_EXTS:
        raise InvalidJobInput(f"unsupported extension: {ext!r}")
    expected_key = f"users/{user}/uploads/{rid}.{ext}"
    if audio_key != expected_key:
        raise InvalidJobInput(f"audioKey {audio_key!r} does not match expected {expected_key!r}")


class RecordingsConflict(Exception):
    """recordings.json read-modify-write lost the optimistic-concurrency
    race (IfMatch) against a concurrent writer on every retry."""


def _s3_client():
    # Constructed fresh per call (not cached at module scope) so tests can
    # wrap a call in moto's mock_aws() and have it picked up -- a
    # module-level client built at import time would bind to whatever AWS
    # backend was active before any mock context existed.
    return boto3.client("s3", region_name=os.environ.get("AWS_REGION", "eu-central-1"))


def _error_code(e: ClientError) -> str:
    return e.response.get("Error", {}).get("Code", "")


def _is_not_found(e: ClientError) -> bool:
    return _error_code(e) in _NOT_FOUND_CODES


def _is_precondition_failed(e: ClientError) -> bool:
    return _error_code(e) in _PRECONDITION_FAILED_CODES


def _get_recordings(s3, bucket: str, user: str) -> tuple[list[dict], str | None]:
    key = f"users/{user}/recordings.json"
    try:
        obj = s3.get_object(Bucket=bucket, Key=key)
    except ClientError as e:
        if _is_not_found(e):
            return [], None
        raise
    return json.loads(obj["Body"].read()), obj["ETag"]


def _put_recordings(s3, bucket: str, user: str, entries: list[dict], etag: str | None) -> None:
    key = f"users/{user}/recordings.json"
    payload = json.dumps(entries, ensure_ascii=False).encode("utf-8")
    kwargs = dict(Bucket=bucket, Key=key, Body=payload, ContentType="application/json")
    if etag is not None:
        kwargs["IfMatch"] = etag
    try:
        s3.put_object(**kwargs)
    except ClientError as e:
        if _is_precondition_failed(e):
            raise RecordingsConflict("concurrent modification of recordings.json") from e
        raise


def update_recording(s3, bucket: str, user: str, rid: str, mutate, retries: int = _RECORDINGS_RMW_RETRIES) -> dict:
    """Read-modify-write recordings.json's entry for `rid`, retrying a few
    times on a lost optimistic-concurrency race (mirrors the app's existing
    IfMatch pattern in server/storage_s3.py -- see its `_put_recordings`).
    Safe to retry unconditionally: the worker only ever mutates its OWN
    job's entry (by rid), so re-reading the latest list and re-applying the
    same mutation can never clobber a concurrent user edit to a different
    entry -- it just re-bases on top of it.

    `mutate(entry_or_none) -> entry`: `entry_or_none` is the current entry
    for `rid` (None if somehow missing, e.g. a job invoked without the
    backend's usual `processing` placeholder); returns the entry to upsert.
    """
    last_err: RecordingsConflict | None = None
    for _attempt in range(retries):
        entries, etag = _get_recordings(s3, bucket, user)
        current = next((e for e in entries if e.get("id") == rid), None)
        updated = mutate(current)
        entries = [e for e in entries if e.get("id") != rid]
        entries.append(updated)
        try:
            _put_recordings(s3, bucket, user, entries, etag)
            return updated
        except RecordingsConflict as e:
            last_err = e
            continue
    raise last_err


def _mark_failed(s3, bucket: str, user: str, rid: str, error: str) -> dict:
    def mutate(entry):
        entry = dict(entry) if entry else {"id": rid}
        entry["status"] = "failed"
        entry["error"] = error
        return entry

    update_recording(s3, bucket, user, rid, mutate)
    return {"status": "failed", "error": error}


def _mark_ready(s3, bucket: str, user: str, rid: str, duration_sec: float, audio_url: str) -> dict:
    def mutate(entry):
        entry = dict(entry) if entry else {"id": rid}
        entry["status"] = "ready"
        entry["durationSec"] = round(duration_sec)
        entry["audioUrl"] = audio_url
        entry.pop("error", None)
        return entry

    update_recording(s3, bucket, user, rid, mutate)
    return {"status": "ready"}


def _write_transcript(s3, bucket: str, user: str, rid: str, transcript: dict) -> None:
    key = f"users/{user}/{rid}.json"
    payload = json.dumps(transcript, ensure_ascii=False).encode("utf-8")
    s3.put_object(Bucket=bucket, Key=key, Body=payload, ContentType="application/json")


def _copy_audio(s3, bucket: str, user: str, audio_key: str, rid: str, ext: str) -> None:
    """Server-side copy of the raw upload (users/<user>/uploads/<rid>.<ext>)
    to the playable, CloudFront-served location (audio/<user>/<rid>.<ext>)
    -- no need to re-download/upload the bytes through this container."""
    dst_key = f"audio/{user}/{rid}.{ext}"
    s3.copy_object(Bucket=bucket, CopySource={"Bucket": bucket, "Key": audio_key}, Key=dst_key)


def run_job(user: str, rid: str, audio_key: str, ext: str, max_hours: float, data_bucket: str) -> dict:
    """The full /invocations handler logic, factored out from the FastAPI
    route so tests can call it directly with plain args (no HTTP/pydantic
    round-trip needed).

    Any HANDLED failure (duration guard, decode error, model error, ...) is
    caught and turned into a `status:"failed"` recordings.json entry -- per
    the design doc's documented contract. A true hard crash (OOM-killed
    process, segfault) never reaches the `except` below at all -- there's
    no live Python frame to catch it in -- so it correctly leaves the entry
    `processing`; that's the documented v1 limitation, not a bug here.

    `_validate_job_input` runs FIRST, before `_s3_client()` or any other
    S3/filesystem/model work, and its InvalidJobInput is deliberately let
    through uncaught here (not folded into the `except Exception` below):
    an invalid user/rid can't be safely used to write a 'failed' entry
    either, so an invalid job must be rejected outright rather than
    produce any write. The /invocations route below turns that into a
    400 response.
    """
    _validate_job_input(user, rid, ext, audio_key)
    s3 = _s3_client()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            local_audio = Path(tmp) / f"source.{ext}"
            s3.download_file(data_bucket, audio_key, str(local_audio))

            duration = check_duration_guard(local_audio, max_hours)

            transcript = run_pipeline(local_audio)

            _write_transcript(s3, data_bucket, user, rid, transcript)
            _copy_audio(s3, data_bucket, user, audio_key, rid, ext)
            audio_url = f"/audio/{user}/{rid}.{ext}"
            return _mark_ready(s3, data_bucket, user, rid, duration, audio_url)
    except DurationExceeded as e:
        logger.warning("duration guard failed for %s/%s: %s", user, rid, e)
        return _mark_failed(s3, data_bucket, user, rid, str(e))
    except Exception as e:  # noqa: BLE001 -- deliberately broad, see docstring
        logger.exception("transcription failed for %s/%s", user, rid)
        return _mark_failed(s3, data_bucket, user, rid, str(e) or "transcription failed")


class InvocationBody(BaseModel):
    user: str
    rid: str
    audioKey: str
    ext: str
    maxHours: float
    dataBucket: str


@app.get("/ping")
def ping():
    return {"status": "ok"}


@app.post("/invocations")
def invocations(body: InvocationBody):
    try:
        return run_job(body.user, body.rid, body.audioKey, body.ext, body.maxHours, body.dataBucket)
    except InvalidJobInput as e:
        logger.warning("rejected /invocations job with invalid input: %s", e)
        return JSONResponse(status_code=400, content={"error": "invalid input"})


if __name__ == "__main__":
    import uvicorn

    logger.info("starting tamlil-worker, device=%s", resolve_device())
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
