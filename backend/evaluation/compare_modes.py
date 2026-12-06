"""Repeated, paired comparison of QoS modes on identical scenarios and seeds.

Classification accuracy does not show that a controller improves anything. The
case study asks for the model to improve a *measurable outcome* against a
deterministic baseline, so this runs the full controller — observer,
classifier, capacity estimator, policy engine, Safety Guard, enforcement and
verification — in each mode, and measures what a household would feel.

Design
------
* **Same inputs across modes.** Each scenario and seed runs once per mode.
  Mode 2 and Mode 3 differ only in where traffic classes come from.
* **Paired comparison.** Mode 3 is compared with Mode 2 run by run, on the same
  scenario and seed, not as two independent averages.
* **Two groups.** ``named``: the three case-study scenarios the rules were
  written against. ``households``: randomised households from a seed range
  never used to train or select Model 1, so they are fresh traffic mixes for
  both classifiers.
* **Medians and interquartile ranges**, never single runs.

Everything here is ``SIMULATION``. It shows how the controller behaves on the
simulator; it is not a measurement of a real network.

Run from ``backend/`` with::

    python -m evaluation.compare_modes
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import _DEFAULT_TRAFFIC_CLASSIFIER_PATH, Settings
from app.domain.enums import DataMode, ExperimentMode, TrafficClass
from app.domain.experiment import ExperimentCreateRequest, ScenarioDefinition
from app.models.registry import MODEL_1
from app.runtime.experiment import ExperimentRuntime
from app.simulation.engine import jain_fairness_index
from app.simulation.scenarios import get_scenario
from app.state import AppState
from ml.sim_dataset import build_household

OUT = Path("evaluation/results/mode_comparison_sim.json")

MODES = (
    ExperimentMode.NO_QOS,
    ExperimentMode.FIXED_SHAPING,
    ExperimentMode.TRADITIONAL_ADAPTIVE,
    ExperimentMode.CLASSIFIER_ONLY,
)
NAMED_SCENARIOS = ("iso_during_call", "bottleneck_drop", "three_streams_gaming")
NAMED_SEEDS = (1, 2, 3, 4, 5)
# Disjoint from every Model 1 dataset seed range (100_000 to 549_999).
HOUSEHOLD_SEED_BASE = 600_000
HOUSEHOLD_RUNS = 30

DELAY_SENSITIVE = {TrafficClass.INTERACTIVE, TrafficClass.GAMING_LIKE}

# Metrics where a lower value is better. Everything else: higher is better.
LOWER_IS_BETTER = {
    "delay_sensitive_added_delay_p95_ms",
    "delay_sensitive_added_delay_median_ms",
    "link_jitter_median_ms",
    "link_loss_median_percent",
    "bulk_starved_seconds",
    "bulk_starved_share",
    "policy_changes",
    "safety_rejections",
    "rollbacks",
}


def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[index]


def _delivery(served: float, demand: float) -> float | None:
    return round(served / demand, 4) if demand > 0 else None


def run_once(
    state: AppState,
    settings: Settings,
    scenario: ScenarioDefinition,
    supplied: bool,
    mode: ExperimentMode,
    seed: int,
) -> dict[str, Any]:
    request = ExperimentCreateRequest(
        scenario_id=scenario.scenario_id,
        mode=mode,
        data_mode=DataMode.SIMULATION,
        seed=seed,
        duration_seconds=scenario.default_duration_seconds,
    )
    runtime = ExperimentRuntime(
        request,
        settings,
        state.registry,
        state.bus,
        scenario=scenario if supplied else None,
    )
    base_rtt = runtime.engine.base_rtt_ms
    true_class = {f.flow_id: f.true_class for f in scenario.flows}

    added: list[float] = []
    served: dict[str, float] = {"delay": 0.0, "stream": 0.0, "web": 0.0}
    demand: dict[str, float] = {"delay": 0.0, "stream": 0.0, "web": 0.0}
    bucket = {
        TrafficClass.INTERACTIVE: "delay",
        TrafficClass.GAMING_LIKE: "delay",
        TrafficClass.STREAMING_LIKE: "stream",
        TrafficClass.WEB_VOICE: "web",
    }

    engine_step: Callable[[], Any] = runtime.engine.step
    true_bulk_zero_progress_ticks = 0
    true_bulk_ticks = 0

    def observed_step() -> Any:
        nonlocal true_bulk_zero_progress_ticks, true_bulk_ticks
        result = engine_step()
        bulk_active = [
            s for s in result.flows if s.active and true_class.get(s.flow_id) is TrafficClass.BULK
        ]
        if bulk_active:
            true_bulk_ticks += 1
            if sum(s.served_bps for s in bulk_active) / 1_000_000.0 <= 0.01:
                true_bulk_zero_progress_ticks += 1
        for sample in result.flows:
            if not sample.active:
                continue
            cls = true_class.get(sample.flow_id)
            if cls in DELAY_SENSITIVE:
                added.append(max(0.0, sample.flow_rtt_ms - base_rtt))
            key = bucket.get(cls) if cls is not None else None
            if key is not None:
                served[key] += sample.served_bps
                demand[key] += sample.demand_bps
        return result

    runtime.engine.step = observed_step  # type: ignore[method-assign]

    classified: list[bool] = []
    classify = runtime.classifier.classify_flow

    def observed_classify(window, run_mode):  # type: ignore[no-untyped-def]
        result = classify(window, run_mode)
        classified.append(result.predicted_class is true_class.get(window.flow_id))
        return result

    runtime.classifier.classify_flow = observed_classify  # type: ignore[method-assign]

    runtime.start()
    while runtime.status.value == "RUNNING":
        runtime.tick()
    report = runtime.report()
    summaries = {s.metric: s for s in report.summaries}

    def median_of(metric: str) -> float | None:
        s = summaries.get(metric)
        return None if s is None else s.median

    # Fairness by the generator's ground truth, identical for every mode. The
    # runtime's own report groups flows by the controller's labels, so its
    # comparable groups differ between modes and cannot be compared directly.
    by_true_class: dict[TrafficClass, list[float]] = {}
    for spec in scenario.flows:
        if spec.direction.value != "DOWNLOAD":
            continue
        by_true_class.setdefault(spec.true_class, []).append(
            float(runtime.engine.total_bytes(spec.flow_id))
        )
    fairness_values = [
        index
        for totals in by_true_class.values()
        if len(totals) >= 2 and (index := jain_fairness_index(totals)) is not None
    ]

    return {
        "scenario_id": scenario.scenario_id,
        "seed": seed,
        "mode": mode.value,
        "delay_sensitive_added_delay_p95_ms": _percentile(added, 0.95),
        "delay_sensitive_added_delay_median_ms": _percentile(added, 0.5),
        "delay_sensitive_delivery": _delivery(served["delay"], demand["delay"]),
        "streaming_delivery": _delivery(served["stream"], demand["stream"]),
        "web_voice_delivery": _delivery(served["web"], demand["web"]),
        "bulk_transferred_megabytes": report.bulk_transferred_megabytes,
        "link_jitter_median_ms": median_of("jitter_ms"),
        "link_loss_median_percent": median_of("packet_loss_percent"),
        "bulk_starved_seconds": round(true_bulk_zero_progress_ticks * runtime.engine.dt, 2),
        "bulk_starved_share": (
            round(true_bulk_zero_progress_ticks / true_bulk_ticks, 4) if true_bulk_ticks else None
        ),
        "jain_fairness_true_classes": min(fairness_values) if fairness_values else None,
        "controller_view_zero_progress_windows": report.zero_progress_windows,
        "controller_view_jain_fairness": report.jain_fairness_index,
        "policy_changes": report.policy_changes,
        "safety_rejections": report.safety_rejections,
        "rollbacks": report.rollbacks,
        "classification_accuracy": (
            round(sum(classified) / len(classified), 4)
            if classified
            and mode not in (ExperimentMode.NO_QOS, ExperimentMode.FIXED_SHAPING)
            else None
        ),
    }


METRICS = [
    "delay_sensitive_added_delay_p95_ms",
    "delay_sensitive_added_delay_median_ms",
    "delay_sensitive_delivery",
    "streaming_delivery",
    "web_voice_delivery",
    "bulk_transferred_megabytes",
    "link_jitter_median_ms",
    "link_loss_median_percent",
    "bulk_starved_seconds",
    "bulk_starved_share",
    "jain_fairness_true_classes",
    "policy_changes",
    "safety_rejections",
    "rollbacks",
    "classification_accuracy",
]


def _summary(values: list[float]) -> dict[str, Any] | None:
    if not values:
        return None
    return {
        "runs": len(values),
        "median": round(statistics.median(values), 4),
        "p25": round(_percentile(values, 0.25) or 0.0, 4),
        "p75": round(_percentile(values, 0.75) or 0.0, 4),
    }


def aggregate(runs: list[dict[str, Any]]) -> dict[str, Any]:
    by_mode: dict[str, dict[str, Any]] = {}
    for mode in MODES:
        rows = [r for r in runs if r["mode"] == mode.value]
        by_mode[mode.value] = {
            m: _summary([r[m] for r in rows if r[m] is not None]) for m in METRICS
        }

    # Paired: Mode 3 minus Mode 2 on the same scenario and seed.
    key = lambda r: (r["scenario_id"], r["seed"])  # noqa: E731
    mode2 = {key(r): r for r in runs if r["mode"] == ExperimentMode.TRADITIONAL_ADAPTIVE.value}
    mode3 = {key(r): r for r in runs if r["mode"] == ExperimentMode.CLASSIFIER_ONLY.value}
    paired: dict[str, Any] = {}
    for m in METRICS:
        diffs, better, worse = [], 0, 0
        for k, r3 in mode3.items():
            r2 = mode2.get(k)
            if r2 is None or r2[m] is None or r3[m] is None:
                continue
            d = r3[m] - r2[m]
            diffs.append(d)
            improved = d < 0 if m in LOWER_IS_BETTER else d > 0
            if abs(d) > 1e-9:
                better += improved
                worse += not improved
        if diffs:
            paired[m] = {
                "pairs": len(diffs),
                "median_difference": round(statistics.median(diffs), 4),
                "p25_difference": round(_percentile(diffs, 0.25) or 0.0, 4),
                "p75_difference": round(_percentile(diffs, 0.75) or 0.0, 4),
                "mode3_better": better,
                "mode3_worse": worse,
                "tied": len(diffs) - better - worse,
                "lower_is_better": m in LOWER_IS_BETTER,
            }
    return {"by_mode": by_mode, "mode3_minus_mode2": paired}


def main() -> None:
    parser = argparse.ArgumentParser(description="Paired comparison of QoS modes (SIMULATION).")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--households", type=int, default=HOUSEHOLD_RUNS)
    args = parser.parse_args()

    settings = Settings(
        env="test",
        autorun_experiment_loop=False,
        lab_agent_url="",
        lab_agent_token="",
        enable_live_enforcement=False,
        traffic_classifier_path=_DEFAULT_TRAFFIC_CLASSIFIER_PATH,
        congestion_predictor_path="",
    )
    state = AppState.build(settings)
    if not state.registry.is_ready(MODEL_1.key):
        raise SystemExit(state.registry.status(MODEL_1).detail)

    started = time.perf_counter()
    groups: dict[str, list[dict[str, Any]]] = {"named": [], "households": []}
    for scenario_id in NAMED_SCENARIOS:
        scenario = get_scenario(scenario_id)
        for seed in NAMED_SEEDS:
            for mode in MODES:
                groups["named"].append(run_once(state, settings, scenario, False, mode, seed))
        print(f"  named {scenario_id}: {len(NAMED_SEEDS)} seeds x {len(MODES)} modes", flush=True)

    for i in range(args.households):
        seed = HOUSEHOLD_SEED_BASE + i
        household, _tick = build_household(seed, unseen_link=False)
        for mode in MODES:
            groups["households"].append(run_once(state, settings, household, True, mode, seed))
    print(f"  households: {args.households} x {len(MODES)} modes", flush=True)

    result = {
        "data_mode": "SIMULATION",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model_1_version": state.registry.version(MODEL_1.key),
        "modes": [m.value for m in MODES],
        "design": {
            "named_scenarios": list(NAMED_SCENARIOS),
            "named_seeds": list(NAMED_SEEDS),
            "household_seed_range": [
                HOUSEHOLD_SEED_BASE,
                HOUSEHOLD_SEED_BASE + args.households - 1,
            ],
            "household_generator": "sim-household-v1, in-range links, simulator tick",
        },
        "groups": {name: aggregate(runs) for name, runs in groups.items()},
        "runs": groups,
        "wall_seconds": round(time.perf_counter() - started, 1),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.out} in {result['wall_seconds']} s")

    for name, agg in result["groups"].items():
        print(f"\n=== {name} ===")
        for m in METRICS:
            row = [agg["by_mode"][mode.value][m] for mode in MODES]
            cells = [f"{r['median']:>10}" if r else f"{'—':>10}" for r in row]
            p = agg["mode3_minus_mode2"].get(m)
            paired = (
                f"  M3-M2 median {p['median_difference']:+.4f} "
                f"(better {p['mode3_better']}, worse {p['mode3_worse']}, tied {p['tied']})"
                if p
                else ""
            )
            print(f"{m:<40}" + "".join(cells) + paired)


if __name__ == "__main__":
    main()
