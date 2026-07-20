import json
import re

import boto3
import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from moto import mock_aws

import storage
from app import app
from storage_s3 import S3StorageBackend

BUCKET = "tamlil-test-bucket"
REGION = "eu-central-1"


def _client(user: str) -> TestClient:
    return TestClient(app, headers={"x-tamlil-user": user})


def _seed_recordings(s3, user: str, entries: list[dict]) -> None:
    s3.put_object(
        Bucket=BUCKET, Key=f"users/{user}/recordings.json",
        Body=json.dumps(entries, ensure_ascii=False).encode("utf-8"),
    )


@pytest.fixture()
def s3_backend(monkeypatch):
    """Point storage.py's module-level API at a real S3StorageBackend backed
    by a moto-mocked bucket, without flipping the TAMLIL_STORAGE env var
    (which storage.py only reads once, at import time). This lets these
    tests exercise the actual boto3 presign/list/delete-by-prefix logic
    through app.py's routes exactly as production does."""
    with mock_aws():
        s3 = boto3.client("s3", region_name=REGION)
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION})
        backend = S3StorageBackend(BUCKET, REGION)
        monkeypatch.setattr(storage, "list_recordings", backend.list_recordings)
        monkeypatch.setattr(storage, "load_transcript", backend.load_transcript)
        monkeypatch.setattr(storage, "save_transcript", backend.save_transcript)
        monkeypatch.setattr(storage, "add_or_update_recording", backend.add_or_update_recording)
        monkeypatch.setattr(storage, "delete_recording", backend.delete_recording)
        monkeypatch.setattr(storage, "presign_upload", backend.presign_upload)
        monkeypatch.setattr(storage, "find_upload", backend.find_upload)
        monkeypatch.setattr(storage, "put_job_input", backend.put_job_input)
        yield s3


# --- presign (POST /api/recordings) -------------------------------------

def test_presign_returns_key_with_correct_shape(s3_backend):
    r = _client("guest").post(
        "/api/recordings", json={"filename": "clip.m4a", "contentType": "audio/mp4"})
    assert r.status_code == 200
    body = r.json()
    assert re.fullmatch(r"[0-9a-f]{8}", body["rid"])
    assert body["key"] == f"users/guest/uploads/{body['rid']}.m4a"
    assert body["uploadUrl"] is not None
    assert f"users/guest/uploads/{body['rid']}.m4a" in body["uploadUrl"]


def test_presign_bad_extension_400(s3_backend):
    r = _client("guest").post(
        "/api/recordings", json={"filename": "clip.exe", "contentType": "application/octet-stream"})
    assert r.status_code == 400


def test_presign_missing_extension_400(s3_backend):
    r = _client("guest").post("/api/recordings", json={"filename": "clipnoext"})
    assert r.status_code == 400


def test_presign_local_mode_returns_local_flag(tmp_path, monkeypatch):
    # No s3_backend fixture here -- exercises the real local-storage dispatch
    # (storage.py falls back to it when TAMLIL_STORAGE != 's3').
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    r = _client("guest").post(
        "/api/recordings", json={"filename": "clip.m4a", "contentType": "audio/mp4"})
    assert r.status_code == 200
    body = r.json()
    assert body["uploadUrl"] is None
    assert body["local"] is True
    assert body["key"] == f"users/guest/uploads/{body['rid']}.m4a"


# --- quota ---------------------------------------------------------------

def test_quota_blocks_third_recording_for_guest(s3_backend):
    _seed_recordings(s3_backend, "guest", [
        {"id": "r1", "title": "a", "durationSec": 1, "audioUrl": "/audio/guest/r1.m4a", "status": "ready"},
        {"id": "r2", "title": "b", "durationSec": 1, "audioUrl": "/audio/guest/r2.m4a", "status": "processing"},
    ])
    r = _client("guest").post("/api/recordings", json={"filename": "clip.m4a"})
    assert r.status_code == 403
    assert r.json() == {"error": "quota"}


def test_quota_ignores_failed_entries(s3_backend):
    _seed_recordings(s3_backend, "guest", [
        {"id": "r1", "title": "a", "durationSec": 1, "audioUrl": "/audio/guest/r1.m4a",
         "status": "failed", "error": "boom"},
        {"id": "r2", "title": "b", "durationSec": 1, "audioUrl": "/audio/guest/r2.m4a",
         "status": "failed", "error": "boom"},
    ])
    r = _client("guest").post("/api/recordings", json={"filename": "clip.m4a"})
    assert r.status_code == 200


