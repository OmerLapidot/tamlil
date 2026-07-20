import json

import pytest

import storage

USER = "owner"

RECORDINGS = [{"id": "r1", "title": "בדיקה", "durationSec": 10, "audioUrl": "/audio/r1.m4a"}]
TRANSCRIPT_V1 = {
    "version": 1,
    "speakers": {"SPEAKER_00": "דובר 1"},
    "segments": [{"id": "a", "start": 0, "end": 2, "speaker": "SPEAKER_00",
                  "text": "שלום", "confidence": 1.0}],
}


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    user_dir = tmp_path / "users" / USER
    user_dir.mkdir(parents=True)
    (user_dir / "recordings.json").write_text(json.dumps(RECORDINGS, ensure_ascii=False))
    (user_dir / "r1.json").write_text(json.dumps(TRANSCRIPT_V1, ensure_ascii=False))
    return tmp_path


def test_list_recordings(data_dir):
    # Legacy entries (written before sub-project 2) have no `status` key on
    # disk; list_recordings must inject the 'ready' default so old and new
    # entries look the same to callers.
    assert storage.list_recordings(USER) == [{**RECORDINGS[0], "status": "ready"}]


def test_list_recordings_injects_default_status_for_legacy_entries(data_dir):
    recs = storage.list_recordings(USER)
    assert recs[0]["status"] == "ready"


