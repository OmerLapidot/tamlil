"""merge.assign_speakers must be a VERBATIM copy of
server/convert_fixtures.py::assign_speakers (the brief's requirement, so
uploaded transcripts merge speakers identically to the seeded fixtures).
This file checks that literally (source-equality) as well as behaviorally
(same output on the same input), plus the transcript-builder schema."""
import importlib.util
import inspect
import math
from pathlib import Path

import pytest

from merge import assign_speakers, build_transcript, logprob_to_confidence

SERVER_CONVERT_FIXTURES = Path(__file__).resolve().parents[2] / "server" / "convert_fixtures.py"

SAMPLE_WSEGS = [
    {"start": 0.0, "end": 2.0, "text": "א"},
    {"start": 2.0, "end": 4.0, "text": "ב"},
    {"start": 4.0, "end": 6.0, "text": "ג"},
]
SAMPLE_DSEGS = [
    {"start": 0.0, "end": 2.1, "speaker": "SPEAKER_00"},
    {"start": 2.1, "end": 6.0, "speaker": "SPEAKER_01"},
    {"start": 3.9, "end": 3.95, "speaker": "SPEAKER_07"},  # 0.05s noise cluster
]


def _load_server_convert_fixtures():
    """Load server/convert_fixtures.py by file path (not via sys.path
    import) so this test doesn't depend on server/ being importable as a
    package, and doesn't need any of server's runtime dependencies
    installed (the module only uses the stdlib)."""
    spec = importlib.util.spec_from_file_location("server_convert_fixtures", SERVER_CONVERT_FIXTURES)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_assign_speakers_source_is_byte_identical_to_server():
    server_module = _load_server_convert_fixtures()
    worker_src = inspect.getsource(assign_speakers)
    server_src = inspect.getsource(server_module.assign_speakers)
    assert worker_src == server_src, (
        "worker/merge.py:assign_speakers has drifted from "
        "server/convert_fixtures.py:assign_speakers -- it must stay a "
        "verbatim copy so uploaded and seeded transcripts merge speakers "
        "identically."
    )


def test_assign_speakers_matches_server_behavior_on_same_input():
    server_module = _load_server_convert_fixtures()
    w_segments, w_speakers = assign_speakers(SAMPLE_WSEGS, SAMPLE_DSEGS)
    s_segments, s_speakers = server_module.assign_speakers(SAMPLE_WSEGS, SAMPLE_DSEGS)

    def strip_id(segs):
        return [{k: v for k, v in s.items() if k != "id"} for s in segs]

    assert strip_id(w_segments) == strip_id(s_segments)
    assert w_speakers == s_speakers


def test_assign_speakers_by_overlap_and_noise_filter():
    # Mirrors server/tests/test_convert.py's case directly against the
    # worker's copy.
    segments, speakers = assign_speakers(SAMPLE_WSEGS, SAMPLE_DSEGS)
    assert [s["speaker"] for s in segments] == ["SPEAKER_00", "SPEAKER_01", "SPEAKER_01"]
    assert "SPEAKER_07" not in speakers  # below the 2% noise-filter threshold
    assert speakers == {"SPEAKER_01": "דובר 1", "SPEAKER_00": "דובר 2"}
    assert all(s["id"] and s["confidence"] == 1.0 for s in segments)


def test_logprob_to_confidence_converts_and_clamps():
    assert logprob_to_confidence(None) == 1.0
    assert logprob_to_confidence(0.0) == pytest.approx(1.0)
    assert logprob_to_confidence(-0.1) == pytest.approx(math.exp(-0.1))
    assert 0.0 <= logprob_to_confidence(-100.0) <= 1.0
    assert 0.0 <= logprob_to_confidence(5.0) <= 1.0  # clamps a nonsensical positive logprob


def test_build_transcript_matches_app_schema():
    whisper_segments = [
        {"start": 0.0, "end": 2.0, "text": " שלום ", "avg_logprob": -0.05},
        {"start": 2.0, "end": 4.0, "text": "מה שלומך", "avg_logprob": None},
    ]
    diar_segments = [
        {"start": 0.0, "end": 2.1, "speaker": "SPEAKER_00"},
        {"start": 2.1, "end": 4.0, "speaker": "SPEAKER_01"},
    ]
    tr = build_transcript(whisper_segments, diar_segments)

    assert tr["version"] == 1
    assert isinstance(tr["speakers"], dict)
    assert all(v.startswith("דובר ") for v in tr["speakers"].values())
    assert len(tr["segments"]) == 2

    for seg in tr["segments"]:
        assert set(seg) == {"id", "start", "end", "speaker", "text", "confidence"}
        assert isinstance(seg["id"], str) and seg["id"]
        assert seg["speaker"] in tr["speakers"]

    seg0, seg1 = tr["segments"]
    assert seg0["text"] == "שלום"  # whitespace stripped
    assert seg0["confidence"] == pytest.approx(math.exp(-0.05))
    assert seg1["confidence"] == 1.0  # avg_logprob unavailable -> fallback


def test_build_transcript_empty_diarization_falls_back_to_default_speaker():
    whisper_segments = [{"start": 0.0, "end": 1.0, "text": "שלום", "avg_logprob": -0.2}]
    tr = build_transcript(whisper_segments, [])
    assert tr["segments"][0]["speaker"] == "SPEAKER_00"
    assert tr["speakers"] == {}
