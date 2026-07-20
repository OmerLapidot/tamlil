import quotas


def test_default_max_recordings_is_2(monkeypatch):
    monkeypatch.delenv("TAMLIL_QUOTA_MAX_RECORDINGS", raising=False)
    assert quotas.max_recordings("guest") == 2


def test_default_max_hours_is_2(monkeypatch):
    monkeypatch.delenv("TAMLIL_QUOTA_MAX_HOURS", raising=False)
    assert quotas.max_hours("guest") == 2.0


def test_owner_unlimited_by_default(monkeypatch):
    monkeypatch.delenv("TAMLIL_QUOTA_UNLIMITED", raising=False)
    assert quotas.max_recordings("owner") is None
    assert quotas.max_hours("owner") == float("inf")


def test_guest_is_not_unlimited_by_default(monkeypatch):
    monkeypatch.delenv("TAMLIL_QUOTA_UNLIMITED", raising=False)
    assert quotas.max_recordings("guest") == 2
    assert quotas.max_hours("guest") == 2.0


def test_max_recordings_env_override(monkeypatch):
    monkeypatch.setenv("TAMLIL_QUOTA_MAX_RECORDINGS", "5")
    assert quotas.max_recordings("guest") == 5


def test_max_hours_env_override(monkeypatch):
    monkeypatch.setenv("TAMLIL_QUOTA_MAX_HOURS", "3.5")
    assert quotas.max_hours("guest") == 3.5


def test_unlimited_list_env_override(monkeypatch):
    monkeypatch.setenv("TAMLIL_QUOTA_UNLIMITED", "guest,dana")
    assert quotas.max_recordings("guest") is None
    assert quotas.max_recordings("dana") is None
    # owner is no longer unlimited once the env var overrides the default list.
    assert quotas.max_recordings("owner") == 2


def test_unlimited_list_is_whitespace_tolerant(monkeypatch):
    monkeypatch.setenv("TAMLIL_QUOTA_UNLIMITED", " guest , dana ")
    assert quotas.max_recordings("guest") is None
    assert quotas.max_recordings("dana") is None
