"""The agent keeps a bounded history of snapshots and applied policies.

Found by the one-hour soak test (6 December 2026): both grew by one entry per
policy change and were never trimmed.
"""

from __future__ import annotations

import pytest

from agent import enforcement
from agent.enforcement import KEEP_RECENT, _remember


def test_only_the_most_recent_entries_are_kept() -> None:
    store: dict[str, int] = {}
    for n in range(KEEP_RECENT * 3):
        _remember(store, f"policy-{n:04d}", n)
    assert len(store) == KEEP_RECENT
    assert next(iter(store)) == f"policy-{KEEP_RECENT * 2:04d}"
    assert list(store)[-1] == f"policy-{KEEP_RECENT * 3 - 1:04d}"


def test_a_reapplied_policy_becomes_the_newest() -> None:
    # A restore rebuilds the newest applied request, so order must follow
    # the order of application, not of first appearance.
    store: dict[str, str] = {}
    _remember(store, "policy-a", "first")
    _remember(store, "policy-b", "second")
    _remember(store, "policy-a", "again")
    assert list(store) == ["policy-b", "policy-a"]
    assert store["policy-a"] == "again"


def test_snapshots_stay_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    class Empty:
        class_rates_mbps: dict[str, float] = {}

    monkeypatch.setattr(enforcement, "read_state", lambda interface: Empty())
    monkeypatch.setattr(enforcement, "_SNAPSHOTS", {})
    taken = [enforcement.take_snapshot().snapshot_id for _ in range(KEEP_RECENT * 2)]
    assert len(enforcement._SNAPSHOTS) == KEEP_RECENT
    assert taken[-1] in enforcement._SNAPSHOTS
    assert taken[0] not in enforcement._SNAPSHOTS
