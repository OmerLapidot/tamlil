import json

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from storage import VersionConflict
from storage_s3 import S3StorageBackend

BUCKET = "tamlil-test-bucket"
REGION = "eu-central-1"
USER = "owner"

RECORDINGS = [{"id": "r1", "title": "בדיקה", "durationSec": 10, "audioUrl": "/audio/r1.m4a"}]
TRANSCRIPT_V1 = {
    "version": 1,
    "speakers": {"SPEAKER_00": "דובר 1"},
    "segments": [{"id": "a", "start": 0, "end": 2, "speaker": "SPEAKER_00",
                  "text": "שלום", "confidence": 1.0}],
}


@pytest.fixture()
def s3():
    with mock_aws():
        client = boto3.client("s3", region_name=REGION)
        client.create_bucket(
            Bucket=BUCKET,
            CreateBucketConfiguration={"LocationConstraint": REGION},
        )
        client.put_object(
            Bucket=BUCKET, Key=f"users/{USER}/recordings.json",
            Body=json.dumps(RECORDINGS, ensure_ascii=False).encode("utf-8"),
        )
        client.put_object(
            Bucket=BUCKET, Key=f"users/{USER}/r1.json",
            Body=json.dumps(TRANSCRIPT_V1, ensure_ascii=False).encode("utf-8"),
        )
        yield client


@pytest.fixture()
def backend(s3):
    return S3StorageBackend(BUCKET, REGION)


def test_list_recordings(backend):
    # Legacy entries (written before sub-project 2) have no `status` key on
    # disk; list_recordings must inject the 'ready' default so old and new
    # entries look the same to callers.
    recs = backend.list_recordings(USER)
    assert recs == [{**RECORDINGS[0], "status": "ready"}]


def test_list_recordings_injects_default_status_for_legacy_entries(backend):
    assert backend.list_recordings(USER)[0]["status"] == "ready"


def test_list_recordings_preserves_existing_status(backend, s3):
    entry = {**RECORDINGS[0], "id": "r2", "status": "processing"}
    s3.put_object(
        Bucket=BUCKET, Key=f"users/{USER}/recordings.json",
        Body=json.dumps([entry], ensure_ascii=False).encode("utf-8"),
    )
    assert backend.list_recordings(USER)[0]["status"] == "processing"


def test_load_transcript(backend):
    tr = backend.load_transcript(USER, "r1")
    assert tr == TRANSCRIPT_V1


def test_load_transcript_unknown_raises_file_not_found(backend):
    with pytest.raises(FileNotFoundError):
        backend.load_transcript(USER, "nope")


def test_save_transcript_matching_version_writes_and_bumps(backend, s3):
    tr = backend.load_transcript(USER, "r1")
    tr["segments"][0]["text"] = "שלום רב"

    new_version = backend.save_transcript(USER, "r1", tr)

    assert new_version == 2
    stored = json.loads(s3.get_object(Bucket=BUCKET, Key=f"users/{USER}/r1.json")["Body"].read())
    assert stored["version"] == 2
    assert stored["segments"][0]["text"] == "שלום רב"


def test_save_transcript_stale_version_conflicts(backend):
    tr = backend.load_transcript(USER, "r1")
    tr["version"] = 0  # stale on purpose

    with pytest.raises(VersionConflict):
        backend.save_transcript(USER, "r1", tr)


def test_save_transcript_concurrent_modification_conflicts(backend):
    # Two "clients" read the same original document (version 1).
    original = backend.load_transcript(USER, "r1")

    # First client saves successfully, bumping the stored version to 2.
    first_write = dict(original)
    assert backend.save_transcript(USER, "r1", first_write) == 2

    # Second client still holds the original (now-stale) version/ETag and
    # tries to save on top of it -> must be rejected as a conflict.
    with pytest.raises(VersionConflict):
        backend.save_transcript(USER, "r1", dict(original))


def test_save_transcript_ifmatch_rejects_stale_etag_race(backend, s3, monkeypatch):
    # The ONLY guard that can catch this is the real S3 IfMatch conditional.
    # We construct a GetObject->PutObject race where the Python-side version
    # check PASSES (stored version stays 1, matching the body), but the
    # object's ETag changes out-of-band between our read and our write.
    # If `IfMatch=etag` is removed from storage_s3.save_transcript, the write
    # succeeds and no VersionConflict is raised -> this test fails (RED).
    doc = backend.load_transcript(USER, "r1")  # version 1
    assert doc["version"] == 1

    real_get = backend.client.get_object
    state = {"raced": False}

    def racing_get(*args, **kwargs):
        result = real_get(*args, **kwargs)
        if not state["raced"]:
            state["raced"] = True
            # Out-of-band overwrite: keep version == 1 so the Python version
            # check still passes, but different content -> different ETag.
            s3.put_object(
                Bucket=BUCKET, Key=f"users/{USER}/r1.json",
                Body=json.dumps({**TRANSCRIPT_V1, "segments": []},
                                ensure_ascii=False).encode("utf-8"),
            )
        return result

    monkeypatch.setattr(backend.client, "get_object", racing_get)

    with pytest.raises(VersionConflict):
        backend.save_transcript(USER, "r1", doc)


