"""B0: the deterministic early-warning rule Model 2 must beat.

Raise an alarm when delay is climbing while the link is already busy, or when
a new flow arrives on a busy link. Both read only features a real gateway has
(``ml.model2.features``). The thresholds are tuned on validation runs by a
written rule (most events caught within a false-alarm budget) and then frozen;
the test batch is never used to choose them.

If LightGBM cannot beat this, Model 2 is not worth shipping, and that is a
result to report, not hide.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from ml.model2.labels import Episode
from ml.model2.metrics import EventMetrics, event_metrics


@dataclass(frozen=True)
class B0Params:
    delay_slope_ms_per_s: float = 2.0  # s1
    busy_utilisation: float = 0.85  # u1
    busy_on_arrival: float = 0.7  # u2


def _value(features: Mapping[str, float], key: str) -> float:
    value = features.get(key, math.nan)
    return math.nan if value is None else float(value)


def b0_score(features: Mapping[str, float], params: B0Params) -> float:
    """A score in [0, 1] whose threshold at 1.0 is exactly the B0 alarm rule.

    Missing inputs count as no evidence, so a gap never raises an alarm.
    """
    slope = _value(features, "delay_slope_5s")
    util = _value(features, "down_utilisation_est")
    arrivals = _value(features, "flow_arrivals_5s")
    if math.isnan(util):
        return 0.0
    rising = 0.0 if math.isnan(slope) else max(0.0, slope) / params.delay_slope_ms_per_s
    climbing_and_busy = min(1.0, rising) * min(1.0, util / params.busy_utilisation)
    arrival_on_busy = (
        min(1.0, util / params.busy_on_arrival)
        if not math.isnan(arrivals) and arrivals > 0
        else 0.0
    )
    return max(climbing_and_busy, arrival_on_busy)


def b0_alarm(features: Mapping[str, float], params: B0Params) -> bool:
    return b0_score(features, params) >= 1.0


@dataclass(frozen=True)
class RunForTuning:
    features: Sequence[Mapping[str, float]]
    episodes: Sequence[Episode]


def _rank(metrics: EventMetrics) -> tuple[float, float]:
    return (metrics.event_recall or 0.0, -(metrics.false_alarms_per_hour or 0.0))


def tune_b0(
    validation: Iterable[RunForTuning],
    horizon: int,
    max_false_alarms_per_hour: float,
    grid: Mapping[str, Sequence[float]] | None = None,
) -> tuple[B0Params, EventMetrics] | None:
    """Most events caught within the false-alarm budget; ties go to fewer alarms.

    Returns ``None`` when no setting meets the budget, rather than relaxing
    the budget after the fact.
    """
    runs = list(validation)
    grid = grid or {
        "delay_slope_ms_per_s": (1.0, 2.0, 4.0, 8.0),
        "busy_utilisation": (0.7, 0.8, 0.85, 0.9, 0.95),
        "busy_on_arrival": (0.5, 0.7, 0.9, 1.1),
    }
    best: tuple[B0Params, EventMetrics] | None = None
    for values in itertools.product(*grid.values()):
        params = B0Params(**dict(zip(grid.keys(), values, strict=True)))
        pooled = EventMetrics()
        for run in runs:
            alarms = [b0_alarm(f, params) for f in run.features]
            pooled = pooled.merge(event_metrics(alarms, run.episodes, horizon))
        rate = pooled.false_alarms_per_hour
        if rate is None or rate > max_false_alarms_per_hour:
            continue
        if best is None or _rank(pooled) > _rank(best[1]):
            best = (params, pooled)
    return best
