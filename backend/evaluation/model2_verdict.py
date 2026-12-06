"""Is Model 2 worth keeping? The rule, applied to the published LIVE runs.

The rule was fixed before Mode 4 was measured (ROUND_MAPPING.md, Round 2
item 6): Model 2 is kept only if Mode 4 lowers the 95th-percentile added delay
of calls and games compared with Mode 3, with the 95% bootstrap interval of the
paired (same seed) difference excluding zero, over at least ``MIN_PAIRED_SEEDS``
seeds per scenario. Otherwise QoSense ships Mode 3.

Both ``docs/RESULTS.md`` and ``GET /api/v1/results/live`` use this one
function, so the document and the dashboard cannot disagree. It only reads
recorded numbers; nothing is estimated.
"""

from __future__ import annotations

import random
import statistics
from typing import Any

MIN_PAIRED_SEEDS = 10
BOOTSTRAP_DRAWS = 5000
METRIC = "added_delay_p95_ms"


def _by_seed(runs: list[dict[str, Any]], scenario_id: str, mode: str) -> dict[int, float]:
    return {
        r["seed"]: float(r[METRIC])
        for r in runs
        if r.get("scenario_id") == scenario_id
        and r.get("mode") == mode
        and r.get("status") == "COMPLETED"
        and r.get(METRIC) is not None
        # An A/A copy measures the testbed's noise; pair the main run only.
        and not r.get("aa_replicate")
    }


def _median_interval(values: list[float]) -> tuple[float, float]:
    rng = random.Random(0)
    medians = sorted(
        statistics.median(rng.choices(values, k=len(values))) for _ in range(BOOTSTRAP_DRAWS)
    )
    return medians[int(0.025 * BOOTSTRAP_DRAWS)], medians[int(0.975 * BOOTSTRAP_DRAWS) - 1]


def model2_verdict(live: dict[str, Any]) -> dict[str, Any] | None:
    """The verdict on Model 2, or None when Mode 4 was not measured."""
    runs = live.get("runs", [])
    if not any(r.get("mode") == "FULL_QOSENSE" for r in runs):
        return None
    scenario_ids = list(live.get("summary", {})) or sorted({r["scenario_id"] for r in runs})
    scenarios = []
    for sid in scenario_ids:
        m3 = _by_seed(runs, sid, "CLASSIFIER_ONLY")
        m4 = _by_seed(runs, sid, "FULL_QOSENSE")
        diffs = [m4[seed] - m3[seed] for seed in sorted(set(m3) & set(m4))]
        if not diffs:
            scenarios.append({"scenario_id": sid, "paired_seeds": 0, "mode_4_better": False})
            continue
        low, high = _median_interval(diffs)
        scenarios.append(
            {
                "scenario_id": sid,
                "paired_seeds": len(diffs),
                # Mode 4 minus Mode 3: negative means Mode 4 had less delay.
                "median_difference_ms": round(statistics.median(diffs), 2),
                "interval_ms": [round(low, 2), round(high, 2)],
                "mode_4_better": high < 0 and len(diffs) >= MIN_PAIRED_SEEDS,
            }
        )
    return {
        "metric": METRIC,
        "min_paired_seeds": MIN_PAIRED_SEEDS,
        "model_2_kept": all(s["mode_4_better"] for s in scenarios),
        "scenarios": scenarios,
    }
