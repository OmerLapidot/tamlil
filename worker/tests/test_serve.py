"""serve.py: the SageMaker inference contract, the duration guard's
failed-status path, the happy-path S3 side effects, and recordings.json's
concurrency-safe read-modify-write (moto-backed, matching
server/tests/test_storage_s3.py's pattern)."""
import json

import boto3
import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from moto import mock_aws

import serve
from serve import InvalidJobInput, RecordingsConflict, app, run_job, update_recording
from transcribe import DurationExceeded

BUCKET = "tamlil-test-bucket"
REGION = "eu-central-1"
USER = "guest"
RID = "r1"


@pytest.fixture()
def s3():
    with mock_aws():
        client = boto3.client("s3", region_name=REGION)
        client.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION})
        yield client


def _seed_recording(s3, entry):
    s3.put_object(
        Bucket=BUCKET, Key=f"users/{USER}/recordings.json",
        Body=json.dumps([entry], ensure_ascii=False).encode("utf-8"),
    )


def _read_recording(s3):
    obj = s3.get_object(Bucket=BUCKET, Key=f"users/{USER}/recordings.json")
    entries = json.loads(obj["Body"].read())
    return next(e for e in entries if e["id"] == RID)


# --------------------------------------------------------------------------
# /ping
# --------------------------------------------------------------------------

def test_ping_returns_200():
    client = TestClient(app)
    resp = client.get("/ping")
    assert resp.status_code == 200


# --------------------------------------------------------------------------
# defense-in-depth input validation: this worker is a separately-invocable
# SageMaker endpoint, so /invocations must NOT trust that a job body's
# user/rid/ext/audioKey already went through server/app.py's own
# validation. Mirrors server/storage.py's _SLUG_RE/_safe and
# server/app.py's _ALLOWED_UPLOAD_EXTS (see serve._validate_job_input).
# --------------------------------------------------------------------------

@pytest.mark.parametrize("bad_user", ["../evil", "a/b", "UP", "user\n", "", "us er", "..", "/etc/passwd"])
def test_validate_job_input_rejects_malformed_user(bad_user):
    with pytest.raises(InvalidJobInput):
        serve._validate_job_input(bad_user, RID, "m4a", f"users/{bad_user}/uploads/{RID}.m4a")


@pytest.mark.parametrize("bad_rid", ["../evil", "a/b", "UP", "rid\n", "", ".."])
def test_validate_job_input_rejects_malformed_rid(bad_rid):
    with pytest.raises(InvalidJobInput):
        serve._validate_job_input(USER, bad_rid, "m4a", f"users/{USER}/uploads/{bad_rid}.m4a")


@pytest.mark.parametrize("bad_ext", ["exe", "M4A", "mp3;rm", "", "wav.exe", "m4a "])
def test_validate_job_input_rejects_disallowed_ext(bad_ext):
    with pytest.raises(InvalidJobInput):
        serve._validate_job_input(USER, RID, bad_ext, f"users/{USER}/uploads/{RID}.{bad_ext}")


def test_validate_job_input_rejects_audio_key_for_different_user():
    # user/rid/ext are all individually valid on their own, but audioKey
    # points at a DIFFERENT user's upload -- must still be rejected. This
    # is the check that stops a crafted job from pointing the S3
    # download/CopySource at cross-user data.
    with pytest.raises(InvalidJobInput):
        serve._validate_job_input(USER, RID, "m4a", f"users/someone-else/uploads/{RID}.m4a")


def test_validate_job_input_rejects_audio_key_for_different_rid():
    with pytest.raises(InvalidJobInput):
        serve._validate_job_input(USER, RID, "m4a", f"users/{USER}/uploads/other-rid.m4a")


def test_validate_job_input_rejects_audio_key_outside_uploads_prefix():
    with pytest.raises(InvalidJobInput):
        serve._validate_job_input(USER, RID, "m4a", f"users/{USER}/recordings.json")


def test_validate_job_input_rejects_audio_key_extension_mismatch():
    with pytest.raises(InvalidJobInput):
        serve._validate_job_input(USER, RID, "m4a", f"users/{USER}/uploads/{RID}.wav")


def test_validate_job_input_accepts_well_formed_input():
    # Sanity check the happy path isn't accidentally broken by the guard.
    serve._validate_job_input(USER, RID, "m4a", f"users/{USER}/uploads/{RID}.m4a")


def test_run_job_rejects_invalid_user_before_touching_s3_nothing_written(s3):
    # Nothing seeded at all -- if run_job somehow got past validation it
    # would blow up trying to download a nonexistent S3 object instead;
    # asserting InvalidJobInput (not some ClientError) proves validation
    # ran BEFORE any S3 access, per the "before any S3/filesystem/model
    # work" requirement.
    with pytest.raises(InvalidJobInput):
        run_job("../evil", RID, f"users/../evil/uploads/{RID}.m4a", "m4a", 2.0, BUCKET)

    listed = s3.list_objects_v2(Bucket=BUCKET)
    assert listed.get("KeyCount", 0) == 0


