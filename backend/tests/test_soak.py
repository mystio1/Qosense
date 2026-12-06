"""The soak test's verdict: growth, leftovers and stuck leases are caught."""

from __future__ import annotations

import sys
from typing import Any

from evaluation.keep_awake import keep_awake
from evaluation.soak import backend_rss_mb, verdict


def _sample(i: int, **changes: Any) -> dict[str, Any]:
    row = {
        "elapsed_minutes": round(2.2 * (i + 1), 2),
        "run_status": "COMPLETED",
        "backend_rss_mb": 300.0,
        "agent_rss_mb": 80.0,
        "agent_open_fds": 40,
        "agent_threads": 9,
        "agent_child_processes": 4,
        "shaping_left": False,
        "leases_still_active": 0,
        "watchdog_recoveries": 0,
    }
    row.update(changes)
    return row


def _steady(n: int = 12) -> list[dict[str, Any]]:
    return [_sample(i) for i in range(n)]


def test_a_steady_hour_passes() -> None:
    result = verdict(_steady())
    assert result["passed"] is True
    assert result["checks"]["backend_rss_mb_growth"]["value"] == 0


def test_start_up_cost_is_not_growth() -> None:
    """Loading models in the first run is not a leak; only later growth counts."""
    samples = _steady()
    samples[0]["backend_rss_mb"] = 150.0
    assert verdict(samples)["checks"]["backend_rss_mb_growth"]["passed"] is True


def test_steady_memory_growth_fails() -> None:
    samples = [_sample(i, agent_rss_mb=80.0 + 5.0 * i) for i in range(12)]
    check = verdict(samples)["checks"]["agent_rss_mb_growth"]
    assert check["passed"] is False
    assert check["value"] == 45.0


def test_generators_left_behind_fail() -> None:
    samples = [_sample(i, agent_child_processes=4 + i) for i in range(12)]
    assert verdict(samples)["checks"]["agent_child_processes_growth"]["passed"] is False


def test_leftover_shaping_fails() -> None:
    samples = _steady()
    samples[5]["shaping_left"] = True
    result = verdict(samples)
    assert result["checks"]["leftover_shaping"]["value"] == 1
    assert result["passed"] is False


def test_a_lease_still_active_after_its_run_fails() -> None:
    samples = _steady()
    samples[3]["leases_still_active"] = 1
    assert verdict(samples)["checks"]["stuck_leases"]["passed"] is False


def test_a_watchdog_recovery_fails() -> None:
    samples = _steady()
    for row in samples[6:]:
        row["watchdog_recoveries"] = 1
    assert verdict(samples)["checks"]["watchdog_recoveries"]["value"] == 1
    assert verdict(samples)["passed"] is False


def test_an_invalid_run_is_counted() -> None:
    samples = _steady()
    samples[2]["run_status"] = "INVALID_INFRASTRUCTURE"
    assert verdict(samples)["checks"]["invalid_runs"]["value"] == 1


def test_too_few_samples_cannot_pass() -> None:
    result = verdict(_steady(2))
    assert result["checks"]["backend_rss_mb_growth"]["passed"] is None
    assert result["passed"] is False


def test_backend_memory_is_readable_here() -> None:
    # Windows and Linux are where the soak runs: there the reading must work,
    # or the memory check could never pass.
    rss = backend_rss_mb()
    if sys.platform == "win32" or sys.platform.startswith("linux"):
        assert rss is not None and rss > 1.0
    else:
        assert rss is None or rss > 1.0


def test_warmup_samples_are_not_counted_as_growth() -> None:
    # Memory rises while the backend's window of kept runs fills, then stays.
    samples = _steady(12)
    for index, sample in enumerate(samples):
        sample["backend_rss_mb"] = 200.0 + 20.0 * min(index, 4)
    assert verdict(samples)["checks"]["backend_rss_mb_growth"]["passed"] is False
    assert verdict(samples, warmup=4)["checks"]["backend_rss_mb_growth"]["value"] == 0


def test_a_computer_that_slept_fails_the_soak() -> None:
    # 6 December 2026: one run took six hours because the laptop slept.
    samples = _steady(12)
    for sample in samples[6:]:
        sample["elapsed_minutes"] += 373.0
    check = verdict(samples)["checks"]["computer_stayed_awake"]
    assert check["passed"] is False
    assert check["value"] > 300


def test_a_steady_soak_stayed_awake() -> None:
    assert verdict(_steady(12))["checks"]["computer_stayed_awake"]["passed"] is True


def test_keep_awake_is_accepted_on_windows() -> None:
    with keep_awake() as accepted:
        assert accepted is (sys.platform == "win32")