def test_quota_unlimited_for_owner(s3_backend):
    _seed_recordings(s3_backend, "owner", [
        {"id": f"r{i}", "title": "a", "durationSec": 1, "audioUrl": f"/audio/owner/r{i}.m4a",
         "status": "ready"}
        for i in range(5)
    ])
    r = _client("owner").post("/api/recordings", json={"filename": "clip.m4a"})
    assert r.status_code == 200


# --- transcribe (stub) ----------------------------------------------------

def _seed_upload(s3, user: str, rid: str, ext: str = "m4a") -> None:
    """Simulate a completed presigned PUT: the raw upload object exists."""
    s3.put_object(Bucket=BUCKET, Key=f"users/{user}/uploads/{rid}.{ext}", Body=b"raw")


def test_transcribe_creates_processing_entry(s3_backend):
    _seed_upload(s3_backend, "guest", "clip0001", "m4a")
    r = _client("guest").post("/api/recordings/clip0001/transcribe", json={"filename": "MyClip.m4a"})
    assert r.status_code == 200
    assert r.json() == {
        "id": "clip0001",
        "title": "MyClip",
        "status": "processing",
        "durationSec": 0,
        "audioUrl": "/audio/guest/clip0001.m4a",
    }
    listed = _client("guest").get("/api/recordings").json()
    assert any(rec["id"] == "clip0001" and rec["status"] == "processing" for rec in listed)


def test_transcribe_without_prior_upload_400(s3_backend):
    # No uploads/<rid>.* object exists -> transcribe must refuse to create a
    # counting entry out of thin air (the quota-bypass this fix closes).
    r = _client("guest").post("/api/recordings/madeup01/transcribe", json={"filename": "x.m4a"})
    assert r.status_code == 400
    assert r.json() == {"error": "no upload"}
    assert _client("guest").get("/api/recordings").json() == []


def test_transcribe_binds_ext_from_uploaded_object(s3_backend):
    # Upload is a .wav, but the client lies with a .mp3 filename. audioUrl
    # must follow the REAL uploaded object's extension, not the filename.
    _seed_upload(s3_backend, "guest", "clip0009", "wav")
    r = _client("guest").post("/api/recordings/clip0009/transcribe", json={"filename": "liar.mp3"})
    assert r.status_code == 200
    assert r.json()["audioUrl"] == "/audio/guest/clip0009.wav"


def test_transcribe_past_quota_403(s3_backend):
    # The core bypass scenario: guest is already at her cap of 2, but crafts a
    # 3rd upload directly and calls transcribe with a made-up rid. The
    # authoritative gate in transcribe must still reject with 403.
    _seed_recordings(s3_backend, "guest", [
        {"id": "r1", "title": "a", "durationSec": 1, "audioUrl": "/audio/guest/r1.m4a", "status": "ready"},
        {"id": "r2", "title": "b", "durationSec": 1, "audioUrl": "/audio/guest/r2.m4a", "status": "processing"},
    ])
    _seed_upload(s3_backend, "guest", "sneaky01", "m4a")
    r = _client("guest").post("/api/recordings/sneaky01/transcribe", json={"filename": "x.m4a"})
    assert r.status_code == 403
    assert r.json() == {"error": "quota"}
    # And no entry leaked into the list.
    assert not any(rec["id"] == "sneaky01" for rec in _client("guest").get("/api/recordings").json())


def test_transcribe_retry_of_existing_entry_not_blocked_by_own_count(s3_backend):
    # A user at the cap whose 2nd entry is this very rid must be able to
    # re-call transcribe on it (retry) without tripping the cap on itself.
    _seed_recordings(s3_backend, "guest", [
        {"id": "r1", "title": "a", "durationSec": 1, "audioUrl": "/audio/guest/r1.m4a", "status": "ready"},
        {"id": "retry01", "title": "b", "durationSec": 0, "audioUrl": "/audio/guest/retry01.m4a",
         "status": "failed", "error": "boom"},
    ])
    _seed_upload(s3_backend, "guest", "retry01", "m4a")
    r = _client("guest").post("/api/recordings/retry01/transcribe", json={"filename": "b.m4a"})
    assert r.status_code == 200
    assert r.json()["status"] == "processing"


def test_transcribe_unlimited_user_past_count(s3_backend):
    _seed_recordings(s3_backend, "owner", [
        {"id": f"r{i}", "title": "a", "durationSec": 1, "audioUrl": f"/audio/owner/r{i}.m4a",
         "status": "ready"}
        for i in range(5)
    ])
    _seed_upload(s3_backend, "owner", "extra001", "m4a")
    r = _client("owner").post("/api/recordings/extra001/transcribe", json={"filename": "x.m4a"})
    assert r.status_code == 200