def test_run_job_rejects_mismatched_audio_key_leaves_existing_entry_untouched(s3):
    _seed_recording(s3, {"id": RID, "title": "t", "status": "processing", "durationSec": 0,
                          "audioUrl": f"/audio/{USER}/{RID}.m4a"})
    s3.put_object(Bucket=BUCKET, Key=f"users/{USER}/uploads/{RID}.m4a", Body=b"real bytes")

    # Classic confused-deputy attempt: user/rid/ext are each individually
    # valid, but audioKey points at a different user's upload key.
    with pytest.raises(InvalidJobInput):
        run_job(USER, RID, f"users/other-user/uploads/{RID}.m4a", "m4a", 2.0, BUCKET)

    # The legitimate entry must be untouched -- still "processing", not
    # flipped to "failed" or "ready" -- and no transcript was produced.
    entry = _read_recording(s3)
    assert entry["status"] == "processing"
    with pytest.raises(ClientError):
        s3.get_object(Bucket=BUCKET, Key=f"users/{USER}/{RID}.json")


def test_invocations_route_rejects_path_traversal_user_with_400():
    client = TestClient(app)
    resp = client.post("/invocations", json={
        "user": "../evil", "rid": RID, "audioKey": f"users/../evil/uploads/{RID}.m4a",
        "ext": "m4a", "maxHours": 2.0, "dataBucket": BUCKET,
    })
    assert resp.status_code == 400
    assert resp.json() == {"error": "invalid input"}


def test_invocations_route_rejects_uppercase_user_with_400():
    client = TestClient(app)
    resp = client.post("/invocations", json={
        "user": "UP", "rid": RID, "audioKey": f"users/UP/uploads/{RID}.m4a",
        "ext": "m4a", "maxHours": 2.0, "dataBucket": BUCKET,
    })
    assert resp.status_code == 400
    assert resp.json() == {"error": "invalid input"}


def test_invocations_route_rejects_slash_in_rid_with_400():
    client = TestClient(app)
    resp = client.post("/invocations", json={
        "user": USER, "rid": "a/b", "audioKey": f"users/{USER}/uploads/a/b.m4a",
        "ext": "m4a", "maxHours": 2.0, "dataBucket": BUCKET,
    })
    assert resp.status_code == 400
    assert resp.json() == {"error": "invalid input"}


def test_invocations_route_rejects_disallowed_ext_with_400():
    client = TestClient(app)
    resp = client.post("/invocations", json={
        "user": USER, "rid": RID, "audioKey": f"users/{USER}/uploads/{RID}.exe",
        "ext": "exe", "maxHours": 2.0, "dataBucket": BUCKET,
    })
    assert resp.status_code == 400
    assert resp.json() == {"error": "invalid input"}


def test_invocations_route_rejects_mismatched_audio_key_with_400():
    client = TestClient(app)
    resp = client.post("/invocations", json={
        "user": USER, "rid": RID, "audioKey": f"users/other-user/uploads/{RID}.m4a",
        "ext": "m4a", "maxHours": 2.0, "dataBucket": BUCKET,
    })
    assert resp.status_code == 400
    assert resp.json() == {"error": "invalid input"}


# --------------------------------------------------------------------------
# duration guard -> failed
# --------------------------------------------------------------------------

def test_run_job_over_duration_marks_failed_no_transcript(s3, monkeypatch):
    _seed_recording(s3, {"id": RID, "title": "ארוך מדי", "status": "processing", "durationSec": 0,
                          "audioUrl": f"/audio/{USER}/{RID}.m4a"})
    s3.put_object(Bucket=BUCKET, Key=f"users/{USER}/uploads/{RID}.m4a", Body=b"fake audio bytes")

    monkeypatch.setattr(serve, "check_duration_guard", lambda path, max_hours: (_ for _ in ()).throw(DurationExceeded(3 * 3600.0, 2.0)))

    result = run_job(USER, RID, f"users/{USER}/uploads/{RID}.m4a", "m4a", 2.0, BUCKET)

    assert result == {"status": "failed", "error": "exceeds 2h"}
    entry = _read_recording(s3)
    assert entry["status"] == "failed"
    assert entry["error"] == "exceeds 2h"
    # No transcript should have been produced.
    with pytest.raises(ClientError):
        s3.get_object(Bucket=BUCKET, Key=f"users/{USER}/{RID}.json")