def test_list_recordings_preserves_existing_status(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    user_dir = tmp_path / "users" / USER
    user_dir.mkdir(parents=True)
    entry = {**RECORDINGS[0], "id": "r2", "status": "processing"}
    (user_dir / "recordings.json").write_text(json.dumps([entry], ensure_ascii=False))
    assert storage.list_recordings(USER)[0]["status"] == "processing"


def test_list_recordings_missing_user_returns_empty_list(data_dir):
    assert storage.list_recordings("brandnew") == []


def test_load_transcript(data_dir):
    assert storage.load_transcript(USER, "r1") == TRANSCRIPT_V1


def test_load_transcript_unknown_rid_raises_file_not_found(data_dir):
    with pytest.raises(FileNotFoundError):
        storage.load_transcript(USER, "nope")


def test_load_transcript_cross_user_raises_file_not_found(data_dir):
    with pytest.raises(FileNotFoundError):
        storage.load_transcript("guest", "r1")


def test_save_transcript_matching_version_writes_and_bumps(data_dir):
    tr = storage.load_transcript(USER, "r1")
    tr["segments"][0]["text"] = "שלום רב"
    new_version = storage.save_transcript(USER, "r1", tr)
    assert new_version == 2
    assert storage.load_transcript(USER, "r1")["version"] == 2


def test_save_transcript_stale_version_conflicts(data_dir):
    tr = storage.load_transcript(USER, "r1")
    tr["version"] = 0
    with pytest.raises(storage.VersionConflict):
        storage.save_transcript(USER, "r1", tr)


def test_save_transcript_cross_user_raises_file_not_found(data_dir):
    with pytest.raises(FileNotFoundError):
        storage.save_transcript("guest", "r1", {"version": 1})


@pytest.mark.parametrize(
    "bad_user", ["../etc", "a/b", "UPPER", "with space", "a.b", "", "owner\n", "a\nb"])
def test_list_recordings_rejects_unsafe_user_slug(data_dir, bad_user):
    with pytest.raises(ValueError):
        storage.list_recordings(bad_user)


@pytest.mark.parametrize(
    "bad_rid", ["../etc", "a/b", "UPPER", "with space", "a.b", "", "owner\n", "a\nb"])
def test_load_transcript_rejects_unsafe_rid_slug(data_dir, bad_rid):
    with pytest.raises(ValueError):
        storage.load_transcript(USER, bad_rid)


def test_load_transcript_rejects_unsafe_user_slug(data_dir):
    with pytest.raises(ValueError):
        storage.load_transcript("../etc", "r1")


def test_path_traversal_does_not_escape_data_dir(data_dir):
    # Even if validation were bypassed, prove the intent: a rid of "../x"
    # must never resolve outside DATA_DIR/users/<user>/. Guarded by ValueError
    # well before any filesystem access happens.
    outside = data_dir.parent / "escaped.json"
    with pytest.raises(ValueError):
        storage.load_transcript(USER, "../../escaped")
    assert not outside.exists()


# --- add_or_update_recording / delete_recording / presign_upload -------

def test_add_or_update_recording_appends_new_entry(data_dir):
    storage.add_or_update_recording(USER, {"id": "r2", "title": "new", "status": "processing"})
    ids = [r["id"] for r in storage.list_recordings(USER)]
    assert ids == ["r1", "r2"]


def test_add_or_update_recording_replaces_existing_entry_by_id(data_dir):
    storage.add_or_update_recording(USER, {"id": "r1", "title": "updated", "status": "ready"})
    recs = storage.list_recordings(USER)
    assert len(recs) == 1
    assert recs[0]["title"] == "updated"


def test_add_or_update_recording_creates_recordings_json_for_new_user(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    storage.add_or_update_recording("brandnew", {"id": "x1", "title": "t", "status": "processing"})
    assert [r["id"] for r in storage.list_recordings("brandnew")] == ["x1"]


def test_delete_recording_removes_entry_transcript_and_files(data_dir):
    audio_dir = data_dir / "audio" / USER
    audio_dir.mkdir(parents=True)
    (audio_dir / "r1.m4a").write_bytes(b"audio")
    uploads_dir = data_dir / "users" / USER / "uploads"
    uploads_dir.mkdir(parents=True)
    (uploads_dir / "r1.m4a").write_bytes(b"raw")

    storage.delete_recording(USER, "r1")

    assert storage.list_recordings(USER) == []
    assert not (data_dir / "users" / USER / "r1.json").exists()
    assert not (audio_dir / "r1.m4a").exists()
    assert not (uploads_dir / "r1.m4a").exists()


def test_delete_recording_missing_files_is_noop(data_dir):
    # No audio/ or uploads/ dirs exist for this recording -- must not raise.
    storage.delete_recording(USER, "r1")
    assert storage.list_recordings(USER) == []


def test_delete_recording_unknown_rid_is_noop(data_dir):
    storage.delete_recording(USER, "nope")
    assert [r["id"] for r in storage.list_recordings(USER)] == ["r1"]


def test_delete_recording_cross_user_does_not_touch_other_user(data_dir):
    storage.delete_recording("guest", "r1")
    assert [r["id"] for r in storage.list_recordings(USER)] == ["r1"]
    assert storage.load_transcript(USER, "r1")["version"] == 1


def test_presign_upload_returns_none_locally(data_dir):
    assert storage.presign_upload(USER, "r1", "m4a") is None


def test_find_upload_returns_none_when_no_upload(data_dir):
    assert storage.find_upload(USER, "r1") is None


def test_find_upload_returns_ext_of_uploaded_object(data_dir):
    uploads = data_dir / "users" / USER / "uploads"
    uploads.mkdir(parents=True)
    (uploads / "r9.opus").write_bytes(b"raw")
    assert storage.find_upload(USER, "r9") == "opus"


def test_find_upload_does_not_match_sibling_prefix(data_dir):
    uploads = data_dir / "users" / USER / "uploads"
    uploads.mkdir(parents=True)
    (uploads / "r10.m4a").write_bytes(b"raw")
    # rid "r1" must not match "r10.m4a".
    assert storage.find_upload(USER, "r1") is None


# --- put_job_input -----------------------------------------------------

def test_put_job_input_writes_json_alongside_upload(data_dir):
    job = {"user": USER, "rid": "r9", "audioKey": f"users/{USER}/uploads/r9.m4a",
           "ext": "m4a", "maxHours": 2.0, "dataBucket": "n/a"}
    uri = storage.put_job_input(USER, "r9", job)
    path = data_dir / "users" / USER / "uploads" / "r9.job.json"
    assert uri == f"file://{path}"
    assert json.loads(path.read_text()) == job


def test_find_upload_skips_job_input_sidecar(data_dir):
    uploads = data_dir / "users" / USER / "uploads"
    uploads.mkdir(parents=True)
    (uploads / "r9.m4a").write_bytes(b"raw")
    (uploads / "r9.job.json").write_text("{}")
    assert storage.find_upload(USER, "r9") == "m4a"
