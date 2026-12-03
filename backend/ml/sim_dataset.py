"""Labelled Model 1 training data from randomised simulated households.

Each *run* is one randomised household: a bottleneck link, a mix of flows and,
for some runs, per-class shaping installed part-way through. The run is played
through the real simulator and the real M1 observer, and every feature window
the observer emits becomes one row labelled with the generator's ground truth.

Ground truth comes from the generator configuration (``FlowSpec.true_class``),
never from a prediction. Labels are written beside the features, never into
them.

Two design choices matter for whether the result means anything:

* **Generator ranges are wider than the rule thresholds.** The deterministic
  rules in ``app.control.classifier`` were written against the hand-built
  scenarios. If training data came only from those scenarios the model could
  at best re-learn the rules. Here, for example, gaming packet sizes reach
  380 bytes against a rule threshold of 320, and interactive sizes reach down
  to 380 bytes, inside the gaming rule's packet-size limit.
* **Two sampling resolutions.** The simulator ticks every 0.2 s but the LIVE
  laboratory source every 1.0 s, so a 2 s window averages ten samples in one
  mode and two in the other. Runs are generated at both, so the model sees
  the spread and burst statistics of both.

Splits are assigned per run, never per row: every window of a run lands in the
same split, so no split ever contains a near-duplicate of another's rows.

Run from ``backend/`` with::

    python -m ml.sim_dataset --out ml/data/model1_sim_v1.csv
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import random
from dataclasses import dataclass
from pathlib import Path

from app.control.observer import DEFAULT_WINDOW_MS, FlowObserver
from app.domain.enums import DeviceKind, Direction, Protocol, TrafficClass
from app.domain.experiment import FlowSpec, ScenarioDefinition
from app.models.window_features import FEATURE_NAMES, MODEL_CLASSES, feature_vector
from app.simulation.engine import SimulationEngine

GENERATOR_VERSION = "sim-household-v1"

# Runs per split. Calibration and validation are separate so the temperature is
# never fitted on the data used to report calibration quality.
SPLITS: dict[str, int] = {
    "train": 220,
    "calibration": 40,
    "validation": 50,
    "test": 60,
    "test_unseen_link": 50,
}
# Seeds are disjoint per split so a run can never appear in two splits.
SEED_BASE: dict[str, int] = {
    "train": 100_000,
    "calibration": 200_000,
    "validation": 300_000,
    "test": 400_000,
    "test_unseen_link": 500_000,
}

LIVE_LIKE_TICK_SECONDS = 1.0
SIM_TICK_SECONDS = 0.2
LIVE_LIKE_TICK_SHARE = 0.4


@dataclass(frozen=True)
class LinkRange:
    download_mbps: tuple[float, float]
    upload_mbps: tuple[float, float]
    base_rtt_ms: tuple[float, float]


IN_RANGE = LinkRange(download_mbps=(15.0, 150.0), upload_mbps=(3.0, 30.0), base_rtt_ms=(8.0, 45.0))
# Entirely outside the training link range, on both sides where it makes sense.
UNSEEN_DOWNLOAD = ((5.0, 15.0), (150.0, 300.0))
UNSEEN_UPLOAD = ((1.5, 3.0), (30.0, 60.0))
UNSEEN_RTT = (45.0, 80.0)


def _u(rng: random.Random, lo: float, hi: float) -> float:
    return rng.uniform(lo, hi)


def _flow(rng: random.Random, cls: TrafficClass, index: int, duration: float) -> FlowSpec:
    start = round(_u(rng, 0.0, 0.4 * duration), 1)
    stop: float | None = None
    if rng.random() < 0.3 and duration - start > 30.0:
        stop = round(_u(rng, start + 20.0, duration), 1)

    flow_id = f"f{index}-{cls.value.lower()}"
    device_id = f"dev{index}"

    if cls is TrafficClass.INTERACTIVE:
        return FlowSpec(
            flow_id=flow_id,
            device_id=device_id,
            direction=rng.choice([Direction.DOWNLOAD, Direction.UPLOAD]),
            protocol=Protocol.UDP,
            true_class=cls,
            demand_model="CONSTANT_BITRATE",
            start_seconds=start,
            stop_seconds=stop,
            nominal_demand_mbps=round(_u(rng, 0.3, 6.0), 3),
            mean_packet_bytes=round(_u(rng, 380.0, 1150.0), 1),
            packet_bytes_jitter=round(_u(rng, 20.0, 160.0), 1),
        )
    if cls is TrafficClass.GAMING_LIKE:
        return FlowSpec(
            flow_id=flow_id,
            device_id=device_id,
            direction=rng.choice([Direction.DOWNLOAD, Direction.UPLOAD]),
            protocol=Protocol.UDP,
            true_class=cls,
            demand_model="CONSTANT_BITRATE",
            start_seconds=start,
            stop_seconds=stop,
            nominal_demand_mbps=round(_u(rng, 0.05, 1.8), 3),
            mean_packet_bytes=round(_u(rng, 60.0, 380.0), 1),
            packet_bytes_jitter=round(_u(rng, 10.0, 70.0), 1),
        )
    if cls is TrafficClass.STREAMING_LIKE:
        return FlowSpec(
            flow_id=flow_id,
            device_id=device_id,
            direction=Direction.DOWNLOAD,
            protocol=Protocol.TCP,
            true_class=cls,
            demand_model="BURSTY",
            start_seconds=start,
            stop_seconds=stop,
            nominal_demand_mbps=round(_u(rng, 2.0, 25.0), 3),
            mean_packet_bytes=round(_u(rng, 1250.0, 1460.0), 1),
            packet_bytes_jitter=round(_u(rng, 20.0, 90.0), 1),
            burst_period_seconds=round(_u(rng, 2.0, 12.0), 2),
            burst_duty_cycle=round(_u(rng, 0.3, 0.85), 3),
        )
    if cls is TrafficClass.WEB_VOICE:
        return FlowSpec(
            flow_id=flow_id,
            device_id=device_id,
            direction=Direction.DOWNLOAD,
            protocol=Protocol.TCP,
            true_class=cls,
            demand_model="BURSTY",
            start_seconds=start,
            stop_seconds=stop,
            nominal_demand_mbps=round(_u(rng, 0.2, 5.0), 3),
            mean_packet_bytes=round(_u(rng, 300.0, 1300.0), 1),
            packet_bytes_jitter=round(_u(rng, 80.0, 300.0), 1),
            burst_period_seconds=round(_u(rng, 3.0, 14.0), 2),
            burst_duty_cycle=round(_u(rng, 0.08, 0.55), 3),
        )
    # BULK: a download, or a cloud backup in the upload direction.
    return FlowSpec(
        flow_id=flow_id,
        device_id=device_id,
        direction=Direction.UPLOAD if rng.random() < 0.25 else Direction.DOWNLOAD,
        protocol=Protocol.TCP,
        true_class=TrafficClass.BULK,
        demand_model="GREEDY",
        start_seconds=start,
        stop_seconds=stop,
        nominal_demand_mbps=400.0,
        mean_packet_bytes=round(_u(rng, 1380.0, 1460.0), 1),
        packet_bytes_jitter=round(_u(rng, 10.0, 40.0), 1),
    )


def _link(rng: random.Random, unseen: bool) -> tuple[float, float, float]:
    if not unseen:
        return (
            _u(rng, *IN_RANGE.download_mbps),
            _u(rng, *IN_RANGE.upload_mbps),
            _u(rng, *IN_RANGE.base_rtt_ms),
        )
    return (
        _u(rng, *rng.choice(UNSEEN_DOWNLOAD)),
        _u(rng, *rng.choice(UNSEEN_UPLOAD)),
        _u(rng, *UNSEEN_RTT),
    )


def build_household(seed: int, unseen_link: bool) -> tuple[ScenarioDefinition, float]:
    """One randomised household scenario and the sampling tick to run it at."""
    rng = random.Random(seed)
    duration = round(_u(rng, 90.0, 150.0), 1)
    download, upload, rtt = _link(rng, unseen_link)

    classes = list(MODEL_CLASSES)
    count = rng.randint(3, 7)
    # Every household gets at least two distinct classes, then a random mix.
    chosen = rng.sample(classes, 2) + [rng.choice(classes) for _ in range(count - 2)]
    flows = [_flow(rng, cls, i, duration) for i, cls in enumerate(chosen)]

    scenario = ScenarioDefinition(
        scenario_id=f"household-{seed}",
        name=f"Randomised household {seed}",
        summary="Generated for Model 1 training. Laboratory emulation.",
        default_duration_seconds=duration,
        default_download_mbps=round(download, 2),
        default_upload_mbps=round(upload, 2),
        default_base_rtt_ms=round(rtt, 2),
        queue_limit_packets=rng.randint(300, 1200),
        flows=flows,
        devices=[(f.device_id, f.device_id, DeviceKind.LAPTOP) for f in flows],
    )
    tick = LIVE_LIKE_TICK_SECONDS if rng.random() < LIVE_LIKE_TICK_SHARE else SIM_TICK_SECONDS
    return scenario, tick


def _install_shaping(
    engine: SimulationEngine, scenario: ScenarioDefinition, rng: random.Random
) -> None:
    """Per-class shaping as a controller might install it, so windows observed
    under throttling are represented. Marks are the true class, except for a
    small share of deliberately wrong marks, as a misclassification would do."""
    link = {
        Direction.DOWNLOAD: scenario.default_download_mbps,
        Direction.UPLOAD: scenario.default_upload_mbps,
    }
    demand: dict[tuple[Direction, TrafficClass], float] = {}
    for f in scenario.flows:
        key = (f.direction, f.true_class)
        demand[key] = demand.get(key, 0.0) + min(f.nominal_demand_mbps, link[f.direction])

    by_direction: dict[Direction, dict[TrafficClass, tuple[float, float]]] = {
        Direction.DOWNLOAD: {},
        Direction.UPLOAD: {},
    }
    for (direction, cls), mbps in demand.items():
        if cls is TrafficClass.BULK:
            ceiling = link[direction] * _u(rng, 0.3, 0.9)
        else:
            ceiling = max(0.05, mbps * _u(rng, 0.6, 1.6))
        ceiling = min(ceiling, link[direction])
        by_direction[direction][cls] = (round(ceiling, 3), round(ceiling * 0.5, 3))

    marks: dict[str, TrafficClass] = {}
    for f in scenario.flows:
        marks[f.flow_id] = rng.choice(MODEL_CLASSES) if rng.random() < 0.1 else f.true_class
    engine.set_flow_marks(marks)
    engine.set_shaping(
        by_direction[Direction.DOWNLOAD] or None, by_direction[Direction.UPLOAD] or None
    )


def run_household(seed: int, split: str, unseen_link: bool) -> list[dict[str, object]]:
    scenario, tick = build_household(seed, unseen_link)
    rng = random.Random(seed ^ 0x5EED)
    engine = SimulationEngine(
        scenario=scenario,
        parameters={},
        seed=seed,
        tick_seconds=tick,
        duration_seconds=scenario.default_duration_seconds,
    )
    observer = FlowObserver(window_ms=DEFAULT_WINDOW_MS)
    true_class = {f.flow_id: f.true_class for f in scenario.flows}

    shape_at = (
        _u(rng, 0.25, 0.6) * scenario.default_duration_seconds if rng.random() < 0.5 else None
    )
    shaped = False
    rows: list[dict[str, object]] = []
    run_id = f"{split}-{seed}"

    while not engine.is_finished:
        result = engine.step()
        if shape_at is not None and not shaped and result.elapsed_seconds >= shape_at:
            _install_shaping(engine, scenario, rng)
            shaped = True
        observer.observe_tick(
            result.flows,
            observed_packet_bytes={s.flow_id: s.observed_mean_packet_bytes for s in result.flows},
            tick_seconds=engine.dt,
            elapsed_seconds=result.elapsed_seconds,
        )
        for sample in result.flows:
            observer.set_protocol(sample.flow_id, sample.protocol)
        if observer.window_is_due:
            for window in observer.drain_windows(run_id, result.timestamp, result.elapsed_seconds):
                row: dict[str, object] = {
                    "run_id": run_id,
                    "split": split,
                    "seed": seed,
                    "source": "SIMULATION",
                    "tick_seconds": tick,
                    "flow_id": window.flow_id,
                    "elapsed_seconds": round(result.elapsed_seconds, 2),
                    "shaping_active": int(engine.shaping_active),
                    "label": true_class[window.flow_id].value,
                }
                row.update(dict(zip(FEATURE_NAMES, feature_vector(window), strict=True)))
                rows.append(row)
    return rows


COLUMNS = [
    "run_id",
    "split",
    "seed",
    "source",
    "tick_seconds",
    "flow_id",
    "elapsed_seconds",
    "shaping_active",
    "label",
    *FEATURE_NAMES,
]


def generate(out: Path) -> str:
    out.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for split, runs in SPLITS.items():
            unseen = split == "test_unseen_link"
            for i in range(runs):
                rows = run_household(SEED_BASE[split] + i, split, unseen)
                writer.writerows(rows)
                total += len(rows)
            print(f"{split:<18} {runs:>4} runs")
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    print(f"{total} windows written to {out}")
    print(f"generator {GENERATOR_VERSION}  sha256 {digest}")
    return digest


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Model 1 simulated training data.")
    parser.add_argument("--out", type=Path, default=Path("ml/data/model1_sim_v1.csv"))
    generate(parser.parse_args().out)


if __name__ == "__main__":
    main()