def test_run_job_handled_pipeline_exception_marks_failed(s3, monkeypatch):
    _seed_recording(s3, {"id": RID, "title": "ת", "status": "processing", "durationSec": 0,
                          "audioUrl": f"/audio/{USER}/{RID}.m4a"})
    s3.put_object(Bucket=BUCKET, Key=f"users/{USER}/uploads/{RID}.m4a", Body=b"fake audio bytes")

    monkeypatch.setattr(serve, "check_duration_guard", lambda path, max_hours: 10.0)

    def boom(path):
        raise ValueError("could not decode audio")

    monkeypatch.setattr(serve, "run_pipeline", boom)

    result = run_job(USER, RID, f"users/{USER}/uploads/{RID}.m4a", "m4a", 2.0, BUCKET)

    assert result == {"status": "failed", "error": "could not decode audio"}
    entry = _read_recording(s3)
    assert entry["status"] == "failed"
    assert entry["error"] == "could not decode audio"


# --------------------------------------------------------------------------
# happy path -> ready + S3 side effects
# --------------------------------------------------------------------------

def test_run_job_success_writes_transcript_copies_audio_marks_ready(s3, monkeypatch):
    _seed_recording(s3, {"id": RID, "title": "כותרת מקורית", "status": "processing", "durationSec": 0,
                          "audioUrl": f"/audio/{USER}/{RID}.m4a"})
    s3.put_object(Bucket=BUCKET, Key=f"users/{USER}/uploads/{RID}.m4a", Body=b"fake audio bytes")

    monkeypatch.setattr(serve, "check_duration_guard", lambda path, max_hours: 42.0)

    fake_transcript = {
        "version": 1,
        "speakers": {"SPEAKER_00": "דובר 1"},
        "segments": [{"id": "abc", "start": 0.0, "end": 1.0, "speaker": "SPEAKER_00",
                      "text": "שלום", "confidence": 0.9}],
    }
    monkeypatch.setattr(serve, "run_pipeline", lambda path: fake_transcript)

    result = run_job(USER, RID, f"users/{USER}/uploads/{RID}.m4a", "m4a", 2.0, BUCKET)

    assert result == {"status": "ready"}

    entry = _read_recording(s3)
    assert entry["status"] == "ready"
    assert entry["durationSec"] == 42
    assert entry["audioUrl"] == f"/audio/{USER}/{RID}.m4a"
    assert entry["title"] == "כותרת מקורית"  # preserved from the processing placeholder
    assert "error" not in entry

    transcript_obj = s3.get_object(Bucket=BUCKET, Key=f"users/{USER}/{RID}.json")
    assert json.loads(transcript_obj["Body"].read()) == fake_transcript

    audio_obj = s3.get_object(Bucket=BUCKET, Key=f"audio/{USER}/{RID}.m4a")
    assert audio_obj["Body"].read() == b"fake audio bytes"


def test_run_job_clears_stale_error_on_success_retry(s3, monkeypatch):
    _seed_recording(s3, {"id": RID, "title": "t", "status": "failed", "error": "exceeds 2h",
                          "durationSec": 0, "audioUrl": f"/audio/{USER}/{RID}.m4a"})
    s3.put_object(Bucket=BUCKET, Key=f"users/{USER}/uploads/{RID}.m4a", Body=b"bytes")
    monkeypatch.setattr(serve, "check_duration_guard", lambda path, max_hours: 5.0)
    monkeypatch.setattr(serve, "run_pipeline", lambda path: {"version": 1, "speakers": {}, "segments": []})

    run_job(USER, RID, f"users/{USER}/uploads/{RID}.m4a", "m4a", 2.0, BUCKET)

    entry = _read_recording(s3)
    assert entry["status"] == "ready"
    assert "error" not in entry


# --------------------------------------------------------------------------
# recordings.json RMW: concurrency safety
# --------------------------------------------------------------------------

def test_moto_enforces_ifmatch_precondition(s3):
    # Sanity guard on the test infra itself (mirrors
    # server/tests/test_storage_s3.py's identical check): if a moto
    # upgrade ever stops enforcing IfMatch, the race test below would
    # silently stop testing anything real.
    etag_a = s3.put_object(Bucket=BUCKET, Key="cond.json", Body=b"a")["ETag"]
    s3.put_object(Bucket=BUCKET, Key="cond.json", Body=b"b")
    with pytest.raises(ClientError) as exc_info:
        s3.put_object(Bucket=BUCKET, Key="cond.json", Body=b"c", IfMatch=etag_a)
    assert exc_info.value.response["Error"]["Code"] in ("PreconditionFailed", "412")


