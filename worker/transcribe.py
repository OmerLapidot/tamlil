"""GPU transcription pipeline: ffmpeg -> faster-whisper -> pyannote
diarization -> merge (worker/merge.py).

Runs on CUDA when available (the real deploy target: SageMaker
ml.g5.xlarge), falls back to CPU otherwise. CPU is what proves the
pipeline LOGIC locally (no NVIDIA GPU on the dev Mac) -- it's not meant to
be fast, just correct.
"""
import os
import subprocess
from pathlib import Path

import torch

# ---------------------------------------------------------------------------
# pyannote checkpoint shim -- torch>=2.6 flipped torch.load's default to
# weights_only=True, which rejects the pickled (non-tensor) objects stored
# inside pyannote's .bin checkpoints. Must be applied BEFORE pyannote.audio
# is imported below: Pipeline.from_pretrained calls torch.load deep inside
# pyannote/speechbrain the first time a checkpoint is loaded, so patching
# torch.load here (module import time, ahead of the pyannote import) is the
# simplest place guaranteed to run first. Confirmed necessary locally on
# 2026-07-12 with torch==2.7.1 + pyannote.audio==3.1.1.
# ---------------------------------------------------------------------------
_torch_load = torch.load


def _weights_only_false_load(*args, **kwargs):
    # Force (not setdefault!) weights_only=False. pytorch_lightning's own
    # checkpoint loader (lightning_fabric.utilities.cloud_io._load, which
    # pyannote.audio's Model.from_pretrained calls under the hood) already
    # passes weights_only=<its own default, None> explicitly on every call
    # -- so the key is always present in kwargs, and a `setdefault` is a
    # silent no-op that still leaves torch defaulting None -> True
    # (confirmed by an actual UnpicklingError locally: "Weights only load
    # failed ... GLOBAL torch.torch_version.TorchVersion was not an
    # allowed global"). Unconditional override is required.
    kwargs["weights_only"] = False
    return _torch_load(*args, **kwargs)


torch.load = _weights_only_false_load

from faster_whisper import WhisperModel  # noqa: E402
from pyannote.audio import Pipeline  # noqa: E402

from merge import build_transcript  # noqa: E402

# Bundled into the image at build time (Dockerfile RUN step downloads these
# into HF_HOME so the runtime container needs no Hugging Face network
# access -- see worker/Dockerfile). Overridable via env for local testing
# against a plain snapshot_download cache.
WHISPER_MODEL = os.environ.get("TAMLIL_WHISPER_MODEL", "ivrit-ai/whisper-large-v3-turbo-ct2")
DIARIZATION_MODEL = os.environ.get("TAMLIL_DIARIZATION_MODEL", "ivrit-ai/pyannote-speaker-diarization-3.1")


def resolve_device() -> str:
    """'cuda' when a GPU is present (the SageMaker ml.g5.xlarge deploy
    target), else 'cpu' (local validation -- no CUDA on the dev Mac).
    TAMLIL_DEVICE overrides for tests/debugging."""
    override = os.environ.get("TAMLIL_DEVICE")
    if override:
        return override
    return "cuda" if torch.cuda.is_available() else "cpu"


# Lazily-loaded singletons: SageMaker keeps the container warm across
# invocations on the same instance, so loading the (large) models once and
# reusing them matters for latency -- reloading per-request would redo the
# multi-second model-load work on every job.
_whisper_model: WhisperModel | None = None
_diarization_pipeline: Pipeline | None = None
_loaded_device: str | None = None
_loaded_diar_device: str | None = None


def _get_whisper_model(device: str) -> WhisperModel:
    global _whisper_model, _loaded_device
    if _whisper_model is None or _loaded_device != device:
        compute_type = "float16" if device == "cuda" else "int8"
        _whisper_model = WhisperModel(WHISPER_MODEL, device=device, compute_type=compute_type)
        _loaded_device = device
    return _whisper_model


