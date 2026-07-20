import json
import os
import re
import threading
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"

_save_lock = threading.Lock()

# User ids and recording ids are used to build filesystem paths / S3 keys.
# Restricting them to this charset rules out path traversal ("..", "/") and
# any cross-user access via a crafted id. Matched with re.fullmatch (not a
# `$`-anchored re.match): Python's `$` also matches just before a terminal
# newline, so `_safe("user\n")` would otherwise slip through on a
# security-critical guard. fullmatch anchors both ends with no newline
# exemption.
_SLUG_RE = re.compile(r"[a-z0-9_-]+")


class VersionConflict(Exception):
    pass


def _safe(seg: str) -> str:
    """Validate a user/recording id segment, raising ValueError if unsafe."""
    if not _SLUG_RE.fullmatch(seg):
        raise ValueError(f"invalid slug: {seg!r}")
    return seg


def _user_dir(user: str) -> Path:
    return DATA_DIR / "users" / _safe(user)


def _with_default_status(entries: list[dict]) -> list[dict]:
    """Legacy recordings.json entries predate the `status` field (sub-project
    2). Treat their absence as 'ready' so old and new entries are
    indistinguishable to callers."""
    for entry in entries:
        entry.setdefault("status", "ready")
    return entries


def _list_recordings_local(user: str) -> list[dict]:
    path = _user_dir(user) / "recordings.json"
    if not path.exists():
        return []
    return _with_default_status(json.loads(path.read_text()))


def _write_recordings_local(user: str, entries: list[dict]) -> None:
    user_dir = _user_dir(user)
    user_dir.mkdir(parents=True, exist_ok=True)
    tmp = user_dir / "recordings.json.tmp"
    tmp.write_text(json.dumps(entries, ensure_ascii=False))
    tmp.replace(user_dir / "recordings.json")


def _add_or_update_recording_local(user: str, entry: dict) -> None:
    rid = _safe(entry["id"])
    with _save_lock:
        entries = [e for e in _list_recordings_local(user) if e.get("id") != rid]
        entries.append(entry)
        _write_recordings_local(user, entries)


def _delete_recording_local(user: str, rid: str) -> None:
    _safe(user)
    _safe(rid)
    with _save_lock:
        entries = [e for e in _list_recordings_local(user) if e.get("id") != rid]
        _write_recordings_local(user, entries)

    # Best-effort cleanup below: a partially-uploaded/never-transcribed
    # recording may be missing some of these files, so every removal
    # tolerates "doesn't exist" and nothing else raises.
    (_user_dir(user) / f"{rid}.json").unlink(missing_ok=True)

    audio_dir = DATA_DIR / "audio" / user
    if audio_dir.exists():
        for path in audio_dir.glob(f"{rid}.*"):
            path.unlink(missing_ok=True)

    uploads_dir = _user_dir(user) / "uploads"
    if uploads_dir.exists():
        for path in uploads_dir.glob(f"{rid}.*"):
            path.unlink(missing_ok=True)


def _presign_upload_local(user: str, rid: str, ext: str) -> None:
    """The local filesystem backend has no S3 to presign against; the
    caller (app.py) falls back to a `local: true` response with no
    uploadUrl."""
    _safe(user)
    _safe(rid)
    return None


def _find_upload_local(user: str, rid: str) -> str | None:
    """Return the extension of the raw upload object for `rid` if one exists
    under users/<user>/uploads/, else None. Used by transcribe to confirm a
    real prior upload and to derive the true audio extension. Skips the
    `<rid>.job.json` sidecar written by put_job_input -- see the S3 backend's
    find_upload for why (it would otherwise win the sort over every real
    audio extension)."""
    _safe(user)
    _safe(rid)
    uploads_dir = _user_dir(user) / "uploads"
    if not uploads_dir.exists():
        return None
    for path in sorted(uploads_dir.glob(f"{rid}.*")):
        if path.name.endswith(".job.json"):
            continue
        return path.suffix.lstrip(".").lower()
    return None


def _put_job_input_local(user: str, rid: str, job: dict) -> str:
    """Local dev has no S3 to write a SageMaker job-input pointer to;
    TAMLIL_TRANSCRIBE_ENABLED is only ever set for the S3-backed deploy, so
    this exists purely for interface symmetry with the S3 backend (and so a
    test could exercise it against the local backend without an AWS
    dependency). Writes alongside the raw upload, like the S3 version."""
    _safe(user)
    _safe(rid)
    uploads_dir = _user_dir(user) / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    path = uploads_dir / f"{rid}.job.json"
    path.write_text(json.dumps(job, ensure_ascii=False))
    return f"file://{path}"


def _load_transcript_local(user: str, rid: str) -> dict:
    path = _user_dir(user) / f"{_safe(rid)}.json"
    if not path.exists():
        raise FileNotFoundError(rid)
    return json.loads(path.read_text())


def _save_transcript_local(user: str, rid: str, body: dict) -> int:
    _safe(rid)
    with _save_lock:
        current = _load_transcript_local(user, rid)
        if body.get("version") != current["version"]:
            raise VersionConflict(f"stale version {body.get('version')} != {current['version']}")
        body["version"] = current["version"] + 1
        user_dir = _user_dir(user)
        tmp = user_dir / f"{rid}.json.tmp"
        tmp.write_text(json.dumps(body, ensure_ascii=False))
        tmp.replace(user_dir / f"{rid}.json")
        return body["version"]


# Backend selector: local JSON files by default (dev/tests), S3 when
# TAMLIL_STORAGE=s3 (cloud deploy, e.g. Lambda's ephemeral filesystem).
# boto3 is only imported here, inside the s3 branch, so local dev/tests
# never need it at runtime.
if os.environ.get("TAMLIL_STORAGE") == "s3":
    from storage_s3 import S3StorageBackend

    _bucket = os.environ.get("TAMLIL_DATA_BUCKET")
    if not _bucket:
        raise RuntimeError("TAMLIL_DATA_BUCKET must be set when TAMLIL_STORAGE=s3")

    _backend = S3StorageBackend(
        _bucket,
        os.environ.get("AWS_REGION", "eu-central-1"),
    )

    def list_recordings(user: str) -> list[dict]:
        return _backend.list_recordings(user)

    def load_transcript(user: str, rid: str) -> dict:
        return _backend.load_transcript(user, rid)

    def save_transcript(user: str, rid: str, body: dict) -> int:
        return _backend.save_transcript(user, rid, body)

    def add_or_update_recording(user: str, entry: dict) -> None:
        _backend.add_or_update_recording(user, entry)

    def delete_recording(user: str, rid: str) -> None:
        _backend.delete_recording(user, rid)

    def presign_upload(user: str, rid: str, ext: str) -> str | None:
        return _backend.presign_upload(user, rid, ext)

    def find_upload(user: str, rid: str) -> str | None:
        return _backend.find_upload(user, rid)

    def put_job_input(user: str, rid: str, job: dict) -> str:
        return _backend.put_job_input(user, rid, job)
else:
    list_recordings = _list_recordings_local
    load_transcript = _load_transcript_local
    save_transcript = _save_transcript_local
    add_or_update_recording = _add_or_update_recording_local
    delete_recording = _delete_recording_local
    presign_upload = _presign_upload_local
    put_job_input = _put_job_input_local
    find_upload = _find_upload_local
