import json

import pytest
from fastapi.testclient import TestClient

import storage
from app import app

USER = "owner"


def _seed(tmp_path, user=USER):
    user_dir = tmp_path / "users" / user
    user_dir.mkdir(parents=True)
    (user_dir / "recordings.json").write_text(json.dumps(
        [{"id": "r1", "title": "בדיקה", "durationSec": 10, "audioUrl": "/audio/r1.m4a"}]))
    (user_dir / "r1.json").write_text(json.dumps({
        "version": 1, "speakers": {"SPEAKER_00": "דובר 1"},
        "segments": [{"id": "a", "start": 0, "end": 2, "speaker": "SPEAKER_00",
                      "text": "שלום", "confidence": 1.0}]}))
    return user_dir


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    _seed(tmp_path, USER)
    return TestClient(app, headers={"x-tamlil-user": USER})


def test_list_recordings(client):
    r = client.get("/api/recordings")
    assert r.status_code == 200 and r.json()[0]["id"] == "r1"


def test_get_transcript(client):
    r = client.get("/api/recordings/r1/transcript")
    assert r.status_code == 200 and r.json()["version"] == 1


def test_put_bumps_version(client):
    t = client.get("/api/recordings/r1/transcript").json()
    t["segments"][0]["text"] = "שלום רב"
    r = client.put("/api/recordings/r1/transcript", json=t)
    assert r.status_code == 200 and r.json()["version"] == 2
    assert client.get("/api/recordings/r1/transcript").json()["segments"][0]["text"] == "שלום רב"


def test_put_stale_version_conflicts(client):
    t = client.get("/api/recordings/r1/transcript").json()
    client.put("/api/recordings/r1/transcript", json=t)
    r = client.put("/api/recordings/r1/transcript", json=t)  # same version again
    assert r.status_code == 409


def test_unknown_recording_404(client):
    assert client.get("/api/recordings/nope/transcript").status_code == 404


def test_put_unknown_recording_404(client):
    r = client.put("/api/recordings/nope/transcript", json={"version": 1, "segments": []})
    assert r.status_code == 404


def test_export_docx(client):
    r = client.post("/api/recordings/r1/export",
                    json={"format": "docx", "includeTimestamps": True, "includeSpeakers": True})
    assert r.status_code == 200
    assert r.content[:2] == b"PK"
    assert "attachment" in r.headers["content-disposition"]


def test_export_pdf(client):
    r = client.post("/api/recordings/r1/export",
                    json={"format": "pdf", "includeTimestamps": False, "includeSpeakers": True})
    assert r.status_code == 200 and r.content[:5] == b"%PDF-"


def test_export_bad_format_422(client):
    r = client.post("/api/recordings/r1/export", json={"format": "xlsx"})
    assert r.status_code == 422


# --- Identity / multi-user scoping --------------------------------------

def test_me_returns_header_user(client):
    r = client.get("/api/me")
    assert r.status_code == 200 and r.json() == {"user": USER}


def test_me_defaults_to_local_without_header(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    anon_client = TestClient(app)
    r = anon_client.get("/api/me")
    assert r.status_code == 200 and r.json() == {"user": "local"}


def test_local_user_sees_own_data_without_header(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    _seed(tmp_path, "local")
    anon_client = TestClient(app)
    r = anon_client.get("/api/recordings")
    assert r.status_code == 200 and r.json()[0]["id"] == "r1"


def test_new_user_sees_empty_recordings_list(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    _seed(tmp_path, USER)
    new_user_client = TestClient(app, headers={"x-tamlil-user": "brandnew"})
    r = new_user_client.get("/api/recordings")
    assert r.status_code == 200 and r.json() == []


def test_cross_user_cannot_read_others_transcript(client):
    other_client = TestClient(app, headers={"x-tamlil-user": "guest"})
    r = other_client.get("/api/recordings/r1/transcript")
    assert r.status_code == 404


def test_bad_user_header_slug_400(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    bad_client = TestClient(app, headers={"x-tamlil-user": "../etc"})
    r = bad_client.get("/api/recordings")
    assert r.status_code == 400


def test_bad_rid_slug_400(client):
    r = client.get("/api/recordings/../etc/transcript")
    assert r.status_code in (400, 404)


def test_bad_rid_slug_with_uppercase_400(client):
    r = client.get("/api/recordings/UPPER/transcript")
    assert r.status_code == 400