def test_save_transcript_passes_current_etag_as_ifmatch(backend, monkeypatch):
    # Pins the contract that PutObject is called with IfMatch set to exactly
    # the ETag captured by the preceding GetObject. Also fails (RED) if
    # `IfMatch=etag` is dropped, since IfMatch would then be absent/None.
    real_get = backend.client.get_object
    real_put = backend.client.put_object
    captured: dict = {}

    def spy_get(*args, **kwargs):
        result = real_get(*args, **kwargs)
        captured["etag"] = result["ETag"]
        return result

    def spy_put(*args, **kwargs):
        captured["ifmatch"] = kwargs.get("IfMatch")
        return real_put(*args, **kwargs)

    monkeypatch.setattr(backend.client, "get_object", spy_get)
    monkeypatch.setattr(backend.client, "put_object", spy_put)

    doc = backend.load_transcript(USER, "r1")
    backend.save_transcript(USER, "r1", doc)

    assert captured["ifmatch"] is not None
    assert captured["ifmatch"] == captured["etag"]


def test_moto_enforces_ifmatch_precondition(s3):
    # Sanity guard on the test infra itself: verify moto actually enforces
    # S3's conditional IfMatch (rejects a stale ETag). If this ever regresses
    # in a moto upgrade, the race test above would silently stop protecting
    # anything -- this makes that failure loud instead.
    etag_a = s3.put_object(Bucket=BUCKET, Key="cond.json", Body=b"a")["ETag"]
    s3.put_object(Bucket=BUCKET, Key="cond.json", Body=b"b")  # ETag -> etag_b
    with pytest.raises(ClientError) as exc:
        s3.put_object(Bucket=BUCKET, Key="cond.json", Body=b"c", IfMatch=etag_a)
    assert exc.value.response["Error"]["Code"] == "PreconditionFailed"


def test_save_transcript_precondition_failed_maps_to_version_conflict(backend, monkeypatch):
    # Exercise the IfMatch/412 handling path directly: even when the version
    # check in Python passes, a PreconditionFailed from S3 (a true race
    # between our GetObject and PutObject) must surface as VersionConflict.
    def raise_precondition_failed(*args, **kwargs):
        raise ClientError(
            {"Error": {"Code": "PreconditionFailed", "Message": "At least one of the pre-conditions you specified did not hold"},
             "ResponseMetadata": {"HTTPStatusCode": 412}},
            "PutObject",
        )

    monkeypatch.setattr(backend.client, "put_object", raise_precondition_failed)

    tr = backend.load_transcript(USER, "r1")
    with pytest.raises(VersionConflict):
        backend.save_transcript(USER, "r1", tr)


# --- Multi-user scoping ------------------------------------------------

def test_list_recordings_new_user_returns_empty_list(backend):
    # A user with no recordings.json yet (brand-new user) sees an empty
    # list rather than an error.
    assert backend.list_recordings("guest") == []


def test_load_transcript_cross_user_raises_file_not_found(backend):
    # "guest" has no data of their own; owner's rid must not be reachable
    # under guest's namespace.
    with pytest.raises(FileNotFoundError):
        backend.load_transcript("guest", "r1")


def test_save_transcript_cross_user_raises_file_not_found(backend):
    with pytest.raises(FileNotFoundError):
        backend.save_transcript("guest", "r1", {"version": 1})


@pytest.mark.parametrize(
    "bad_user", ["../etc", "a/b", "UPPER", "with space", "a.b", "", "owner\n", "a\nb"])
def test_list_recordings_rejects_unsafe_user_slug(backend, bad_user):
    with pytest.raises(ValueError):
        backend.list_recordings(bad_user)


@pytest.mark.parametrize(
    "bad_rid", ["../etc", "a/b", "UPPER", "with space", "a.b", "", "owner\n", "a\nb"])
def test_load_transcript_rejects_unsafe_rid_slug(backend, bad_rid):
    with pytest.raises(ValueError):
        backend.load_transcript(USER, bad_rid)


def test_load_transcript_rejects_unsafe_user_slug(backend):
    with pytest.raises(ValueError):
        backend.load_transcript("../etc", "r1")


# --- add_or_update_recording / delete_recording / presign_upload -------

def test_add_or_update_recording_appends_new_entry(backend):
    backend.add_or_update_recording(USER, {"id": "r2", "title": "new", "status": "processing"})
    ids = [r["id"] for r in backend.list_recordings(USER)]
    assert ids == ["r1", "r2"]