def test_update_recording_retries_and_succeeds_after_concurrent_write(s3, monkeypatch):
    """Construct a GetObject -> PutObject race: between our read and our
    write, a concurrent user edit lands (e.g. renames the title) and
    changes the ETag. The first PUT attempt must lose (IfMatch mismatch);
    the retry loop must re-read the new version and succeed on attempt 2 --
    proving this is a genuine retry, not just conflict detection."""
    _seed_recording(s3, {"id": RID, "title": "before", "status": "processing", "durationSec": 0,
                          "audioUrl": f"/audio/{USER}/{RID}.m4a"})

    real_get = s3.get_object
    state = {"raced": False}

    def racing_get(*args, **kwargs):
        # Mirrors server/tests/test_storage_s3.py's
        # test_save_transcript_ifmatch_rejects_stale_etag_race: fetch first
        # (capturing the OLD ETag for the caller), THEN perform the
        # out-of-band write, but return the STALE result unmodified -- the
        # caller's subsequent IfMatch=<old ETag> PUT will then genuinely
        # race against S3's real current state and lose. Deliberately does
        # NOT read `result["Body"]` here, since that would consume the
        # stream the real caller still needs to read.
        result = real_get(*args, **kwargs)
        if not state["raced"] and kwargs.get("Key") == f"users/{USER}/recordings.json":
            state["raced"] = True
            raced_entries = [{"id": RID, "title": "renamed concurrently", "status": "processing",
                              "durationSec": 0, "audioUrl": f"/audio/{USER}/{RID}.m4a"}]
            s3.put_object(Bucket=BUCKET, Key=f"users/{USER}/recordings.json",
                          Body=json.dumps(raced_entries, ensure_ascii=False).encode("utf-8"))
        return result

    monkeypatch.setattr(s3, "get_object", racing_get)
    monkeypatch.setattr(serve, "_s3_client", lambda: s3)

    def mutate(entry):
        entry = dict(entry)
        entry["status"] = "ready"
        return entry

    updated = update_recording(s3, BUCKET, USER, RID, mutate)

    assert state["raced"] is True
    assert updated["status"] == "ready"
    entry = _read_recording(s3)
    assert entry["status"] == "ready"
    # The concurrent user edit survived -- the worker only touched its own
    # fields, re-based on top of the latest version.
    assert entry["title"] == "renamed concurrently"


def test_update_recording_exhausts_retries_raises_conflict(s3, monkeypatch):
    _seed_recording(s3, {"id": RID, "title": "t", "status": "processing"})

    def always_conflict(*args, **kwargs):
        raise RecordingsConflict("nope")

    monkeypatch.setattr(serve, "_put_recordings", always_conflict)

    with pytest.raises(RecordingsConflict):
        update_recording(s3, BUCKET, USER, RID, lambda e: {**(e or {"id": RID}), "status": "ready"}, retries=3)


def test_update_recording_creates_entry_when_missing(s3):
    # No prior recordings.json at all for this user -- update_recording
    # must still work (first-write case, matches storage_s3.py's
    # etag=None -> unconditional PUT behavior).
    def mutate(entry):
        assert entry is None
        return {"id": RID, "status": "ready"}

    updated = update_recording(s3, BUCKET, USER, RID, mutate)
    assert updated == {"id": RID, "status": "ready"}
    assert _read_recording(s3) == {"id": RID, "status": "ready"}


# --------------------------------------------------------------------------
# /invocations route wiring
# --------------------------------------------------------------------------

def test_invocations_route_delegates_to_run_job(monkeypatch):
    captured = {}

    def fake_run_job(user, rid, audio_key, ext, max_hours, data_bucket):
        captured.update(user=user, rid=rid, audio_key=audio_key, ext=ext,
                         max_hours=max_hours, data_bucket=data_bucket)
        return {"status": "ready"}

    monkeypatch.setattr(serve, "run_job", fake_run_job)
    client = TestClient(app)
    resp = client.post("/invocations", json={
        "user": USER, "rid": RID, "audioKey": f"users/{USER}/uploads/{RID}.m4a",
        "ext": "m4a", "maxHours": 2.0, "dataBucket": BUCKET,
    })
    assert resp.status_code == 200
    assert resp.json() == {"status": "ready"}
    assert captured == {"user": USER, "rid": RID, "audio_key": f"users/{USER}/uploads/{RID}.m4a",
                        "ext": "m4a", "max_hours": 2.0, "data_bucket": BUCKET}


def test_dockerfile_provides_sagemaker_serve_command():
    """SageMaker hosting launches the container as `docker run <image> serve`,
    overriding the image CMD with the single arg `serve`, which the NVIDIA base
    image's entrypoint execs. So a `serve` executable MUST be on PATH or the
    container dies at startup with `exec: serve: not found` and the endpoint
    fails its ping health check. Guard that the Dockerfile still creates it
    (a real deploy validated it end-to-end; this catches accidental removal
    without needing to run the ~9GB GPU image)."""
    from pathlib import Path

    dockerfile = (Path(__file__).resolve().parent.parent / "Dockerfile").read_text()
    assert "/usr/local/bin/serve" in dockerfile, "Dockerfile must install a `serve` command on PATH for SageMaker hosting"
    # and it must actually launch the server, not just exist
    assert "serve.py" in dockerfile