def _get_diarization_pipeline(device: str) -> Pipeline:
    global _diarization_pipeline, _loaded_diar_device
    # Mirrors _get_whisper_model's device-change guard above: without
    # tracking _loaded_diar_device, a device switch (e.g. resolve_device()
    # returning something new, or a test override) would keep reusing a
    # pipeline already .to()'d onto the OLD device instead of reloading it
    # onto the new one.
    if _diarization_pipeline is None or _loaded_diar_device != device:
        _diarization_pipeline = Pipeline.from_pretrained(DIARIZATION_MODEL)
        _diarization_pipeline.to(torch.device(device))
        _loaded_diar_device = device
    return _diarization_pipeline


class DurationExceeded(Exception):
    """Raised by check_duration_guard when the source audio is longer than
    the job's maxHours. serve.py turns this into a status:'failed'
    recordings.json entry (the duration guard from the design spec)."""

    def __init__(self, duration_seconds: float, max_hours: float):
        self.duration_seconds = duration_seconds
        self.max_hours = max_hours
        super().__init__(f"exceeds {max_hours:g}h")


def probe_duration_seconds(path: Path) -> float:
    """ffprobe the real duration of `path` in seconds."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        check=True, capture_output=True, text=True,
    )
    return float(out.stdout.strip())


def check_duration_guard(path: Path, max_hours: float) -> float:
    """Returns the real duration (seconds) if within budget, else raises
    DurationExceeded. `max_hours` is per-job (quotas.max_hours(user) at the
    time the backend enqueued it -- float('inf') for unlimited users, so
    this guard is a no-op for them)."""
    duration = probe_duration_seconds(path)
    if duration > max_hours * 3600:
        raise DurationExceeded(duration, max_hours)
    return duration


def convert_to_wav(src_path: Path, dst_path: Path) -> None:
    """ffmpeg -> 16 kHz mono wav, the format faster-whisper/pyannote expect."""
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(src_path), "-ac", "1", "-ar", "16000", str(dst_path)],
        check=True, capture_output=True, text=True,
    )


def transcribe_audio(wav_path: Path, device: str | None = None) -> list[dict]:
    """Run faster-whisper on `wav_path`. Returns a list of
    {start, end, text, avg_logprob} segment dicts (avg_logprob feeds
    merge.logprob_to_confidence). word_timestamps=True is requested per the
    pipeline spec (enables future word-level use); segment-level start/end
    is what feeds the speaker merge, matching the granularity
    server/convert_fixtures.py's whisper.cpp-stdout parser also produced."""
    device = device or resolve_device()
    model = _get_whisper_model(device)
    segments, _info = model.transcribe(
        str(wav_path), language="he", word_timestamps=True,
    )
    return [
        {"start": s.start, "end": s.end, "text": s.text, "avg_logprob": s.avg_logprob}
        for s in segments
    ]


def diarize_audio(wav_path: Path, device: str | None = None) -> list[dict]:
    """Run pyannote diarization on `wav_path`. Returns a list of
    {start, end, speaker} segment dicts (merge.assign_speakers' `dsegs`)."""
    device = device or resolve_device()
    pipeline = _get_diarization_pipeline(device)
    diarization = pipeline(str(wav_path))
    return [
        {"start": turn.start, "end": turn.end, "speaker": speaker}
        for turn, _track, speaker in diarization.itertracks(yield_label=True)
    ]


def run_pipeline(audio_path: Path, device: str | None = None) -> dict:
    """ffmpeg -> faster-whisper -> pyannote -> merge. `audio_path` is
    already-downloaded source audio in whatever format was uploaded (ffmpeg
    reads all of m4a/mp3/wav/ogg/opus). The duration guard is the caller's
    responsibility (serve.py checks it BEFORE calling this, against the
    original file -- no point transcoding/transcribing an over-quota file).
    Returns a transcript dict matching the app's schema
    ({version, speakers, segments})."""
    device = device or resolve_device()
    wav_path = audio_path.parent / (audio_path.stem + ".16k.wav")
    convert_to_wav(audio_path, wav_path)
    try:
        whisper_segments = transcribe_audio(wav_path, device=device)
        diar_segments = diarize_audio(wav_path, device=device)
    finally:
        wav_path.unlink(missing_ok=True)
    return build_transcript(whisper_segments, diar_segments)
