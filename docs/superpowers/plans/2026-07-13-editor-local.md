# Tamlil Editor + Local Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The full Tamlil transcript-validation editor (synced audio player, click-to-seek, in-place editing, speaker ops, DOCX/PDF export) running locally against your own Hebrew transcripts.

**Architecture:** React SPA (Vite) talking to a local FastAPI server over `/api`. Audio is served as static files by the Vite dev server (mirrors production where audio comes from presigned S3 URLs, not the API). Transcripts live as versioned JSON files on disk; exports are generated server-side with python-docx and WeasyPrint. This is Plan 1 of 3 (Plan 2: GPU worker container; Plan 3: AWS infra).

**Tech Stack:** React 18 + TypeScript + Vite + zustand + vitest; Python 3.12 (uv) + FastAPI + pytest; python-docx, WeasyPrint; Playwright for e2e.

## Global Constraints

- Python 3.12 managed by `uv` (repo has `server/pyproject.toml`; run everything via `uv run` inside `server/`). System Python is 3.14 — never use it.
- Node 20+; frontend lives in `frontend/`, all npm commands run there.
- Entire UI is RTL Hebrew: `<html dir="rtl" lang="he">`; UI strings in Hebrew.
- `transcript.json` schema (from spec): `{version: number, speakers: Record<string,string>, segments: [{id, start, end, speaker, text, confidence}]}`. Times in float seconds. `speaker` is a raw key into `speakers`.
- Every transcript PUT carries `version`; server rejects stale versions with HTTP 409.
- DOCX rule (from spec + hebrew-document-generator skill): paragraph-level `<w:bidi/>`, per-script run splitting, `<w:rtl/>` ONLY on Hebrew runs, `w:cs` font + `w:szCs` on every run. NEVER apply python-bidi `get_display()` to DOCX text.
- Fixture audio (`fixtures/audio/`, `frontend/public/audio/`) and raw transcripts (`fixtures/raw/`, `server/data/`) are gitignored — sensitive legal content, never committed.
- Commit after every task with a conventional message.

## File Structure

```
frontend/
  index.html, vite.config.ts, package.json, tsconfig.json
  src/main.tsx            # mount + RTL shell
  src/App.tsx             # route: list ↔ editor
  src/styles.css          # all styling (plain CSS)
  src/types.ts            # Transcript/Segment/RecordingMeta
  src/lib/time.ts         # fmtTime, activeSegmentIndex (binary search)
  src/api/client.ts       # fetch wrappers
  src/state/store.ts      # zustand editor store (all mutations)
  src/components/RecordingList.tsx
  src/components/EditorScreen.tsx   # layout + autosave loop
  src/components/Player.tsx
  src/components/TranscriptView.tsx
  src/components/SegmentRow.tsx
  src/components/SpeakerLegend.tsx
  src/components/ExportDialog.tsx
  src/lib/time.test.ts, src/state/store.test.ts
frontend/public/audio/    # rec1.m4a, rec2.m4a, rec3.m4a (copied, gitignored)
server/
  pyproject.toml
  app.py                  # FastAPI routes
  storage.py              # disk-backed transcript store w/ versioning
  convert_fixtures.py     # fixtures/raw → server/data + public/audio
  export/rtl.py           # script-splitting + RTL run helpers
  export/docx_export.py
  export/pdf_export.py
  tests/test_convert.py, tests/test_api.py, tests/test_docx_export.py, tests/test_pdf_export.py
server/data/              # recordings.json + {rid}.json (generated, gitignored)
e2e/
  playwright.config.ts, editor.spec.ts, package.json
```

---

### Task 1: Scaffold frontend and server projects

**Files:**
- Create: `frontend/` (Vite scaffold), `frontend/src/types.ts`, `frontend/src/styles.css`, `server/pyproject.toml`, `server/app.py` (health route only)
- Modify: `frontend/index.html`, `frontend/vite.config.ts`

**Interfaces:**
- Produces: `Transcript`, `Segment`, `RecordingMeta` types (exact shapes below) used by every frontend task; dev servers on :5173 (Vite, proxying `/api` → :8500) and :8500 (FastAPI).

- [ ] **Step 1: Scaffold Vite app**

```bash
cd ~/tamlil && npm create vite@latest frontend -- --template react-ts
cd frontend && npm install && npm install zustand && npm install -D vitest @testing-library/react jsdom
```

- [ ] **Step 2: RTL shell + proxy.** Replace `frontend/index.html` body/html tags and add proxy:

```html
<!doctype html>
<html lang="he" dir="rtl">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <title>תמליל</title>
  </head>
  <body>
    <div id="root"></div>
    <script type="module" src="/src/main.tsx"></script>
  </body>
</html>
```

`frontend/vite.config.ts`:

```ts
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': 'http://localhost:8500' } },
  test: { environment: 'jsdom' },
})
```

Add to `frontend/package.json` scripts: `"test": "vitest run"`.

- [ ] **Step 3: Types.** `frontend/src/types.ts`:

```ts
export interface Segment {
  id: string
  start: number
  end: number
  speaker: string
  text: string
  confidence: number
}

export interface Transcript {
  version: number
  speakers: Record<string, string>
  segments: Segment[]
}

export interface RecordingMeta {
  id: string
  title: string
  durationSec: number
  audioUrl: string
}
```

