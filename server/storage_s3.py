import json

import boto3
from botocore.exceptions import ClientError

from storage import VersionConflict, _safe, _with_default_status

_NOT_FOUND_CODES = {"NoSuchKey", "404"}
_PRECONDITION_FAILED_CODES = {"PreconditionFailed", "412"}
_PRESIGN_EXPIRES_SECONDS = 900


class S3StorageBackend:
    """Storage backend for recordings/transcripts held in an S3 bucket.

    Exposes the same operations as storage.py's module-level API
    (list_recordings, load_transcript, save_transcript, add_or_update_recording,
    delete_recording, presign_upload) so storage.py can delegate to an
    instance of this class transparently. All keys live under a per-user
    prefix: users/<user>/recordings.json, users/<user>/<rid>.json,
    users/<user>/uploads/<rid>.<ext> (raw upload, private), and
    audio/<user>/<rid>.<ext> (playable copy, served by CloudFront).
    """

    def __init__(self, bucket: str, region: str):
        self.bucket = bucket
        self.client = boto3.client("s3", region_name=region)

    def list_recordings(self, user: str) -> list[dict]:
        entries, _etag = self._get_recordings(user)
        return _with_default_status(entries)

    def _get_recordings(self, user: str) -> tuple[list[dict], str | None]:
        """Read recordings.json plus its ETag (None if the object doesn't
        exist yet, e.g. a brand-new user's first recording)."""
        key = f"users/{_safe(user)}/recordings.json"
        try:
            obj = self.client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as e:
            if _is_not_found(e):
                return [], None
            raise
        return json.loads(obj["Body"].read()), obj["ETag"]

    def _put_recordings(self, user: str, entries: list[dict], etag: str | None) -> None:
        """Write recordings.json back. Mirrors save_transcript's IfMatch
        pattern: when overwriting an existing object we pin the write to the
        ETag we just read, so a concurrent read-modify-write loses the race
        loudly (VersionConflict) instead of silently clobbering the other
        writer's change."""
        key = f"users/{_safe(user)}/recordings.json"
        payload = json.dumps(entries, ensure_ascii=False).encode("utf-8")
        kwargs = dict(Bucket=self.bucket, Key=key, Body=payload, ContentType="application/json")
        if etag is not None:
            kwargs["IfMatch"] = etag
        try:
            self.client.put_object(**kwargs)
        except ClientError as e:
            if _is_precondition_failed(e):
                raise VersionConflict("concurrent modification of recordings.json") from e
            raise

    def add_or_update_recording(self, user: str, entry: dict) -> None:
        rid = _safe(entry["id"])
        entries, etag = self._get_recordings(user)
        entries = [e for e in entries if e.get("id") != rid]
        entries.append(entry)
        self._put_recordings(user, entries, etag)

    def delete_recording(self, user: str, rid: str) -> None:
        _safe(user)
        _safe(rid)
        entries, etag = self._get_recordings(user)
        entries = [e for e in entries if e.get("id") != rid]
        self._put_recordings(user, entries, etag)

        # Best-effort cleanup below: S3 DeleteObject is already idempotent
        # (no error on a missing key), so nothing here needs a try/except.
        self.client.delete_object(Bucket=self.bucket, Key=f"users/{user}/{rid}.json")
        # Audio/uploads extensions vary (m4a/mp3/wav/...), so the exact key
        # is unknown -- list by prefix (rid + trailing '.' so "r1" can't
        # match a sibling "r10.m4a") and delete whatever's found.
        self._delete_by_prefix(f"audio/{user}/{rid}.")
        self._delete_by_prefix(f"users/{user}/uploads/{rid}.")

    def _delete_by_prefix(self, prefix: str) -> None:
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                self.client.delete_object(Bucket=self.bucket, Key=obj["Key"])

    def presign_upload(self, user: str, rid: str, ext: str) -> str:
        """A presigned PUT URL the browser can upload straight to, scoped to
        this user's own uploads prefix. `ext` is expected to already be
        allowlist-validated by the caller (app.py); `_safe` here is just
        defense in depth against a stray '/' or '..' reaching the S3 key."""
        key = f"users/{_safe(user)}/uploads/{_safe(rid)}.{_safe(ext)}"
        return self.client.generate_presigned_url(
            "put_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=_PRESIGN_EXPIRES_SECONDS,
        )

    def put_job_input(self, user: str, rid: str, job: dict) -> str:
        """Write the small job-input JSON a SageMaker async invocation reads
        from (InputLocation) to users/<user>/uploads/<rid>.job.json, and
        return its s3:// URI. Lives alongside the raw upload (not under a
        separate top-level prefix) so it's covered by the same per-user
        deletion cleanup (delete_recording's `_delete_by_prefix` for
        users/<user>/uploads/<rid>.)."""
        key = f"users/{_safe(user)}/uploads/{_safe(rid)}.job.json"
        payload = json.dumps(job, ensure_ascii=False).encode("utf-8")
        self.client.put_object(Bucket=self.bucket, Key=key, Body=payload, ContentType="application/json")
        return f"s3://{self.bucket}/{key}"

    def find_upload(self, user: str, rid: str) -> str | None:
        """Return the extension of the raw upload object for `rid` if one
        exists under users/<user>/uploads/, else None. Used by transcribe to
        confirm a real prior upload and to derive the true audio extension.
        The trailing '.' in the prefix keeps rid="r1" from matching a
        sibling "r10.m4a". Skips the `<rid>.job.json` sidecar written by
        put_job_input -- it lives at the same prefix, and "job.json" would
        otherwise sort ahead of every real audio extension (m4a/mp3/ogg/
        opus/wav all follow 'j' alphabetically), so a retry of an already-
        invoked job would wrongly report ext="json" instead of the real
        upload's extension."""
        prefix = f"users/{_safe(user)}/uploads/{_safe(rid)}."
        resp = self.client.list_objects_v2(Bucket=self.bucket, Prefix=prefix)
        keys = sorted(o["Key"] for o in resp.get("Contents", []) if not o["Key"].endswith(".job.json"))
        for obj in keys:
            return obj.rsplit(".", 1)[-1].lower()
        return None

    def load_transcript(self, user: str, rid: str) -> dict:
        key = f"users/{_safe(user)}/{_safe(rid)}.json"
        try:
            obj = self.client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as e:
            if _is_not_found(e):
                raise FileNotFoundError(rid) from e
            raise
        return json.loads(obj["Body"].read())

    def save_transcript(self, user: str, rid: str, body: dict) -> int:
        key = f"users/{_safe(user)}/{_safe(rid)}.json"
        try:
            current_obj = self.client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as e:
            if _is_not_found(e):
                raise FileNotFoundError(rid) from e
            raise

        etag = current_obj["ETag"]
        current = json.loads(current_obj["Body"].read())
        if body.get("version") != current["version"]:
            raise VersionConflict(f"stale version {body.get('version')} != {current['version']}")

        body["version"] = current["version"] + 1
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        try:
            self.client.put_object(
                Bucket=self.bucket, Key=key, Body=payload,
                IfMatch=etag, ContentType="application/json",
            )
        except ClientError as e:
            if _is_precondition_failed(e):
                raise VersionConflict("concurrent modification detected") from e
            raise
        return body["version"]


def _error_code(e: ClientError) -> str:
    return e.response.get("Error", {}).get("Code", "")


def _http_status(e: ClientError) -> int | None:
    return e.response.get("ResponseMetadata", {}).get("HTTPStatusCode")


def _is_not_found(e: ClientError) -> bool:
    return _error_code(e) in _NOT_FOUND_CODES or _http_status(e) == 404


def _is_precondition_failed(e: ClientError) -> bool:
    return _error_code(e) in _PRECONDITION_FAILED_CODES or _http_status(e) == 412
