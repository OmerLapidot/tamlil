from convert_fixtures import assign_speakers, parse_whisper

SAMPLE = """[00:00:00.000 --> 00:00:02.900]   שלום וברכה
[00:00:03.100 --> 00:00:05.000]   מה שלומך היום
"""


def test_parse_whisper_extracts_times_and_text():
    segs = parse_whisper(SAMPLE)
    assert len(segs) == 2
    assert segs[0]["start"] == 0.0 and segs[0]["end"] == 2.9
    assert segs[0]["text"] == "שלום וברכה"


def test_parse_whisper_strips_bidi_control_chars():
    segs = parse_whisper("[00:00:00.000 --> 00:00:01.000]  ‫שלום‬\n")
    assert segs[0]["text"] == "שלום"


def test_assign_speakers_by_overlap_and_noise_filter():
    wsegs = [
        {"start": 0.0, "end": 2.0, "text": "א"},
        {"start": 2.0, "end": 4.0, "text": "ב"},
        {"start": 4.0, "end": 6.0, "text": "ג"},
    ]
    dsegs = [
        {"start": 0.0, "end": 2.1, "speaker": "SPEAKER_00"},
        {"start": 2.1, "end": 6.0, "speaker": "SPEAKER_01"},
        {"start": 3.9, "end": 3.95, "speaker": "SPEAKER_07"},  # 0.05s noise cluster
    ]
    segments, speakers = assign_speakers(wsegs, dsegs)
    assert [s["speaker"] for s in segments] == ["SPEAKER_00", "SPEAKER_01", "SPEAKER_01"]
    assert "SPEAKER_07" not in speakers
    # labels ordered by speaking time: SPEAKER_01 spoke longer
    assert speakers == {"SPEAKER_01": "דובר 1", "SPEAKER_00": "דובר 2"}
    assert all(s["id"] and s["confidence"] == 1.0 for s in segments)
