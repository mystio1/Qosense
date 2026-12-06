"""Model 2 features: nothing from the future, nothing a real gateway cannot see."""

from __future__ import annotations

import math
import random

import pytest

from ml.model2.features import (
    FEATURE_NAMES,
    OBSERVABLE_COLUMNS,
    assert_no_privileged_names,
    build_all,
    build_features,
    feature_spec_key,
)

PRIVILEGED = {
    "bq_down_packets": 0.0,
    "bottleneck_download_queue": 0.0,
    "configured_download_mbps": 100.0,
    "base_rtt_ms": 18.0,
    "loss_percent_configured": 0.0,
    "scenario_id": "iso_during_call",
    "event_marker": None,
    "seed": 7,
}


def _rows(n: int = 40, seed: int = 1) -> list[dict]:  # type: ignore[type-arg]
    rng = random.Random(seed)
    rows = []
    for t in range(n):
        rows.append({
            "elapsed_seconds": float(t),
            "added_delay_ms": rng.uniform(0, 80) if t % 9 else None,
            "jitter_ms": rng.uniform(0, 10),
            "packet_loss_percent": rng.choice([0.0, 0.0, 0.5]),
            "active_flows": rng.randint(2, 7),
            "usable_capacity_mbps": 90.0,
            "capacity_usable": t % 7 != 0,
            "down_offered_mbps": rng.uniform(40, 100),
            "down_served_mbps": rng.uniform(30, 95),
            "up_offered_mbps": rng.uniform(1, 3),
            "up_served_mbps": rng.uniform(1, 3),
            "down_gateway_queue_percent": rng.uniform(0, 30),
            "up_gateway_queue_percent": 0.0,
            "down_dropped_packets": t * 3,
            "policy_id": f"policy-{t // 10}",
            "shaping_installed": t > 5,
            **PRIVILEGED,
        })
    return rows


def _same(a: dict, b: dict) -> bool:  # type: ignore[type-arg]
    return all(
        (math.isnan(a[k]) and math.isnan(b[k])) or a[k] == b[k] for k in FEATURE_NAMES
    )


class TestNoFutureData:
    @pytest.mark.parametrize("t", [0, 1, 5, 17, 38])
    def test_changing_everything_after_t_changes_nothing_at_t(self, t: int) -> None:
        rows = _rows()
        before = build_features(rows, t)
        rng = random.Random(99)
        for row in rows[t + 1 :]:
            for key in row:
                if isinstance(row[key], float):
                    row[key] = rng.uniform(-1e3, 1e3)
            row["policy_id"] = "policy-future"
        assert _same(before, build_features(rows, t))


class TestNoPrivilegedData:
    def test_privileged_columns_cannot_reach_a_feature(self) -> None:
        rows = _rows()
        baseline = build_all(rows)
        rng = random.Random(5)
        for row in rows:
            for key in PRIVILEGED:
                row[key] = rng.uniform(0, 1e4)
        for t, features in enumerate(build_all(rows)):
            assert _same(baseline[t], features), t

    def test_no_feature_or_input_is_named_after_privileged_or_label_data(self) -> None:
        assert_no_privileged_names(FEATURE_NAMES)
        assert_no_privileged_names(OBSERVABLE_COLUMNS)
        with pytest.raises(ValueError):
            assert_no_privileged_names(["delay_now", "bottleneck_queue"])
        with pytest.raises(ValueError):
            assert_no_privileged_names(["onset_in_5s"])


class TestDefinitions:
    def _ramp(self) -> list[dict]:  # type: ignore[type-arg]
        return [
            {
                "elapsed_seconds": float(t),
                "added_delay_ms": 2.0 * t,
                "jitter_ms": 1.0,
                "packet_loss_percent": 0.0,
                "active_flows": 3 + (t >= 8),
                "usable_capacity_mbps": 100.0,
                "capacity_usable": True,
                "down_offered_mbps": 60.0,
                "down_served_mbps": 50.0,
                "up_offered_mbps": 2.0,
                "up_served_mbps": 2.0,
                "down_gateway_queue_percent": float(t),
                "up_gateway_queue_percent": 0.0,
                "down_dropped_packets": 10 * t,
                "policy_id": "policy-a" if t < 6 else "policy-b",
                "shaping_installed": True,
            }
            for t in range(12)
        ]

    def test_slopes_are_per_second(self) -> None:
        f = build_features(self._ramp(), 11)
        assert f["delay_slope_5s"] == pytest.approx(2.0)
        assert f["delay_slope_10s"] == pytest.approx(2.0)
        assert f["gateway_down_queue_growth_5s"] == pytest.approx(1.0)

    def test_utilisation_uses_the_controllers_own_estimate(self) -> None:
        f = build_features(self._ramp(), 11)
        assert f["down_utilisation_est"] == pytest.approx(0.5)
        assert f["down_backlog_now"] == pytest.approx(10.0)

    def test_an_unusable_capacity_estimate_gives_no_utilisation(self) -> None:
        rows = self._ramp()
        rows[11]["capacity_usable"] = False
        assert math.isnan(build_features(rows, 11)["down_utilisation_est"])

    def test_policy_age_and_flow_arrivals(self) -> None:
        f = build_features(self._ramp(), 11)
        assert f["seconds_since_policy_change"] == pytest.approx(5.0)
        assert f["flow_arrivals_5s"] == pytest.approx(1.0)
        assert f["down_drops_per_second_5s"] == pytest.approx(10.0)

    def test_a_missing_probe_is_nan_never_zero(self) -> None:
        rows = self._ramp()
        rows[11]["added_delay_ms"] = None
        assert math.isnan(build_features(rows, 11)["delay_now"])


def test_the_feature_spec_key_covers_every_name() -> None:
    assert len(feature_spec_key()) == 16
    assert len(FEATURE_NAMES) == len(set(FEATURE_NAMES))