def test_transcribe_bad_rid_400(s3_backend):
    r = _client("guest").post("/api/recordings/UPPER/transcribe", json={"filename": "a.m4a"})
    assert r.status_code == 400


def test_transcribe_version_conflict_409(s3_backend, monkeypatch):
    _seed_upload(s3_backend, "guest", "conf0001", "m4a")

    def boom(*a, **kw):
        raise storage.VersionConflict("concurrent modification of recordings.json")

    monkeypatch.setattr(storage, "add_or_update_recording", boom)
    r = _client("guest").post("/api/recordings/conf0001/transcribe", json={"filename": "x.m4a"})
    assert r.status_code == 409


def test_transcribe_disabled_does_not_touch_sagemaker(s3_backend, monkeypatch):
    monkeypatch.delenv("TAMLIL_TRANSCRIBE_ENABLED", raising=False)
    _seed_upload(s3_backend, "guest", "clip0003", "m4a")
    calls: list[str] = []
    orig_client = boto3.client

    def spy(name, *a, **kw):
        calls.append(name)
        return orig_client(name, *a, **kw)

    monkeypatch.setattr(boto3, "client", spy)
    r = _client("guest").post("/api/recordings/clip0003/transcribe", json={"filename": "a.m4a"})
    assert r.status_code == 200
    assert "sagemaker-runtime" not in calls


def test_transcribe_enabled_invokes_sagemaker_async(s3_backend, monkeypatch):
    # Flag ON: transcribe must write the job-input JSON to S3 and call
    # sagemaker-runtime.invoke_endpoint_async with an InputLocation pointing
    # at it, using the real bound extension/dataBucket/per-user quota.
    monkeypatch.setenv("TAMLIL_TRANSCRIBE_ENABLED", "true")
    monkeypatch.setenv("TAMLIL_SM_ENDPOINT", "tamlil-worker")
    monkeypatch.setenv("TAMLIL_DATA_BUCKET", BUCKET)
    _seed_upload(s3_backend, "guest", "clip0099", "m4a")

    calls: list[dict] = []

    class _FakeSmRuntime:
        def invoke_endpoint_async(self, **kwargs):
            calls.append(kwargs)
            return {"OutputLocation": "s3://out/bucket", "InferenceId": "fake-id"}

    orig_client = boto3.client

    def fake_client(name, *a, **kw):
        if name == "sagemaker-runtime":
            return _FakeSmRuntime()
        return orig_client(name, *a, **kw)

    monkeypatch.setattr(boto3, "client", fake_client)

    r = _client("guest").post("/api/recordings/clip0099/transcribe", json={"filename": "a.m4a"})
    assert r.status_code == 200

    assert len(calls) == 1
    assert calls[0]["EndpointName"] == "tamlil-worker"
    assert calls[0]["InputLocation"] == f"s3://{BUCKET}/users/guest/uploads/clip0099.job.json"

    job = json.loads(
        s3_backend.get_object(Bucket=BUCKET, Key="users/guest/uploads/clip0099.job.json")["Body"].read())
    assert job == {
        "user": "guest",
        "rid": "clip0099",
        "audioKey": "users/guest/uploads/clip0099.m4a",
        "ext": "m4a",
        "maxHours": 2.0,
        "dataBucket": BUCKET,
    }


def test_transcribe_enabled_job_json_does_not_confuse_a_later_find_upload(s3_backend, monkeypatch):
    # The job-input sidecar (<rid>.job.json) lives at the same uploads/
    # prefix as the real audio upload. "job.json" sorts alphabetically
    # before every allowed audio extension, so find_upload must skip it --
    # otherwise a retried transcribe call after the sidecar already exists
    # would wrongly bind ext="json" instead of the real upload's extension.
    monkeypatch.setenv("TAMLIL_TRANSCRIBE_ENABLED", "true")
    monkeypatch.setenv("TAMLIL_SM_ENDPOINT", "tamlil-worker")
    monkeypatch.setenv("TAMLIL_DATA_BUCKET", BUCKET)
    _seed_upload(s3_backend, "guest", "retryjob1", "m4a")

    orig_client = boto3.client

    def fake_client(name, *a, **kw):
        if name == "sagemaker-runtime":
            class _FakeSmRuntime:
                def invoke_endpoint_async(self, **kwargs):
                    return {"OutputLocation": "s3://out/bucket", "InferenceId": "fake-id"}
            return _FakeSmRuntime()
        return orig_client(name, *a, **kw)

    monkeypatch.setattr(boto3, "client", fake_client)

    r1 = _client("guest").post("/api/recordings/retryjob1/transcribe", json={"filename": "a.m4a"})
    assert r1.status_code == 200
    assert r1.json()["audioUrl"] == "/audio/guest/retryjob1.m4a"

    # The sidecar now exists alongside the real upload; a second call (retry)
    # must still bind the real audio extension, not "json".
    r2 = _client("guest").post("/api/recordings/retryjob1/transcribe", json={"filename": "a.m4a"})
    assert r2.status_code == 200
    assert r2.json()["audioUrl"] == "/audio/guest/retryjob1.m4a"