def test_add_or_update_recording_replaces_existing_entry_by_id(backend):
    backend.add_or_update_recording(USER, {"id": "r1", "title": "updated", "status": "ready"})
    recs = backend.list_recordings(USER)
    assert len(recs) == 1
    assert recs[0]["title"] == "updated"


def test_add_or_update_recording_creates_recordings_json_for_new_user(backend):
    # "guest" has no recordings.json object at all yet (brand-new user).
    backend.add_or_update_recording("guest", {"id": "x1", "title": "t", "status": "processing"})
    assert [r["id"] for r in backend.list_recordings("guest")] == ["x1"]


def test_delete_recording_removes_entry_transcript_audio_and_upload(backend, s3):
    s3.put_object(Bucket=BUCKET, Key=f"audio/{USER}/r1.m4a", Body=b"audio")
    s3.put_object(Bucket=BUCKET, Key=f"users/{USER}/uploads/r1.m4a", Body=b"raw")

    backend.delete_recording(USER, "r1")

    assert backend.list_recordings(USER) == []
    with pytest.raises(ClientError):
        s3.get_object(Bucket=BUCKET, Key=f"users/{USER}/r1.json")
    with pytest.raises(ClientError):
        s3.get_object(Bucket=BUCKET, Key=f"audio/{USER}/r1.m4a")
    with pytest.raises(ClientError):
        s3.get_object(Bucket=BUCKET, Key=f"users/{USER}/uploads/r1.m4a")


def test_delete_recording_missing_files_is_noop(backend):
    # No audio/ or uploads/ objects exist for this recording -- must not raise.
    backend.delete_recording(USER, "r1")
    assert backend.list_recordings(USER) == []


def test_delete_recording_unknown_rid_is_noop(backend):
    backend.delete_recording(USER, "nope")
    assert [r["id"] for r in backend.list_recordings(USER)] == ["r1"]


def test_delete_recording_cross_user_does_not_touch_other_user(backend, s3):
    s3.put_object(Bucket=BUCKET, Key=f"audio/{USER}/r1.m4a", Body=b"audio")

    backend.delete_recording("guest", "r1")

    assert [r["id"] for r in backend.list_recordings(USER)] == ["r1"]
    assert backend.load_transcript(USER, "r1")["version"] == 1
    assert s3.get_object(Bucket=BUCKET, Key=f"audio/{USER}/r1.m4a")["Body"].read() == b"audio"


def test_presign_upload_returns_url_with_correct_key(backend):
    url = backend.presign_upload(USER, "r1", "m4a")
    assert isinstance(url, str)
    assert f"users/{USER}/uploads/r1.m4a" in url


def test_presign_upload_rejects_unsafe_ext(backend):
    with pytest.raises(ValueError):
        backend.presign_upload(USER, "r1", "../etc")


def test_find_upload_returns_none_when_no_upload(backend):
    assert backend.find_upload(USER, "r1") is None


def test_find_upload_returns_ext_of_uploaded_object(backend, s3):
    s3.put_object(Bucket=BUCKET, Key=f"users/{USER}/uploads/r9.opus", Body=b"raw")
    assert backend.find_upload(USER, "r9") == "opus"


def test_find_upload_does_not_match_sibling_prefix(backend, s3):
    s3.put_object(Bucket=BUCKET, Key=f"users/{USER}/uploads/r10.m4a", Body=b"raw")
    # rid "r1" must not match "r10.m4a".
    assert backend.find_upload(USER, "r1") is None


# --- put_job_input ---------------------------------------------------------

def test_put_job_input_writes_json_and_returns_s3_uri(backend, s3):
    job = {"user": USER, "rid": "r9", "audioKey": f"users/{USER}/uploads/r9.m4a",
           "ext": "m4a", "maxHours": 2.0, "dataBucket": BUCKET}
    uri = backend.put_job_input(USER, "r9", job)
    assert uri == f"s3://{BUCKET}/users/{USER}/uploads/r9.job.json"
    obj = s3.get_object(Bucket=BUCKET, Key=f"users/{USER}/uploads/r9.job.json")
    assert json.loads(obj["Body"].read()) == job


def test_find_upload_skips_job_input_sidecar(backend, s3):
    # "job.json" sorts alphabetically before every allowed audio extension
    # (m4a/mp3/ogg/opus/wav), so find_upload must specifically skip it --
    # otherwise a job-input sidecar written alongside a real upload would
    # shadow the real extension.
    s3.put_object(Bucket=BUCKET, Key=f"users/{USER}/uploads/r9.m4a", Body=b"raw")
    s3.put_object(Bucket=BUCKET, Key=f"users/{USER}/uploads/r9.job.json", Body=b"{}")
    assert backend.find_upload(USER, "r9") == "m4a"


def test_find_upload_returns_none_when_only_job_input_sidecar_exists(backend, s3):
    s3.put_object(Bucket=BUCKET, Key=f"users/{USER}/uploads/r9.job.json", Body=b"{}")
    assert backend.find_upload(USER, "r9") is None
