"""Speaker-merge logic shared with server/convert_fixtures.py, plus a
builder that turns a faster-whisper transcription + a pyannote diarization
into the app's transcript.json schema.

`assign_speakers` below is copied VERBATIM from
server/convert_fixtures.py::assign_speakers (do not diverge -- the whole
point is that uploaded transcripts merge speakers identically to the
seeded fixtures). See that module for the whisper.cpp-stdout parser this
worker does NOT need (faster-whisper gives structured segments directly).
"""
import math
import uuid
from collections import defaultdict


def assign_speakers(wsegs: list[dict], dsegs: list[dict], min_share: float = 0.02):
    tot = defaultdict(float)
    for d in dsegs:
        tot[d["speaker"]] += d["end"] - d["start"]
    total = sum(tot.values()) or 1.0
    kept = {sp for sp, t in tot.items() if t / total >= min_share}
    dsegs = [d for d in dsegs if d["speaker"] in kept]

    segments = []
    prev = None
    for w in wsegs:
        best, best_ov = None, 0.0
        for d in dsegs:
            ov = min(w["end"], d["end"]) - max(w["start"], d["start"])
            if ov > best_ov:
                best, best_ov = d["speaker"], ov
        speaker = best or prev or (sorted(kept, key=lambda sp: -tot[sp])[0] if kept else "SPEAKER_00")
        prev = speaker
        segments.append({
            "id": uuid.uuid4().hex[:8],
            "start": round(w["start"], 2),
            "end": round(w["end"], 2),
            "speaker": speaker,
            "text": w["text"],
            "confidence": 1.0,
        })
    speakers = {sp: f"דובר {i + 1}" for i, sp in enumerate(sorted(kept, key=lambda sp: -tot[sp]))}
    return segments, speakers


def logprob_to_confidence(avg_logprob: float | None) -> float:
    """faster-whisper segments carry `avg_logprob` (mean log-probability of
    the tokens in the segment, typically in roughly (-1, 0]). Convert to a
    0..1 confidence via exp(); fall back to 1.0 when unavailable (matches
    the fixture pipeline's hardcoded 1.0, which has no real confidence
    signal from whisper.cpp's plain-text stdout)."""
    if avg_logprob is None:
        return 1.0
    try:
        return max(0.0, min(1.0, math.exp(avg_logprob)))
    except OverflowError:
        return 1.0


def build_transcript(whisper_segments: list[dict], diar_segments: list[dict]) -> dict:
    """Turn faster-whisper segments + pyannote diarization segments into the
    app's transcript.json schema: {version, speakers, segments}.

    `whisper_segments`: list of {start, end, text, avg_logprob}.
    `diar_segments`: list of {start, end, speaker}.

    Reuses `assign_speakers` verbatim for the actual merge (so the
    speaker-turn assignment and the <2% noise filter are byte-for-byte the
    same as the seeded fixtures), then overwrites each output segment's
    placeholder `confidence: 1.0` with the real value derived from that
    whisper segment's avg_logprob. This is safe because assign_speakers
    emits exactly one output segment per input wseg, in the same order.
    """
    wsegs = [
        {"start": s["start"], "end": s["end"], "text": s["text"].strip()}
        for s in whisper_segments
    ]
    segments, speakers = assign_speakers(wsegs, diar_segments)

    confidences = [logprob_to_confidence(s.get("avg_logprob")) for s in whisper_segments]
    for seg, conf in zip(segments, confidences):
        seg["confidence"] = conf

    return {"version": 1, "speakers": speakers, "segments": segments}
