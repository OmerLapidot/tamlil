"""Per-user upload quota policy (sub-project 2 / Phase A).

Env-driven so ops can tune limits without a code change; see
docs/superpowers/specs/2026-07-14-upload-transcription-design.md
("Quota policy") for the product decision this implements: default 2
recordings x <=2h each, `owner` unlimited.

Env vars are read on every call (not cached at import) so tests can
monkeypatch them per-case and so a running process picks up an updated
config without a restart being required for correctness in tests.
"""

import os

_DEFAULT_MAX_RECORDINGS = 2
_DEFAULT_MAX_HOURS = 2.0
_DEFAULT_UNLIMITED = "owner"


def _unlimited_users() -> set[str]:
    raw = os.environ.get("TAMLIL_QUOTA_UNLIMITED", _DEFAULT_UNLIMITED)
    return {u.strip() for u in raw.split(",") if u.strip()}


def max_recordings(user: str) -> int | None:
    """Max ready|processing recordings this user may hold at once.

    None means unlimited (never gate on count)."""
    if user in _unlimited_users():
        return None
    return int(os.environ.get("TAMLIL_QUOTA_MAX_RECORDINGS", _DEFAULT_MAX_RECORDINGS))


def max_hours(user: str) -> float:
    """Max duration (hours) allowed per recording.

    Enforced by the Phase B GPU worker (ffprobe), not at presign time.
    Unlimited users get float('inf') -- still a plain float per the
    signature, so callers never need a None-check here."""
    if user in _unlimited_users():
        return float("inf")
    return float(os.environ.get("TAMLIL_QUOTA_MAX_HOURS", _DEFAULT_MAX_HOURS))