def test_transcribe_enabled_unlimited_user_gets_finite_maxhours(s3_backend, monkeypatch):
    # owner is unlimited -> quotas.max_hours == inf, which json.dumps would
    # emit as the non-standard `Infinity` token. The job must carry a large
    # FINITE maxHours instead so the worker's JSON parses and its duration
    # guard never trips.
    monkeypatch.setenv("TAMLIL_TRANSCRIBE_ENABLED", "true")
    monkeypatch.setenv("TAMLIL_SM_ENDPOINT", "tamlil-worker")
    monkeypatch.setenv("TAMLIL_DATA_BUCKET", BUCKET)
    monkeypatch.delenv("TAMLIL_QUOTA_UNLIMITED", raising=False)  # default -> owner unlimited
    _seed_upload(s3_backend, "owner", "unlim001", "m4a")

    calls: list[dict] = []

    class _FakeSmRuntime:
        def invoke_endpoint_async(self, **kwargs):
            calls.append(kwargs)
            return {"OutputLocation": "s3://out/bucket", "InferenceId": "fake-id"}

    orig_client = boto3.client

    def fake_client(name, *a, **kw):
        if name == "sagemaker-runtime":
            return _FakeSmRuntime()
        return orig_client(name, *a, **kw)

    monkeypatch.setattr(boto3, "client", fake_client)

    r = _client("owner").post("/api/recordings/unlim001/transcribe", json={"filename": "a.m4a"})
    assert r.status_code == 200
    assert r.json()["status"] == "processing"
    assert len(calls) == 1

    raw = s3_backend.get_object(
        Bucket=BUCKET, Key="users/owner/uploads/unlim001.job.json")["Body"].read()
    # The serialized JSON must not contain the non-standard Infinity token.
    assert b"Infinity" not in raw
    job = json.loads(raw)
    mh = job["maxHours"]
    assert mh != float("inf")
    import math
    assert math.isfinite(mh)
    assert mh >= 1e9


def test_transcribe_enabled_enqueue_failure_marks_failed_and_502(s3_backend, monkeypatch):
    # If invoke_endpoint_async raises (throttle / endpoint updating /
    # transient), the just-written `processing` entry must be flipped to
    # `failed` (so it stops burning a quota slot and the user can
    # delete/retry) and the route must return 502 -- never leave a hung
    # `processing` row.
    monkeypatch.setenv("TAMLIL_TRANSCRIBE_ENABLED", "true")
    monkeypatch.setenv("TAMLIL_SM_ENDPOINT", "tamlil-worker")
    monkeypatch.setenv("TAMLIL_DATA_BUCKET", BUCKET)
    _seed_upload(s3_backend, "guest", "boom0001", "m4a")

    class _FakeSmRuntime:
        def invoke_endpoint_async(self, **kwargs):
            raise RuntimeError("ThrottlingException: endpoint is updating")

    orig_client = boto3.client

    def fake_client(name, *a, **kw):
        if name == "sagemaker-runtime":
            return _FakeSmRuntime()
        return orig_client(name, *a, **kw)

    monkeypatch.setattr(boto3, "client", fake_client)

    r = _client("guest").post("/api/recordings/boom0001/transcribe", json={"filename": "a.m4a"})
    assert r.status_code == 502

    # The entry exists but is `failed`, not hung `processing`.
    listed = _client("guest").get("/api/recordings").json()
    entry = next(rec for rec in listed if rec["id"] == "boom0001")
    assert entry["status"] == "failed"
    assert entry.get("error")

    # And it no longer counts against the quota: a failed row is a free slot,
    # so guest (cap 2) can presign again even with this entry present.
    r2 = _client("guest").post("/api/recordings", json={"filename": "next.m4a"})
    assert r2.status_code == 200


