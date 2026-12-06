"""Model 2 input features: past-only, gateway-observable only.

Two rules are enforced in code, not left to convention:

1. **Past only.** The features at tick ``t`` are computed from ticks ``≤ t``.
   ``tests/test_model2_features.py`` changes every value after ``t`` and
   checks that nothing at ``t`` moves.
2. **Observable only.** Rows are projected onto :data:`OBSERVABLE_COLUMNS`
   before anything is computed, so a privileged laboratory value (the
   emulated provider's queues, configured link rate, base delay, loss, the
   scenario, the event schedule) cannot reach a feature even if a row carries
   it. The tests add such columns with random values and check that nothing
   changes.

Every feature is something a real home gateway could compute: its own probe,
its own interface counters and queues, its capacity estimate and its own
policy state. A missing measurement is ``nan``, never zero.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping, Sequence
from typing import Any

# Per-tick values the controller itself had. Anything else in a row is ignored.
OBSERVABLE_COLUMNS = (
    "elapsed_seconds",
    "added_delay_ms",
    "jitter_ms",
    "packet_loss_percent",
    "active_flows",
    "usable_capacity_mbps",
    "capacity_usable",
    "down_offered_mbps",
    "down_served_mbps",
    "up_offered_mbps",
    "up_served_mbps",
    "down_gateway_queue_percent",
    "up_gateway_queue_percent",
    "down_dropped_packets",
    "policy_id",
    "shaping_installed",
)

# Names that must never appear among feature inputs or outputs.
PRIVILEGED_MARKERS = (
    "bottleneck",
    "bq_",
    "configured",
    "base_rtt",
    "netem",
    "impairment",
    "event",
    "scenario",
    "seed",
    "truth",
    "label",
    "onset",
    "true_",
    "utilisation_true",
)

FEATURE_NAMES: list[str] = [
    "delay_now",
    "delay_mean_5s",
    "delay_max_10s",
    "delay_slope_5s",
    "delay_slope_10s",
    "jitter_now",
    "jitter_mean_10s",
    "loss_mean_10s",
    "down_served_now",
    "down_served_slope_5s",
    "up_served_now",
    "down_backlog_now",
    "down_backlog_mean_5s",
    "down_utilisation_est",
    "down_utilisation_slope_5s",
    "gateway_down_queue_now",
    "gateway_down_queue_growth_5s",
    "gateway_up_queue_now",
    "down_drops_per_second_5s",
    "active_flows_now",
    "flow_arrivals_5s",
    "shaping_installed",
    "seconds_since_policy_change",
]
FEATURE_SPEC_VERSION = "m2-features-v1"
SINCE_CHANGE_CAP_SECONDS = 120.0
NAN = float("nan")


def feature_spec_key() -> str:
    """Hash of the version and names; a model is only valid for this exact list."""
    blob = FEATURE_SPEC_VERSION + "|" + ",".join(FEATURE_NAMES)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _observable(row: Mapping[str, Any]) -> dict[str, Any]:
    return {key: row.get(key) for key in OBSERVABLE_COLUMNS}


def _num(value: Any) -> float:
    if value is None:
        return NAN
    try:
        number = float(value)
    except (TypeError, ValueError):
        return NAN
    return number if math.isfinite(number) else NAN


def _window(rows: list[dict[str, Any]], t: int, seconds: float) -> list[dict[str, Any]]:
    """Rows from the last ``seconds`` up to and including tick ``t``."""
    now = _num(rows[t]["elapsed_seconds"])
    out = []
    for row in rows[: t + 1]:
        at = _num(row["elapsed_seconds"])
        if not math.isnan(now) and not math.isnan(at) and now - at < seconds:
            out.append(row)
    return out


def _values(rows: list[dict[str, Any]], key: str) -> list[tuple[float, float]]:
    pairs = []
    for row in rows:
        x, y = _num(row["elapsed_seconds"]), _num(row[key])
        if not math.isnan(x) and not math.isnan(y):
            pairs.append((x, y))
    return pairs


def _mean(pairs: list[tuple[float, float]]) -> float:
    return sum(y for _, y in pairs) / len(pairs) if pairs else NAN


def _slope(pairs: list[tuple[float, float]]) -> float:
    """Least-squares slope per second; ``nan`` without two distinct times."""
    if len(pairs) < 2:
        return NAN
    mx = sum(x for x, _ in pairs) / len(pairs)
    my = sum(y for _, y in pairs) / len(pairs)
    sxx = sum((x - mx) ** 2 for x, _ in pairs)
    if sxx == 0:
        return NAN
    return sum((x - mx) * (y - my) for x, y in pairs) / sxx


def _utilisation(row: dict[str, Any]) -> float:
    if not row.get("capacity_usable"):
        return NAN
    capacity, served = _num(row["usable_capacity_mbps"]), _num(row["down_served_mbps"])
    if math.isnan(capacity) or capacity <= 0 or math.isnan(served):
        return NAN
    return served / capacity


def _backlog(row: dict[str, Any]) -> float:
    offered, served = _num(row["down_offered_mbps"]), _num(row["down_served_mbps"])
    if math.isnan(offered) or math.isnan(served):
        return NAN
    return max(0.0, offered - served)


def build_features(rows: Sequence[Mapping[str, Any]], t: int) -> dict[str, float]:
    """The feature vector at tick ``t``, from ticks ``≤ t`` and observable columns only."""
    past = [_observable(row) for row in rows[: t + 1]]
    now = past[t]
    last5, last10 = _window(past, t, 5.0), _window(past, t, 10.0)

    with_util = [
        {**row, "_util": _utilisation(row), "_backlog": _backlog(row)} for row in last5
    ]
    arrivals = NAN
    flows = _values(last5, "active_flows")
    if flows:
        steps = zip(flows, flows[1:], strict=False)
        arrivals = float(sum(max(0.0, b - a) for (_, a), (_, b) in steps))

    drops = _values(last5, "down_dropped_packets")
    drop_rate = NAN
    if len(drops) >= 2 and drops[-1][0] > drops[0][0]:
        drop_rate = max(0.0, drops[-1][1] - drops[0][1]) / (drops[-1][0] - drops[0][0])

    since_change = NAN
    elapsed_now = _num(now["elapsed_seconds"])
    if now.get("policy_id") is not None and not math.isnan(elapsed_now):
        since_change = 0.0
        for row in reversed(past):
            if row.get("policy_id") != now["policy_id"]:
                break
            since_change = elapsed_now - _num(row["elapsed_seconds"])
        since_change = min(since_change, SINCE_CHANGE_CAP_SECONDS)

    features = {
        "delay_now": _num(now["added_delay_ms"]),
        "delay_mean_5s": _mean(_values(last5, "added_delay_ms")),
        "delay_max_10s": max((y for _, y in _values(last10, "added_delay_ms")), default=NAN),
        "delay_slope_5s": _slope(_values(last5, "added_delay_ms")),
        "delay_slope_10s": _slope(_values(last10, "added_delay_ms")),
        "jitter_now": _num(now["jitter_ms"]),
        "jitter_mean_10s": _mean(_values(last10, "jitter_ms")),
        "loss_mean_10s": _mean(_values(last10, "packet_loss_percent")),
        "down_served_now": _num(now["down_served_mbps"]),
        "down_served_slope_5s": _slope(_values(last5, "down_served_mbps")),
        "up_served_now": _num(now["up_served_mbps"]),
        "down_backlog_now": _backlog(now),
        "down_backlog_mean_5s": _mean(_values(with_util, "_backlog")),
        "down_utilisation_est": _utilisation(now),
        "down_utilisation_slope_5s": _slope(_values(with_util, "_util")),
        "gateway_down_queue_now": _num(now["down_gateway_queue_percent"]),
        "gateway_down_queue_growth_5s": _slope(_values(last5, "down_gateway_queue_percent")),
        "gateway_up_queue_now": _num(now["up_gateway_queue_percent"]),
        "down_drops_per_second_5s": drop_rate,
        "active_flows_now": _num(now["active_flows"]),
        "flow_arrivals_5s": arrivals,
        "shaping_installed": 1.0 if now.get("shaping_installed") else 0.0,
        "seconds_since_policy_change": since_change,
    }
    assert list(features) == FEATURE_NAMES
    return features


def build_all(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, float]]:
    return [build_features(rows, t) for t in range(len(rows))]


def assert_no_privileged_names(names: Sequence[str]) -> None:
    leaked = [n for n in names if any(marker in n.lower() for marker in PRIVILEGED_MARKERS)]
    if leaked:
        raise ValueError(f"Privileged or label-derived names among inputs: {leaked}")


assert_no_privileged_names(FEATURE_NAMES)
assert_no_privileged_names(OBSERVABLE_COLUMNS)
