"""Convert whisper.cpp stdout + pyannote diarization JSON into transcript.json fixtures."""
import json
import re
import shutil
import uuid
from collections import defaultdict
from pathlib import Path

SEG_RE = re.compile(
    r"\[(\d{2}):(\d{2}):(\d{2})\.(\d{3}) --> (\d{2}):(\d{2}):(\d{2})\.(\d{3})\]\s*(.*)"
)
CTRL_RE = re.compile("[‎‏‪-‮⁦-⁩]")


def parse_whisper(text: str) -> list[dict]:
    segs = []
    for line in text.splitlines():
        m = SEG_RE.match(line.strip())
        if not m:
            continue
        h1, m1, s1, ms1, h2, m2, s2, ms2, txt = m.groups()
        txt = CTRL_RE.sub("", txt).strip()
        if not txt:
            continue
        segs.append({
            "start": int(h1) * 3600 + int(m1) * 60 + int(s1) + int(ms1) / 1000,
            "end": int(h2) * 3600 + int(m2) * 60 + int(s2) + int(ms2) / 1000,
            "text": txt,
        })
    return segs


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


# Sample fixtures. The repo ships with NO audio and NO raw transcripts —
# supply your own under fixtures/audio/<rid>.m4a and fixtures/raw/ (see the
# README, "Bring your own audio"). Titles are placeholders; edit
# this list to match whatever you put in fixtures/.
FIXTURES = [
    ("rec1", "whisper1.txt", "audio1_diar.json", "הקלטה 1 — דוגמה"),
    ("rec2", "whisper2.txt", "audio2_diar.json", "הקלטה 2 — דוגמה"),
    ("rec3", "whisper3.txt", "audio3_diar.json", "הקלטה 3 — דוגמה"),
]


def main():
    root = Path(__file__).resolve().parent.parent
    raw = root / "fixtures" / "raw"
    # Local dev runs as the 'local' user, so the backend reads transcripts from
    # data/users/local/ (matching the deployed users/<user>/ layout). Audio is
    # served by vite from public/audio, so audioUrl stays /audio/<rid>.m4a
    # locally (no edge audio-isolation check off-cloud).
    data = Path(__file__).parent / "data" / "users" / "local"
    data.mkdir(parents=True, exist_ok=True)
    pub_audio = root / "frontend" / "public" / "audio"
    pub_audio.mkdir(parents=True, exist_ok=True)

    metas = []
    for rid, wfile, dfile, title in FIXTURES:
        wsegs = parse_whisper((raw / wfile).read_text())
        dsegs = json.loads((raw / dfile).read_text())
        segments, speakers = assign_speakers(wsegs, dsegs)
        (data / f"{rid}.json").write_text(json.dumps(
            {"version": 1, "speakers": speakers, "segments": segments}, ensure_ascii=False))
        shutil.copy(root / "fixtures" / "audio" / f"{rid}.m4a", pub_audio / f"{rid}.m4a")
        metas.append({"id": rid, "title": title,
                      "durationSec": round(segments[-1]["end"]),
                      "audioUrl": f"/audio/{rid}.m4a"})
    (data / "recordings.json").write_text(json.dumps(metas, ensure_ascii=False))
    print(f"wrote {len(metas)} recordings to {data}")


if __name__ == "__main__":
    main()