def test_transcribe_enabled_put_job_input_failure_marks_failed_and_502(s3_backend, monkeypatch):
    # Same guarantee when the FIRST enqueue step (writing the job-input JSON)
    # fails, before invoke is ever reached.
    monkeypatch.setenv("TAMLIL_TRANSCRIBE_ENABLED", "true")
    monkeypatch.setenv("TAMLIL_SM_ENDPOINT", "tamlil-worker")
    monkeypatch.setenv("TAMLIL_DATA_BUCKET", BUCKET)
    _seed_upload(s3_backend, "guest", "boom0002", "m4a")

    def boom_put(*a, **kw):
        raise RuntimeError("S3 unavailable")

    monkeypatch.setattr(storage, "put_job_input", boom_put)

    r = _client("guest").post("/api/recordings/boom0002/transcribe", json={"filename": "a.m4a"})
    assert r.status_code == 502

    listed = _client("guest").get("/api/recordings").json()
    entry = next(rec for rec in listed if rec["id"] == "boom0002")
    assert entry["status"] == "failed"


# --- delete ----------------------------------------------------------------

def test_delete_removes_entry_transcript_audio_and_upload(s3_backend):
    s3 = s3_backend
    _seed_recordings(s3, "guest", [
        {"id": "r1", "title": "a", "durationSec": 1, "audioUrl": "/audio/guest/r1.m4a", "status": "ready"}])
    s3.put_object(Bucket=BUCKET, Key="users/guest/r1.json",
                  Body=json.dumps({"version": 1, "speakers": {}, "segments": []}).encode())
    s3.put_object(Bucket=BUCKET, Key="audio/guest/r1.m4a", Body=b"audio")
    s3.put_object(Bucket=BUCKET, Key="users/guest/uploads/r1.m4a", Body=b"raw")

    r = _client("guest").delete("/api/recordings/r1")
    assert r.status_code == 204

    assert _client("guest").get("/api/recordings").json() == []
    with pytest.raises(ClientError):
        s3.get_object(Bucket=BUCKET, Key="users/guest/r1.json")
    with pytest.raises(ClientError):
        s3.get_object(Bucket=BUCKET, Key="audio/guest/r1.m4a")
    with pytest.raises(ClientError):
        s3.get_object(Bucket=BUCKET, Key="users/guest/uploads/r1.m4a")


def test_delete_cross_user_isolation(s3_backend):
    s3 = s3_backend
    _seed_recordings(s3, "owner", [
        {"id": "r1", "title": "a", "durationSec": 1, "audioUrl": "/audio/owner/r1.m4a", "status": "ready"}])
    s3.put_object(Bucket=BUCKET, Key="users/owner/r1.json",
                  Body=json.dumps({"version": 1, "speakers": {}, "segments": []}).encode())
    s3.put_object(Bucket=BUCKET, Key="audio/owner/r1.m4a", Body=b"audio")

    r = _client("guest").delete("/api/recordings/r1")
    assert r.status_code == 204  # best-effort no-op: guest never had a r1 of her own

    listed = _client("owner").get("/api/recordings").json()
    assert any(rec["id"] == "r1" for rec in listed)
    assert s3.get_object(Bucket=BUCKET, Key="users/owner/r1.json")
    assert s3.get_object(Bucket=BUCKET, Key="audio/owner/r1.m4a")["Body"].read() == b"audio"


def test_delete_bad_rid_400(s3_backend):
    r = _client("guest").delete("/api/recordings/../etc")
    assert r.status_code in (400, 404)


def test_delete_version_conflict_409(s3_backend, monkeypatch):
    def boom(*a, **kw):
        raise storage.VersionConflict("concurrent modification of recordings.json")

    monkeypatch.setattr(storage, "delete_recording", boom)
    r = _client("guest").delete("/api/recordings/r1")
    assert r.status_code == 409


# --- local-dev transcribe path (no S3) ----------------------------------

def test_transcribe_local_requires_and_binds_upload(tmp_path, monkeypatch):
    # Exercises the real local-storage dispatch end-to-end: no upload -> 400,
    # then seed a local uploads file and confirm the ext is bound from it.
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    monkeypatch.delenv("TAMLIL_TRANSCRIBE_ENABLED", raising=False)

    r = _client("local").post("/api/recordings/loc00001/transcribe", json={"filename": "x.m4a"})
    assert r.status_code == 400 and r.json() == {"error": "no upload"}

    uploads = tmp_path / "users" / "local" / "uploads"
    uploads.mkdir(parents=True)
    (uploads / "loc00001.opus").write_bytes(b"raw")

    r = _client("local").post("/api/recordings/loc00001/transcribe", json={"filename": "x.m4a"})
    assert r.status_code == 200
    assert r.json()["audioUrl"] == "/audio/local/loc00001.opus"