- [ ] **Step 4: Base styles.** `frontend/src/styles.css` (imported from `main.tsx`; delete Vite's default css imports/files):

```css
:root { font-family: system-ui, 'Segoe UI', sans-serif; color-scheme: light dark; }
* { box-sizing: border-box; }
body { margin: 0; }
.app { max-width: 860px; margin: 0 auto; padding: 0 16px; }
.player-bar { position: sticky; top: 0; z-index: 10; background: Canvas;
  border-bottom: 1px solid color-mix(in srgb, CanvasText 15%, transparent);
  padding: 10px 0; display: flex; align-items: center; gap: 10px; }
.player-bar .time { font-variant-numeric: tabular-nums; min-width: 110px; }
.seg-row { display: flex; gap: 10px; padding: 6px 4px; border-radius: 8px; align-items: baseline; }
.seg-row.active { background: color-mix(in srgb, Highlight 18%, transparent); }
.ts-btn { border: none; background: none; cursor: pointer; font-variant-numeric: tabular-nums;
  color: color-mix(in srgb, CanvasText 55%, transparent); padding: 0; }
.chip { border-radius: 999px; padding: 1px 10px; font-size: 12px; cursor: pointer; border: none; color: #fff; }
.seg-text { flex: 1; outline: none; line-height: 1.7; }
.seg-text.low-conf { text-decoration: underline wavy #d97706 1.5px; text-underline-offset: 4px; }
.seg-text:focus { background: color-mix(in srgb, Highlight 10%, transparent); border-radius: 4px; }
.legend { display: flex; gap: 8px; flex-wrap: wrap; padding: 10px 0; }
.save-state { font-size: 12px; color: color-mix(in srgb, CanvasText 55%, transparent); }
.conflict-banner { background: #b91c1c; color: #fff; padding: 8px 12px; border-radius: 8px;
  display: flex; justify-content: space-between; align-items: center; }
.rec-card { display: block; width: 100%; text-align: start; padding: 14px; margin: 10px 0;
  border: 1px solid color-mix(in srgb, CanvasText 20%, transparent); border-radius: 10px;
  background: none; cursor: pointer; font-size: 16px; }
dialog { border: none; border-radius: 12px; padding: 20px; min-width: 320px; direction: rtl; }
dialog::backdrop { background: rgb(0 0 0 / 40%); }
```

- [ ] **Step 5: Server scaffold.** `server/pyproject.toml`:

```toml
[project]
name = "tamlil-server"
version = "0.1.0"
requires-python = ">=3.12,<3.13"
dependencies = [
  "fastapi>=0.115",
  "uvicorn>=0.30",
  "python-docx>=1.2",
  "weasyprint>=62",
]

[dependency-groups]
dev = ["pytest>=8", "httpx>=0.27"]
```

`server/app.py`:

```python
from fastapi import FastAPI

app = FastAPI()


@app.get("/api/health")
def health():
    return {"ok": True}
```

- [ ] **Step 6: Verify both run.**

```bash
brew install pango   # WeasyPrint system dep (skip if installed)
cd ~/tamlil/server && uv sync && (uv run uvicorn app:app --port 8500 &) && sleep 2 \
  && curl -s localhost:8500/api/health && kill %1
cd ~/tamlil/frontend && npm run build
```

Expected: `{"ok":true}` and a successful Vite build.

- [ ] **Step 7: Commit** — `git add -A && git commit -m "feat: scaffold frontend and server"`

---

### Task 2: Fixture conversion script

**Files:**
- Create: `server/convert_fixtures.py`, `server/tests/test_convert.py`

**Interfaces:**
- Consumes: `fixtures/raw/whisper{1,2,3}.txt` (whisper.cpp stdout: `[HH:MM:SS.mmm --> HH:MM:SS.mmm]  text` lines), `fixtures/raw/audio{1,2,3}_diar.json` (`[{start, end, speaker}]`), `fixtures/audio/rec{1,2,3}.m4a`.
- Produces: `server/data/recordings.json` (list of `RecordingMeta`), `server/data/rec{1,2,3}.json` (Transcript schema, `version: 1`), audio copied to `frontend/public/audio/`. Also exports functions `parse_whisper(text) -> list[dict]`, `assign_speakers(wsegs, dsegs, min_share=0.02) -> (segments, speakers)` reused by tests and (in Plan 2) the worker.

- [ ] **Step 1: Write failing tests.** `server/tests/test_convert.py`:

```python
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
```

- [ ] **Step 2: Run to verify failure** — `cd server && uv run pytest tests/test_convert.py -v` → FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement.** `server/convert_fixtures.py`:

```python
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


FIXTURES = [
    ("rec1", "whisper1.txt", "audio1_diar.json", "הקלטה 1 — דוגמה"),
    ("rec2", "whisper2.txt", "audio2_diar.json", "הקלטה 2 — דוגמה"),
    ("rec3", "whisper3.txt", "audio3_diar.json", "הקלטה 3 — דוגמה"),
]


def main():
    root = Path(__file__).resolve().parent.parent
    raw, data = root / "fixtures" / "raw", Path(__file__).parent / "data"
    data.mkdir(exist_ok=True)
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
```

- [ ] **Step 4: Run tests** — `uv run pytest tests/test_convert.py -v` → 3 PASS.

- [ ] **Step 5: Run the conversion** — `uv run python convert_fixtures.py` → `wrote 3 recordings`. Spot-check: `uv run python -c "import json; t=json.load(open('data/rec1.json')); print(len(t['segments']), t['speakers'])"` → ~357 segments, 3 speakers.

- [ ] **Step 6: Commit** — `git commit -am "feat: fixture conversion to transcript.json"`

---

### Task 3: Local API server (transcripts with versioning)

**Files:**
- Create: `server/storage.py`, `server/tests/test_api.py`
- Modify: `server/app.py`

**Interfaces:**
- Consumes: `server/data/*.json` from Task 2.
- Produces: HTTP API used by all frontend tasks — `GET /api/recordings` → `RecordingMeta[]`; `GET /api/recordings/{rid}/transcript` → `Transcript`; `PUT /api/recordings/{rid}/transcript` (full Transcript body) → `{"version": n+1}` or 409. Python: `storage.load_transcript(rid) -> dict`, `storage.save_transcript(rid, body) -> int` (raises `VersionConflict`).

- [ ] **Step 1: Write failing tests.** `server/tests/test_api.py`:

```python
import json

import pytest
from fastapi.testclient import TestClient

import storage
from app import app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    (tmp_path / "recordings.json").write_text(json.dumps(
        [{"id": "r1", "title": "בדיקה", "durationSec": 10, "audioUrl": "/audio/r1.m4a"}]))
    (tmp_path / "r1.json").write_text(json.dumps({
        "version": 1, "speakers": {"SPEAKER_00": "דובר 1"},
        "segments": [{"id": "a", "start": 0, "end": 2, "speaker": "SPEAKER_00",
                      "text": "שלום", "confidence": 1.0}]}))
    return TestClient(app)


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
```

- [ ] **Step 2: Run** — `uv run pytest tests/test_api.py -v` → FAIL.

- [ ] **Step 3: Implement.** `server/storage.py`:

```python
import json
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"


class VersionConflict(Exception):
    pass


def list_recordings() -> list[dict]:
    return json.loads((DATA_DIR / "recordings.json").read_text())


def load_transcript(rid: str) -> dict:
    path = DATA_DIR / f"{rid}.json"
    if not path.exists():
        raise FileNotFoundError(rid)
    return json.loads(path.read_text())


def save_transcript(rid: str, body: dict) -> int:
    current = load_transcript(rid)
    if body.get("version") != current["version"]:
        raise VersionConflict(f"stale version {body.get('version')} != {current['version']}")
    body["version"] = current["version"] + 1
    tmp = DATA_DIR / f"{rid}.json.tmp"
    tmp.write_text(json.dumps(body, ensure_ascii=False))
    tmp.replace(DATA_DIR / f"{rid}.json")
    return body["version"]
```

`server/app.py` (replace whole file):

```python
from fastapi import FastAPI, HTTPException

import storage

app = FastAPI()


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/recordings")
def recordings():
    return storage.list_recordings()


@app.get("/api/recordings/{rid}/transcript")
def get_transcript(rid: str):
    try:
        return storage.load_transcript(rid)
    except FileNotFoundError:
        raise HTTPException(404, "recording not found")


@app.put("/api/recordings/{rid}/transcript")
def put_transcript(rid: str, body: dict):
    try:
        return {"version": storage.save_transcript(rid, body)}
    except FileNotFoundError:
        raise HTTPException(404, "recording not found")
    except storage.VersionConflict as e:
        raise HTTPException(409, str(e))
```

- [ ] **Step 4: Run** — `uv run pytest tests/test_api.py -v` → 5 PASS.

- [ ] **Step 5: Commit** — `git commit -am "feat: local API with transcript versioning"`

---

### Task 4: Time utilities

**Files:**
- Create: `frontend/src/lib/time.ts`, `frontend/src/lib/time.test.ts`

**Interfaces:**
- Produces: `fmtTime(sec: number): string` ("MM:SS" under an hour, "H:MM:SS" above); `activeSegmentIndex(segments: {start: number}[], t: number): number` — index of the last segment with `start <= t`, `-1` if none (segments sorted by start; binary search).

- [ ] **Step 1: Failing tests.** `frontend/src/lib/time.test.ts`:

```ts
import { describe, expect, it } from 'vitest'
import { activeSegmentIndex, fmtTime } from './time'

describe('fmtTime', () => {
  it('formats minutes and hours', () => {
    expect(fmtTime(0)).toBe('00:00')
    expect(fmtTime(75)).toBe('01:15')
    expect(fmtTime(3675)).toBe('1:01:15')
  })
})

describe('activeSegmentIndex', () => {
  const segs = [{ start: 0 }, { start: 5 }, { start: 12 }]
  it('finds last segment started before t', () => {
    expect(activeSegmentIndex(segs, 0)).toBe(0)
    expect(activeSegmentIndex(segs, 4.9)).toBe(0)
    expect(activeSegmentIndex(segs, 5)).toBe(1)
    expect(activeSegmentIndex(segs, 100)).toBe(2)
  })
  it('returns -1 before first segment or when empty', () => {
    expect(activeSegmentIndex([{ start: 3 }], 1)).toBe(-1)
    expect(activeSegmentIndex([], 1)).toBe(-1)
  })
})
```

- [ ] **Step 2: Run** — `cd frontend && npx vitest run src/lib/time.test.ts` → FAIL.

- [ ] **Step 3: Implement.** `frontend/src/lib/time.ts`:

```ts
export function fmtTime(sec: number): string {
  const s = Math.floor(sec)
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const ss = s % 60
  const mm = String(m).padStart(2, '0')
  const sss = String(ss).padStart(2, '0')
  return h ? `${h}:${mm}:${sss}` : `${mm}:${sss}`
}

export function activeSegmentIndex(segments: { start: number }[], t: number): number {
  let lo = 0
  let hi = segments.length - 1
  let ans = -1
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    if (segments[mid].start <= t) {
      ans = mid
      lo = mid + 1
    } else {
      hi = mid - 1
    }
  }
  return ans
}
```

- [ ] **Step 4: Run** — PASS. **Step 5: Commit** — `git commit -am "feat: time utilities"`

---

### Task 5: Editor store (zustand)

**Files:**
- Create: `frontend/src/state/store.ts`, `frontend/src/state/store.test.ts`

**Interfaces:**
- Consumes: types from Task 1.
- Produces: `useEditor` zustand store. State: `recording: RecordingMeta | null`, `transcript: Transcript | null`, `dirty: boolean`, `saveState: 'idle' | 'saving' | 'saved' | 'conflict'`, `currentTime: number`, `pendingSeek: number | null`, `autoScroll: boolean`. Actions (exact names, used by all component tasks): `load(rec, tr)`, `setCurrentTime(t)`, `requestSeek(t)`, `clearSeek()`, `toggleAutoScroll()`, `updateSegmentText(id, text)`, `setSegmentSpeaker(id, speakerId)`, `renameSpeaker(speakerId, name)`, `mergeWithPrevious(id)`, `splitSegment(id, charOffset)`, `setSaveState(s)`, `markSaved(version)`.

- [ ] **Step 1: Failing tests.** `frontend/src/state/store.test.ts`:

```ts
import { beforeEach, describe, expect, it } from 'vitest'
import type { Transcript } from '../types'
import { useEditor } from './store'

const tr = (): Transcript => ({
  version: 1,
  speakers: { S0: 'דובר 1', S1: 'דובר 2' },
  segments: [
    { id: 'a', start: 0, end: 2, speaker: 'S0', text: 'שלום עולם', confidence: 1 },
    { id: 'b', start: 2, end: 4, speaker: 'S1', text: 'מה נשמע', confidence: 1 },
  ],
})

beforeEach(() => {
  useEditor.getState().load(
    { id: 'r', title: 't', durationSec: 4, audioUrl: '/x' }, tr())
})

describe('editing actions', () => {
  it('updates text and marks dirty', () => {
    useEditor.getState().updateSegmentText('a', 'שלום רב')
    const s = useEditor.getState()
    expect(s.transcript!.segments[0].text).toBe('שלום רב')
    expect(s.dirty).toBe(true)
  })

  it('renames speaker globally', () => {
    useEditor.getState().renameSpeaker('S0', 'עו"ד כהן')
    expect(useEditor.getState().transcript!.speakers.S0).toBe('עו"ד כהן')
  })

  it('merges into previous segment', () => {
    useEditor.getState().mergeWithPrevious('b')
    const segs = useEditor.getState().transcript!.segments
    expect(segs).toHaveLength(1)
    expect(segs[0]).toMatchObject({ id: 'a', start: 0, end: 4, text: 'שלום עולם מה נשמע' })
  })

  it('splits a segment at char offset with proportional time', () => {
    useEditor.getState().splitSegment('a', 5) // "שלום " | "עולם" (10 chars total)
    const segs = useEditor.getState().transcript!.segments
    expect(segs).toHaveLength(3)
    expect(segs[0].text).toBe('שלום')
    expect(segs[1].text).toBe('עולם')
    expect(segs[1].start).toBeCloseTo(1.0)
    expect(segs[1].speaker).toBe('S0')
  })

  it('markSaved stores new version and clears dirty', () => {
    useEditor.getState().updateSegmentText('a', 'x')
    useEditor.getState().markSaved(2)
    const s = useEditor.getState()
    expect(s.transcript!.version).toBe(2)
    expect(s.dirty).toBe(false)
    expect(s.saveState).toBe('saved')
  })
})
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** `frontend/src/state/store.ts`:

```ts
import { create } from 'zustand'
import type { RecordingMeta, Transcript } from '../types'

interface EditorState {
  recording: RecordingMeta | null
  transcript: Transcript | null
  dirty: boolean
  saveState: 'idle' | 'saving' | 'saved' | 'conflict'
  currentTime: number
  pendingSeek: number | null
  autoScroll: boolean
  load: (rec: RecordingMeta, tr: Transcript) => void
  setCurrentTime: (t: number) => void
  requestSeek: (t: number) => void
  clearSeek: () => void
  toggleAutoScroll: () => void
  updateSegmentText: (id: string, text: string) => void
  setSegmentSpeaker: (id: string, speakerId: string) => void
  renameSpeaker: (speakerId: string, name: string) => void
  mergeWithPrevious: (id: string) => void
  splitSegment: (id: string, charOffset: number) => void
  setSaveState: (s: EditorState['saveState']) => void
  markSaved: (version: number) => void
}

function mutate(state: EditorState, fn: (tr: Transcript) => void) {
  if (!state.transcript) return {}
  const tr = structuredClone(state.transcript)
  fn(tr)
  return { transcript: tr, dirty: true }
}

export const useEditor = create<EditorState>((set) => ({
  recording: null,
  transcript: null,
  dirty: false,
  saveState: 'idle',
  currentTime: 0,
  pendingSeek: null,
  autoScroll: true,
  load: (recording, transcript) =>
    set({ recording, transcript, dirty: false, saveState: 'idle', currentTime: 0, pendingSeek: null }),
  setCurrentTime: (currentTime) => set({ currentTime }),
  requestSeek: (pendingSeek) => set({ pendingSeek }),
  clearSeek: () => set({ pendingSeek: null }),
  toggleAutoScroll: () => set((s) => ({ autoScroll: !s.autoScroll })),
  updateSegmentText: (id, text) =>
    set((s) => mutate(s, (tr) => {
      const seg = tr.segments.find((x) => x.id === id)
      if (seg) seg.text = text
    })),
  setSegmentSpeaker: (id, speakerId) =>
    set((s) => mutate(s, (tr) => {
      const seg = tr.segments.find((x) => x.id === id)
      if (seg) seg.speaker = speakerId
    })),
  renameSpeaker: (speakerId, name) =>
    set((s) => mutate(s, (tr) => { tr.speakers[speakerId] = name })),
  mergeWithPrevious: (id) =>
    set((s) => mutate(s, (tr) => {
      const i = tr.segments.findIndex((x) => x.id === id)
      if (i <= 0) return
      const prev = tr.segments[i - 1]
      const cur = tr.segments[i]
      prev.text = `${prev.text} ${cur.text}`.trim()
      prev.end = cur.end
      prev.confidence = Math.min(prev.confidence, cur.confidence)
      tr.segments.splice(i, 1)
    })),
  splitSegment: (id, charOffset) =>
    set((s) => mutate(s, (tr) => {
      const i = tr.segments.findIndex((x) => x.id === id)
      if (i < 0) return
      const seg = tr.segments[i]
      const before = seg.text.slice(0, charOffset).trim()
      const after = seg.text.slice(charOffset).trim()
      if (!before || !after) return
      const ratio = charOffset / seg.text.length
      const mid = Number((seg.start + (seg.end - seg.start) * ratio).toFixed(2))
      const next = { ...seg, id: crypto.randomUUID().slice(0, 8), start: mid, text: after }
      seg.text = before
      seg.end = mid
      tr.segments.splice(i + 1, 0, next)
    })),
  setSaveState: (saveState) => set({ saveState }),
  markSaved: (version) =>
    set((s) => ({
      transcript: s.transcript ? { ...s.transcript, version } : null,
      dirty: false,
      saveState: 'saved',
    })),
}))
```

- [ ] **Step 4: Run all frontend tests** — `npx vitest run` → PASS. **Step 5: Commit** — `git commit -am "feat: editor store"`

---

### Task 6: API client, app shell, recording list

**Files:**
- Create: `frontend/src/api/client.ts`, `frontend/src/components/RecordingList.tsx`
- Modify: `frontend/src/App.tsx`, `frontend/src/main.tsx`

**Interfaces:**
- Consumes: Task 3 HTTP API, store `load`.
- Produces: `api.listRecordings(): Promise<RecordingMeta[]>`, `api.getTranscript(rid): Promise<Transcript>`, `api.putTranscript(rid, tr): Promise<{version: number}>` (throws `ConflictError` on 409), `api.exportUrl(rid)`; `<App/>` switching list ↔ editor via `selected` state.

- [ ] **Step 1: Implement client.** `frontend/src/api/client.ts`:

```ts
import type { RecordingMeta, Transcript } from '../types'

export class ConflictError extends Error {}

async function json<T>(res: Response): Promise<T> {
  if (res.status === 409) throw new ConflictError()
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`)
  return res.json()
}

export const api = {
  listRecordings: () => fetch('/api/recordings').then((r) => json<RecordingMeta[]>(r)),
  getTranscript: (rid: string) =>
    fetch(`/api/recordings/${rid}/transcript`).then((r) => json<Transcript>(r)),
  putTranscript: (rid: string, tr: Transcript) =>
    fetch(`/api/recordings/${rid}/transcript`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(tr),
    }).then((r) => json<{ version: number }>(r)),
  exportUrl: (rid: string) => `/api/recordings/${rid}/export`,
}
```

- [ ] **Step 2: List + shell.** `frontend/src/components/RecordingList.tsx`:

```tsx
import { useEffect, useState } from 'react'
import { api } from '../api/client'
import { fmtTime } from '../lib/time'
import type { RecordingMeta } from '../types'

export function RecordingList({ onOpen }: { onOpen: (rec: RecordingMeta) => void }) {
  const [recs, setRecs] = useState<RecordingMeta[]>([])
  const [error, setError] = useState('')
  useEffect(() => {
    api.listRecordings().then(setRecs).catch(() => setError('שגיאה בטעינת ההקלטות'))
  }, [])
  return (
    <div>
      <h1>תמליל</h1>
      {error && <p>{error}</p>}
      {recs.map((r) => (
        <button key={r.id} className="rec-card" onClick={() => onOpen(r)}>
          <strong>{r.title}</strong>
          <div className="save-state">{fmtTime(r.durationSec)}</div>
        </button>
      ))}
    </div>
  )
}
```

`frontend/src/App.tsx` (replace):

```tsx
import { useState } from 'react'
import { EditorScreen } from './components/EditorScreen'
import { RecordingList } from './components/RecordingList'
import type { RecordingMeta } from './types'

export default function App() {
  const [selected, setSelected] = useState<RecordingMeta | null>(null)
  return (
    <div className="app">
      {selected
        ? <EditorScreen recording={selected} onBack={() => setSelected(null)} />
        : <RecordingList onOpen={setSelected} />}
    </div>
  )
}
```

`frontend/src/main.tsx` (replace; note: `EditorScreen` arrives in Task 7 — create a temporary stub `frontend/src/components/EditorScreen.tsx` now so this compiles):

```tsx
import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import './styles.css'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode><App /></React.StrictMode>,
)
```

Stub `frontend/src/components/EditorScreen.tsx`:

```tsx
import type { RecordingMeta } from '../types'

export function EditorScreen({ recording, onBack }: { recording: RecordingMeta; onBack: () => void }) {
  return <div><button onClick={onBack}>→ חזרה</button><h2>{recording.title}</h2></div>
}
```

- [ ] **Step 3: Verify manually.** Run `cd server && uv run uvicorn app:app --port 8500` and `cd frontend && npm run dev`; open http://localhost:5173 → three Hebrew recording cards render; clicking one shows the stub title.

- [ ] **Step 4: Commit** — `git commit -am "feat: api client, shell, recording list"`

---

### Task 7: Player + transcript view with two-way sync

**Files:**
- Create: `frontend/src/components/Player.tsx`, `frontend/src/components/TranscriptView.tsx`, `frontend/src/components/SegmentRow.tsx`
- Modify: `frontend/src/components/EditorScreen.tsx` (replace stub)

**Interfaces:**
- Consumes: store from Task 5 (`currentTime`, `pendingSeek`, `requestSeek`, `clearSeek`, `setCurrentTime`, `autoScroll`, `toggleAutoScroll`), `activeSegmentIndex`, `fmtTime`, `api` from Task 6.
- Produces: `<Player audioUrl/>`, `<TranscriptView/>` (renders `SegmentRow` list), `SPEAKER_COLORS: string[]` exported from `SegmentRow.tsx` (used by Task 8's legend). `SegmentRow` props: `{ seg: Segment, speakerName: string, color: string, active: boolean, showChip: boolean }`.

- [ ] **Step 1: Player.** `frontend/src/components/Player.tsx`:

```tsx
import { useEffect, useRef } from 'react'
import { fmtTime } from '../lib/time'
import { useEditor } from '../state/store'

export function Player({ audioUrl }: { audioUrl: string }) {
  const ref = useRef<HTMLAudioElement>(null)
  const currentTime = useEditor((s) => s.currentTime)
  const pendingSeek = useEditor((s) => s.pendingSeek)
  const setCurrentTime = useEditor((s) => s.setCurrentTime)
  const clearSeek = useEditor((s) => s.clearSeek)

  useEffect(() => {
    const a = ref.current
    if (a && pendingSeek !== null) {
      a.currentTime = pendingSeek
      a.play()
      clearSeek()
    }
  }, [pendingSeek, clearSeek])

  const skip = (d: number) => { if (ref.current) ref.current.currentTime += d }

  return (
    <div className="player-bar">
      <audio ref={ref} src={audioUrl} onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
        controls style={{ flex: 1 }} />
      <button onClick={() => skip(-5)} title="אחורה 5 שניות">↻5</button>
      <button onClick={() => skip(5)} title="קדימה 5 שניות">5↺</button>
      <select defaultValue="1" onChange={(e) => { if (ref.current) ref.current.playbackRate = Number(e.target.value) }}>
        {['0.75', '1', '1.25', '1.5', '2'].map((r) => <option key={r} value={r}>{r}×</option>)}
      </select>
      <span className="time">{fmtTime(currentTime)}</span>
    </div>
  )
}
```

(The native `<audio controls>` supplies play/pause and a scrubber; no waveform in v1 — YAGNI, the spec's "waveform strip" is satisfied by the native scrubber for now and a waveform lib can slot in later without API changes.)

- [ ] **Step 2: SegmentRow.** `frontend/src/components/SegmentRow.tsx`:

```tsx
import { useRef } from 'react'
import { fmtTime } from '../lib/time'
import { useEditor } from '../state/store'
import type { Segment } from '../types'

export const SPEAKER_COLORS = ['#2563eb', '#dc2626', '#059669', '#7c3aed', '#d97706', '#0891b2']

export function SegmentRow({ seg, speakerName, color, active, showChip }:
  { seg: Segment; speakerName: string; color: string; active: boolean; showChip: boolean }) {
  const requestSeek = useEditor((s) => s.requestSeek)
  const updateSegmentText = useEditor((s) => s.updateSegmentText)
  const original = useRef(seg.text)

  return (
    <div className={`seg-row${active ? ' active' : ''}`} data-segid={seg.id}>
      <button className="ts-btn" onClick={() => requestSeek(seg.start)}>{fmtTime(seg.start)}</button>
      <span style={{ minWidth: 90 }}>
        {showChip && <button className="chip" style={{ background: color }}
          onClick={() => requestSeek(seg.start)}>{speakerName}</button>}
      </span>
      <div
        className={`seg-text${seg.confidence < 0.75 ? ' low-conf' : ''}`}
        contentEditable
        suppressContentEditableWarning
        dir="rtl"
        onFocus={(e) => { original.current = e.currentTarget.textContent ?? '' }}
        onBlur={(e) => {
          const text = (e.currentTarget.textContent ?? '').trim()
          if (text && text !== seg.text) updateSegmentText(seg.id, text)
          else e.currentTarget.textContent = seg.text
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter') { e.preventDefault(); e.currentTarget.blur() }
          if (e.key === 'Escape') {
            e.currentTarget.textContent = original.current
            e.currentTarget.blur()
          }
        }}
      >
        {seg.text}
      </div>
    </div>
  )
}
```

- [ ] **Step 3: TranscriptView.** `frontend/src/components/TranscriptView.tsx`:

```tsx
import { useEffect, useMemo, useRef } from 'react'
import { activeSegmentIndex } from '../lib/time'
import { useEditor } from '../state/store'
import { SegmentRow, SPEAKER_COLORS } from './SegmentRow'

export function TranscriptView() {
  const transcript = useEditor((s) => s.transcript)
  const currentTime = useEditor((s) => s.currentTime)
  const autoScroll = useEditor((s) => s.autoScroll)
  const containerRef = useRef<HTMLDivElement>(null)

  const speakerOrder = useMemo(
    () => Object.keys(transcript?.speakers ?? {}),
    [transcript?.speakers])
  const activeIdx = transcript
    ? activeSegmentIndex(transcript.segments, currentTime) : -1

  useEffect(() => {
    if (!autoScroll || activeIdx < 0 || !transcript) return
    if (containerRef.current?.contains(document.activeElement)) return // editing — don't yank
    const id = transcript.segments[activeIdx]?.id
    containerRef.current?.querySelector(`[data-segid="${id}"]`)
      ?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  }, [activeIdx, autoScroll, transcript])

  if (!transcript) return null
  return (
    <div ref={containerRef}>
      {transcript.segments.map((seg, i) => (
        <SegmentRow key={seg.id} seg={seg}
          speakerName={transcript.speakers[seg.speaker] ?? seg.speaker}
          color={SPEAKER_COLORS[speakerOrder.indexOf(seg.speaker) % SPEAKER_COLORS.length]}
          active={i === activeIdx}
          showChip={i === 0 || transcript.segments[i - 1].speaker !== seg.speaker}
        />
      ))}
    </div>
  )
}
```

- [ ] **Step 4: EditorScreen (replace stub).** `frontend/src/components/EditorScreen.tsx`:

```tsx
import { useEffect } from 'react'
import { api } from '../api/client'
import { useEditor } from '../state/store'
import { Player } from './Player'
import { TranscriptView } from './TranscriptView'
import type { RecordingMeta } from '../types'

export function EditorScreen({ recording, onBack }: { recording: RecordingMeta; onBack: () => void }) {
  const transcript = useEditor((s) => s.transcript)
  const autoScroll = useEditor((s) => s.autoScroll)
  const toggleAutoScroll = useEditor((s) => s.toggleAutoScroll)
  const load = useEditor((s) => s.load)

  useEffect(() => {
    api.getTranscript(recording.id).then((tr) => load(recording, tr))
  }, [recording, load])

  if (!transcript) return <p>טוען…</p>
  return (
    <div>
      <div className="player-bar">
        <button onClick={onBack}>→</button>
        <Player audioUrl={recording.audioUrl} />
        <label className="save-state">
          <input type="checkbox" checked={autoScroll} onChange={toggleAutoScroll} /> גלילה אוטומטית
        </label>
      </div>
      <h2>{recording.title}</h2>
      <TranscriptView />
    </div>
  )
}
```

- [ ] **Step 5: Verify manually.** With both dev servers running: open rec1 → transcript renders with colored chips at speaker changes; press play → active row highlights and follows; click a timestamp far down → audio jumps there (verify the player time display matches the clicked timestamp); edit a segment, press Enter → text sticks; Esc → reverts.

- [ ] **Step 6: Commit** — `git commit -am "feat: player and transcript view with two-way sync"`

---

### Task 8: Autosave, conflict banner, speaker legend + ops

**Files:**
- Create: `frontend/src/components/SpeakerLegend.tsx`
- Modify: `frontend/src/components/EditorScreen.tsx`, `frontend/src/components/SegmentRow.tsx`

**Interfaces:**
- Consumes: store actions `setSaveState`, `markSaved`, `renameSpeaker`, `setSegmentSpeaker`, `mergeWithPrevious`, `splitSegment`; `api.putTranscript`, `ConflictError`.
- Produces: debounced autosave (2s after last change) with נשמר/שומר indicator; 409 → red banner with "טען מחדש" that re-fetches; legend with per-speaker rename (prompt) ; per-row speaker dropdown + merge (⤴) + split (✂ at caret) buttons.

- [ ] **Step 1: Autosave in EditorScreen.** Add inside `EditorScreen` (after the existing hooks):

```tsx
const dirty = useEditor((s) => s.dirty)
const saveState = useEditor((s) => s.saveState)
const setSaveState = useEditor((s) => s.setSaveState)
const markSaved = useEditor((s) => s.markSaved)

useEffect(() => {
  if (!dirty) return
  const t = setTimeout(async () => {
    const tr = useEditor.getState().transcript
    if (!tr) return
    setSaveState('saving')
    try {
      const { version } = await api.putTranscript(recording.id, tr)
      markSaved(version)
    } catch (e) {
      setSaveState(e instanceof ConflictError ? 'conflict' : 'idle')
    }
  }, 2000)
  return () => clearTimeout(t)
}, [dirty, transcript, recording.id, setSaveState, markSaved])
```

(`import { api, ConflictError } from '../api/client'`.) Render the indicator next to the auto-scroll toggle:

```tsx
<span className="save-state">
  {saveState === 'saving' ? 'שומר…' : saveState === 'saved' ? 'נשמר ✓' : ''}
</span>
```

And above `<TranscriptView/>`:

```tsx
{saveState === 'conflict' && (
  <div className="conflict-banner">
    <span>הקלטה זו נערכה גם בחלון אחר — יש לטעון מחדש</span>
    <button onClick={() => api.getTranscript(recording.id).then((tr) => load(recording, tr))}>
      טען מחדש
    </button>
  </div>
)}
<SpeakerLegend />
```

- [ ] **Step 2: Legend.** `frontend/src/components/SpeakerLegend.tsx`:

```tsx
import { useEditor } from '../state/store'
import { SPEAKER_COLORS } from './SegmentRow'

export function SpeakerLegend() {
  const transcript = useEditor((s) => s.transcript)
  const renameSpeaker = useEditor((s) => s.renameSpeaker)
  if (!transcript) return null
  const ids = Object.keys(transcript.speakers)
  return (
    <div className="legend">
      {ids.map((id, i) => (
        <button key={id} className="chip" style={{ background: SPEAKER_COLORS[i % SPEAKER_COLORS.length] }}
          title="שינוי שם דובר"
          onClick={() => {
            const name = window.prompt('שם הדובר:', transcript.speakers[id])
            if (name?.trim()) renameSpeaker(id, name.trim())
          }}>
          {transcript.speakers[id]} ✎
        </button>
      ))}
    </div>
  )
}
```

- [ ] **Step 3: Row ops.** In `SegmentRow.tsx`, add store hooks `setSegmentSpeaker`, `mergeWithPrevious`, `splitSegment` and a `speakers: Record<string,string>` prop (pass from `TranscriptView`: `speakers={transcript.speakers}`). Replace the chip `<span>` block with:

```tsx
<span style={{ minWidth: 110 }}>
  {showChip && (
    <select className="chip" style={{ background: color }} value={seg.speaker}
      onChange={(e) => setSegmentSpeaker(seg.id, e.target.value)}>
      {Object.entries(speakers).map(([id, name]) => (
        <option key={id} value={id}>{name}</option>
      ))}
    </select>
  )}
</span>
```

After the contenteditable div, add op buttons:

```tsx
<span className="row-ops">
  <button title="מזג עם הקטע הקודם" onClick={() => mergeWithPrevious(seg.id)}>⤴</button>
  <button title="פצל בנקודת הסמן" onClick={() => {
    const sel = window.getSelection()
    if (sel?.anchorNode && sel.anchorOffset > 0) splitSegment(seg.id, sel.anchorOffset)
  }}>✂</button>
</span>
```

Add to `styles.css`: `.row-ops { visibility: hidden; } .seg-row:hover .row-ops { visibility: visible; } .row-ops button { border: none; background: none; cursor: pointer; }`

- [ ] **Step 4: Run all frontend tests** — `npx vitest run` → store tests still PASS (splitting/merging logic already covered in Task 5).

- [ ] **Step 5: Verify manually.** Edit a segment → after ~2s "נשמר ✓" appears; refresh page → edit persisted. Open the same recording in two tabs, edit in both → second tab shows the red conflict banner and "טען מחדש" recovers. Rename a speaker in the legend → all its chips update. Merge and split rows and confirm times stay ordered.

- [ ] **Step 6: Commit** — `git commit -am "feat: autosave, conflicts, speaker ops"`

---

### Task 9: RTL helpers + DOCX export (server)

**Files:**
- Create: `server/export/__init__.py` (empty), `server/export/rtl.py`, `server/export/docx_export.py`, `server/tests/test_docx_export.py`

**Interfaces:**
- Consumes: Transcript dict schema.
- Produces: `rtl.split_by_script(text) -> list[tuple[str, bool]]`; `rtl.add_rtl_paragraph(doc, text, *, size=12, bold=False, heading_level=None)`; `rtl.add_turn_paragraph(doc, prefix, text)` (bold prefix run + regular text, all RTL-correct); `docx_export.build_docx(transcript: dict, title: str, include_timestamps: bool, include_speakers: bool) -> bytes`. Consecutive same-speaker segments are grouped into one paragraph ("turn") in the export.

- [ ] **Step 1: Failing tests.** `server/tests/test_docx_export.py`:

```python
import io
import re
import zipfile

from export.docx_export import build_docx
from export.rtl import split_by_script

TR = {
    "version": 1,
    "speakers": {"S0": "דובר 1", "S1": 'עו"ד כהן'},
    "segments": [
        {"id": "a", "start": 0.0, "end": 2.0, "speaker": "S0", "text": "שלום", "confidence": 1.0},
        {"id": "b", "start": 2.0, "end": 4.0, "speaker": "S0", "text": "וברכה", "confidence": 1.0},
        {"id": "c", "start": 4.0, "end": 6.0, "speaker": "S1", "text": "גרסה 2 של API", "confidence": 1.0},
    ],
}


def _doc_xml(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return z.read("word/document.xml").decode("utf-8")


def test_split_by_script_separates_hebrew_and_latin():
    parts = split_by_script("גרסה 2 של API בסדר")
    rtl_flags = [rtl for _, rtl in parts]
    assert True in rtl_flags and False in rtl_flags
    joined = "".join(t for t, _ in parts)
    assert joined == "גרסה 2 של API בסדר"


def test_docx_groups_turns_and_sets_rtl_flags():
    data = build_docx(TR, "בדיקה", include_timestamps=True, include_speakers=True)
    xml = _doc_xml(data)
    assert xml.count("<w:bidi/>") >= 3          # title + 2 turn paragraphs
    assert "דובר 1 [00:00]:" in re.sub(r"<[^>]+>", "", xml)
    assert "שלום וברכה" in re.sub(r"<[^>]+>", "", xml)   # same-speaker segments merged
    assert "<w:rtl/>" in xml
    # every run that contains Latin text must NOT be flagged rtl
    for run in re.findall(r"<w:r>.*?</w:r>", xml):
        text = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", run))
        if re.search(r"[A-Za-z]", text):
            assert "<w:rtl/>" not in run, f"Latin run flagged RTL: {text}"


def test_docx_without_speakers_or_timestamps():
    data = build_docx(TR, "בדיקה", include_timestamps=False, include_speakers=False)
    text = re.sub(r"<[^>]+>", "", _doc_xml(data))
    assert "דובר 1" not in text and "[00:00]" not in text and "שלום וברכה" in text
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** `server/export/rtl.py`:

```python
"""RTL helpers for python-docx: per-script run splitting + bidi paragraph flags.

Rules (see hebrew-document-generator skill): <w:bidi/> on the paragraph,
<w:rtl/> ONLY on Hebrew runs, w:cs font + w:szCs size on every run,
w:b + w:bCs together for bold. Never pre-shape text with python-bidi.
"""
import re

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn

_HEB = re.compile(r"[֐-׿יִ-ﭏ]")
FONT = "David"


def _strong(ch):
    if _HEB.match(ch):
        return True
    if ch.isalpha():
        return False
    return None


def split_by_script(text: str) -> list[tuple[str, bool]]:
    default_rtl = next((s for s in (_strong(c) for c in text) if s is not None), True)
    segments, buf, buf_rtl = [], "", None
    for ch in text:
        s = _strong(ch)
        kind = s if s is not None else (buf_rtl if buf_rtl is not None else default_rtl)
        if buf_rtl is None or kind == buf_rtl:
            buf, buf_rtl = buf + ch, kind
        else:
            segments.append((buf, buf_rtl))
            buf, buf_rtl = ch, kind
    if buf:
        segments.append((buf, buf_rtl))
    return segments


def _bidi_paragraph(p):
    pPr = p._p.get_or_add_pPr()
    pPr.append(pPr.makeelement(qn("w:bidi"), {}))
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    return p


def _emit_runs(p, text, *, size, bold):
    for segment, is_rtl in split_by_script(text):
        run = p.add_run(segment)
        rPr = run._r.get_or_add_rPr()
        rPr.append(rPr.makeelement(qn("w:rFonts"), {
            qn("w:ascii"): FONT, qn("w:hAnsi"): FONT, qn("w:cs"): FONT}))
        if bold:
            rPr.append(rPr.makeelement(qn("w:b"), {}))
            rPr.append(rPr.makeelement(qn("w:bCs"), {}))
        rPr.append(rPr.makeelement(qn("w:sz"), {qn("w:val"): str(size * 2)}))
        rPr.append(rPr.makeelement(qn("w:szCs"), {qn("w:val"): str(size * 2)}))
        if is_rtl:
            rPr.append(rPr.makeelement(qn("w:rtl"), {}))


def add_rtl_paragraph(doc, text, *, size=12, bold=False, heading_level=None):
    p = doc.add_heading(level=heading_level) if heading_level else doc.add_paragraph()
    _bidi_paragraph(p)
    _emit_runs(p, text, size=size, bold=bold)
    return p


def add_turn_paragraph(doc, prefix, text, *, size=12):
    p = _bidi_paragraph(doc.add_paragraph())
    if prefix:
        _emit_runs(p, prefix, size=size, bold=True)
    _emit_runs(p, text, size=size, bold=False)
    return p
```

`server/export/docx_export.py`:

```python
import io

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt

from export.rtl import FONT, add_rtl_paragraph, add_turn_paragraph


def fmt_ts(sec: float) -> str:
    s = int(sec)
    h, rem = divmod(s, 3600)
    m, ss = divmod(rem, 60)
    return f"{h}:{m:02d}:{ss:02d}" if h else f"{m:02d}:{ss:02d}"


def group_turns(segments: list[dict]) -> list[dict]:
    turns = []
    for seg in segments:
        if turns and turns[-1]["speaker"] == seg["speaker"]:
            turns[-1]["text"] += " " + seg["text"]
            turns[-1]["end"] = seg["end"]
        else:
            turns.append(dict(seg))
    return turns


def build_docx(transcript: dict, title: str,
               include_timestamps: bool, include_speakers: bool) -> bytes:
    doc = Document()
    doc.styles["Normal"].font.name = FONT
    doc.styles["Normal"].font.size = Pt(12)
    for sect in doc.sections:
        sect._sectPr.append(sect._sectPr.makeelement(qn("w:bidi"), {}))

    add_rtl_paragraph(doc, title, size=18, bold=True, heading_level=1)

    for turn in group_turns(transcript["segments"]):
        parts = []
        if include_speakers:
            parts.append(transcript["speakers"].get(turn["speaker"], turn["speaker"]))
        if include_timestamps:
            parts.append(f"[{fmt_ts(turn['start'])}]")
        prefix = " ".join(parts) + ": " if parts else ""
        add_turn_paragraph(doc, prefix, turn["text"])

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
```

- [ ] **Step 4: Run** — `uv run pytest tests/test_docx_export.py -v` → 3 PASS.

- [ ] **Step 5: Commit** — `git commit -am "feat: RTL DOCX export"`

---

### Task 10: PDF export (server)

**Files:**
- Create: `server/export/pdf_export.py`, `server/tests/test_pdf_export.py`

**Interfaces:**
- Consumes: `group_turns`, `fmt_ts` from `docx_export`.
- Produces: `pdf_export.build_pdf(transcript, title, include_timestamps, include_speakers) -> bytes` (WeasyPrint; HTML `dir="rtl"`).

- [ ] **Step 1: Failing test.** `server/tests/test_pdf_export.py`:

```python
from export.pdf_export import build_pdf
from tests.test_docx_export import TR


def test_pdf_renders():
    data = build_pdf(TR, "בדיקה", include_timestamps=True, include_speakers=True)
    assert data[:5] == b"%PDF-"
    assert len(data) > 2000


def test_pdf_without_options():
    data = build_pdf(TR, "בדיקה", include_timestamps=False, include_speakers=False)
    assert data[:5] == b"%PDF-"
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** `server/export/pdf_export.py`:

```python
import html

from weasyprint import HTML

from export.docx_export import fmt_ts, group_turns

_PAGE = """<!doctype html>
<html lang="he" dir="rtl"><head><meta charset="utf-8">
<style>
  @page {{ size: A4; margin: 22mm 18mm; }}
  body {{ font-family: "David", "Arial Hebrew", "Noto Sans Hebrew", sans-serif;
         font-size: 12pt; line-height: 1.7; direction: rtl; }}
  h1 {{ font-size: 18pt; }}
  p {{ margin: 0 0 8pt; }}
  .prefix {{ font-weight: bold; }}
</style></head><body><h1>{title}</h1>{body}</body></html>"""


def build_pdf(transcript: dict, title: str,
              include_timestamps: bool, include_speakers: bool) -> bytes:
    paras = []
    for turn in group_turns(transcript["segments"]):
        parts = []
        if include_speakers:
            parts.append(transcript["speakers"].get(turn["speaker"], turn["speaker"]))
        if include_timestamps:
            parts.append(f"[{fmt_ts(turn['start'])}]")
        prefix = (f'<span class="prefix">{html.escape(" ".join(parts))}: </span>'
                  if parts else "")
        paras.append(f"<p>{prefix}{html.escape(turn['text'])}</p>")
    page = _PAGE.format(title=html.escape(title), body="".join(paras))
    return HTML(string=page).write_pdf()
```

- [ ] **Step 4: Run** — 2 PASS (needs `brew install pango` from Task 1). **Step 5: Commit** — `git commit -am "feat: RTL PDF export"`

---

### Task 11: Export endpoint + dialog UI

**Files:**
- Create: `frontend/src/components/ExportDialog.tsx`
- Modify: `server/app.py`, `server/tests/test_api.py`, `frontend/src/components/EditorScreen.tsx`

**Interfaces:**
- Consumes: `build_docx`, `build_pdf`, `storage`, store, `api.exportUrl`.
- Produces: `POST /api/recordings/{rid}/export` body `{"format": "docx"|"pdf", "includeTimestamps": bool, "includeSpeakers": bool}` → file bytes with `Content-Disposition: attachment`; ייצוא button opening a `<dialog>` with the options, downloading the result.

- [ ] **Step 1: Failing API tests.** Append to `server/tests/test_api.py`:

```python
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
```

- [ ] **Step 2: Run** — FAIL. **Step 3: Implement endpoint.** Add to `server/app.py`:

```python
from typing import Literal

from fastapi import Response
from pydantic import BaseModel

from export.docx_export import build_docx
from export.pdf_export import build_pdf


class ExportOptions(BaseModel):
    format: Literal["docx", "pdf"]
    includeTimestamps: bool = True
    includeSpeakers: bool = True


MEDIA = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}


@app.post("/api/recordings/{rid}/export")
def export(rid: str, opts: ExportOptions):
    try:
        tr = storage.load_transcript(rid)
        title = next(r["title"] for r in storage.list_recordings() if r["id"] == rid)
    except (FileNotFoundError, StopIteration):
        raise HTTPException(404, "recording not found")
    build = build_docx if opts.format == "docx" else build_pdf
    data = build(tr, title, opts.includeTimestamps, opts.includeSpeakers)
    return Response(data, media_type=MEDIA[opts.format], headers={
        "Content-Disposition": f'attachment; filename="{rid}.{opts.format}"'})
```

- [ ] **Step 4: Run** — `uv run pytest -v` → all server tests PASS.

- [ ] **Step 5: Dialog.** `frontend/src/components/ExportDialog.tsx`:

```tsx
import { useRef, useState } from 'react'
import { api } from '../api/client'

export function ExportDialog({ recordingId }: { recordingId: string }) {
  const ref = useRef<HTMLDialogElement>(null)
  const [format, setFormat] = useState<'docx' | 'pdf'>('docx')
  const [timestamps, setTimestamps] = useState(true)
  const [speakers, setSpeakers] = useState(true)
  const [busy, setBusy] = useState(false)

  const run = async () => {
    setBusy(true)
    try {
      const res = await fetch(api.exportUrl(recordingId), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ format, includeTimestamps: timestamps, includeSpeakers: speakers }),
      })
      if (!res.ok) throw new Error(String(res.status))
      const blob = await res.blob()
      const a = document.createElement('a')
      a.href = URL.createObjectURL(blob)
      a.download = `תמלול.${format}`
      a.click()
      URL.revokeObjectURL(a.href)
      ref.current?.close()
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <button onClick={() => ref.current?.showModal()}>ייצוא</button>
      <dialog ref={ref}>
        <h3>ייצוא תמלול</h3>
        <p>
          <label><input type="radio" checked={format === 'docx'} onChange={() => setFormat('docx')} /> Word (DOCX)</label>{' '}
          <label><input type="radio" checked={format === 'pdf'} onChange={() => setFormat('pdf')} /> PDF</label>
        </p>
        <p><label><input type="checkbox" checked={timestamps} onChange={(e) => setTimestamps(e.target.checked)} /> חותמות זמן</label></p>
        <p><label><input type="checkbox" checked={speakers} onChange={(e) => setSpeakers(e.target.checked)} /> שמות דוברים</label></p>
        <button onClick={run} disabled={busy}>{busy ? 'מייצא…' : 'הורדה'}</button>{' '}
        <button onClick={() => ref.current?.close()}>ביטול</button>
      </dialog>
    </>
  )
}
```

Add `<ExportDialog recordingId={recording.id} />` next to the auto-scroll toggle in `EditorScreen`.

- [ ] **Step 6: Verify manually** — export rec1 as DOCX and PDF with different option combos; open both, confirm RTL rendering and that a fresh edit appears in the export.

- [ ] **Step 7: Commit** — `git commit -am "feat: export endpoint and dialog"`

---

### Task 12: Playwright end-to-end test

**Files:**
- Create: `e2e/package.json`, `e2e/playwright.config.ts`, `e2e/editor.spec.ts`

**Interfaces:**
- Consumes: the full running app (both dev servers, real fixtures from Task 2).

- [ ] **Step 1: Setup.**

```bash
cd ~/tamlil/e2e && npm init -y && npm install -D @playwright/test && npx playwright install chromium
```

`e2e/playwright.config.ts`:

```ts
import { defineConfig } from '@playwright/test'

export default defineConfig({
  timeout: 60_000,
  use: { baseURL: 'http://localhost:5173' },
  webServer: [
    { command: 'cd ../server && uv run uvicorn app:app --port 8500',
      url: 'http://localhost:8500/api/health', reuseExistingServer: true },
    { command: 'cd ../frontend && npm run dev',
      url: 'http://localhost:5173', reuseExistingServer: true },
  ],
})
```

- [ ] **Step 2: The test.** `e2e/editor.spec.ts`:

```ts
import { expect, test } from '@playwright/test'

test('validate-and-edit flow', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: /הקלטה 1/ }).click()

  // transcript loads
  const rows = page.locator('.seg-row')
  await expect(rows.first()).toBeVisible()

  // click a timestamp deep in the file → player seeks
  const ts = rows.nth(10).locator('.ts-btn')
  const label = await ts.textContent()
  await ts.click()
  const current = await page.locator('audio').evaluate((a: HTMLAudioElement) => a.currentTime)
  expect(current).toBeGreaterThan(5) // seeked well past the start
  expect(label).toBeTruthy()

  // edit text and autosave
  const textEl = rows.nth(0).locator('.seg-text')
  await textEl.click()
  await textEl.fill('טקסט בדיקה ערוך')
  await textEl.press('Enter')
  await expect(page.getByText('נשמר ✓')).toBeVisible({ timeout: 10_000 })

  // survives reload
  await page.reload()
  await page.getByRole('button', { name: /הקלטה 1/ }).click()
  await expect(page.locator('.seg-text').first()).toHaveText('טקסט בדיקה ערוך')

  // export downloads a DOCX
  await page.getByRole('button', { name: 'ייצוא' }).click()
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'הורדה' }).click()
  expect((await download).suggestedFilename()).toContain('docx')
})
```

- [ ] **Step 3: Run** — `npx playwright test` → 1 PASS. (Note: this test edits `server/data/rec1.json`; re-run `uv run python convert_fixtures.py` afterwards to restore pristine fixtures.)

- [ ] **Step 4: Commit** — `git commit -am "test: e2e editor flow"`

---

### Task 13: README + final verification

**Files:**
- Create: `README.md`

- [ ] **Step 1: README** with: what Tamlil is, prerequisites (uv, node 20+, `brew install pango`), setup (`uv sync`, `npm install`, `uv run python convert_fixtures.py`), run commands (uvicorn :8500 + vite :5173), test commands (pytest, vitest, playwright), pointer to spec + this plan, note that Plans 2–3 (worker container, AWS) come next.

- [ ] **Step 2: Full test sweep.**

```bash
cd ~/tamlil/server && uv run pytest -v
cd ~/tamlil/frontend && npx vitest run && npm run build
cd ~/tamlil/e2e && npx playwright test
```

Expected: everything green.

- [ ] **Step 3: Commit** — `git commit -am "docs: README"`

---

## Self-Review Notes

- Spec coverage: click-to-seek (T7), reverse highlight+autoscroll with editing guard (T7), in-place edit with Enter/Esc (T7), speaker reassign/global rename (T8), merge/split (T5+T8), debounced autosave + נשמר indicator (T8), 409 conflict + reload (T3+T8), confidence underline (T7, class `low-conf`; fixtures carry confidence 1.0 — real scores arrive with Plan 2's worker, rendering is exercised by unit data), DOCX/PDF export with both toggles (T9–T11), RTL rules (T9, tested including the Latin-run assertion), playback speed + ±5s (T7). Deferred to Plan 2/3 per split: upload, auth, GPU, S3/Dynamo. Waveform strip: native scrubber in v1 (noted in T7).
- Type consistency: `Transcript/Segment/RecordingMeta` defined once (T1); store action names in T5 match usage in T7/T8; `split_by_script` naming consistent between rtl.py and tests; `fmt_ts`/`group_turns` shared T9→T10.

## Post-Implementation Deviations

- **(a) Speaker chips as reassignment dropdowns:** The plan specified "click-to-seek on speaker labels," but implementation revealed that speaker chips are the right UI surface for reassigning speaker identity per segment. Click-to-seek remains on timestamps only — this is clearer and avoids dual functionality on one button. ✓ Accepted.

- **(b) `splitSegment` uses trimmed-ratio time split:** The plan's pseudo-formula (`charOffset / text.length`) was inconsistent with its own test expectation of whitespace-trimming before ratio calculation. Implementation corrected this to split based on trimmed text length, ensuring proportional time calculation matches the actual text boundaries. ✓ Accepted as a bug fix.

- **(c) No waveform strip in v1:** Spec mentioned a waveform strip for visual seek. Implementation uses the native HTML `<audio controls>` scrubber, which provides scrubbing without the overhead of a waveform library. A waveform UI can slot in later without API changes to the Player component. ✓ Accepted (YAGNI).

- **(d) `markSaved` takes a snapshot parameter:** The store's `markSaved` action now accepts the new `version` number from the server and stores it atomically with the `dirty: false` flag, ensuring save-integrity — if a fetch succeeds, the local version always matches the server. ✓ Accepted as a robustness improvement.
