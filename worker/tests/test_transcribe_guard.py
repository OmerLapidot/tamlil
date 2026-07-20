"""Duration guard unit tests -- mock ffprobe (via subprocess.run /
probe_duration_seconds) so these run fast with no real audio/ffmpeg
dependency, matching the brief's "mock ffprobe > limit -> failed" ask."""
import subprocess
from pathlib import Path

import pytest

import transcribe
from transcribe import DurationExceeded, check_duration_guard, probe_duration_seconds


def test_probe_duration_seconds_parses_ffprobe_stdout(monkeypatch):
    captured = {}

    def fake_run(cmd, check, capture_output, text):
        captured["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout="125.340000\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert probe_duration_seconds(Path("clip.wav")) == pytest.approx(125.34)
    assert captured["cmd"][0] == "ffprobe"


def test_check_duration_guard_within_budget_returns_real_duration(monkeypatch):
    monkeypatch.setattr(transcribe, "probe_duration_seconds", lambda p: 3600.0)  # 1h
    assert check_duration_guard(Path("x"), max_hours=2.0) == 3600.0


def test_check_duration_guard_over_budget_raises_duration_exceeded(monkeypatch):
    monkeypatch.setattr(transcribe, "probe_duration_seconds", lambda p: 3 * 3600.0)  # 3h > 2h cap
    with pytest.raises(DurationExceeded) as exc_info:
        check_duration_guard(Path("x"), max_hours=2.0)
    assert exc_info.value.duration_seconds == 3 * 3600.0
    assert str(exc_info.value) == "exceeds 2h"


def test_check_duration_guard_error_message_matches_default_quota_wording(monkeypatch):
    # TAMLIL_QUOTA_MAX_HOURS default is 2 -- the design doc's literal
    # expected error string for the common case is "exceeds 2h".
    monkeypatch.setattr(transcribe, "probe_duration_seconds", lambda p: 7300.0)
    with pytest.raises(DurationExceeded, match=r"^exceeds 2h$"):
        check_duration_guard(Path("x"), max_hours=2.0)


def test_check_duration_guard_at_exact_boundary_is_allowed(monkeypatch):
    monkeypatch.setattr(transcribe, "probe_duration_seconds", lambda p: 2 * 3600.0)  # exactly 2h
    assert check_duration_guard(Path("x"), max_hours=2.0) == 2 * 3600.0


def test_check_duration_guard_unlimited_user_never_raises(monkeypatch):
    monkeypatch.setattr(transcribe, "probe_duration_seconds", lambda p: 999 * 3600.0)
    assert check_duration_guard(Path("x"), max_hours=float("inf")) == 999 * 3600.0


def test_resolve_device_env_override(monkeypatch):
    monkeypatch.setenv("TAMLIL_DEVICE", "cpu")
    assert transcribe.resolve_device() == "cpu"


def test_resolve_device_falls_back_to_cpu_without_cuda(monkeypatch):
    monkeypatch.delenv("TAMLIL_DEVICE", raising=False)
    monkeypatch.setattr(transcribe.torch.cuda, "is_available", lambda: False)
    assert transcribe.resolve_device() == "cpu"
