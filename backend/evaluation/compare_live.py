"""Repeated comparison of QoS modes on the real Linux laboratory.

Every run is a real ``LIVE`` experiment driven through the public API against
the laboratory agent: real ``iperf3`` traffic through real network namespaces,
real ``tc`` shaping read back from the kernel. Each scenario runs in each mode
the same number of times, interleaved so that slow drift in the host affects
every mode alike.

Flows are scored against the laboratory's own generator plan, published by the
agent at ``GET /scenarios``: each flow's intended class and, where set, its
planned rate. Call and game packet loss is scored from the receiving
generator's own counts. Neither the plan nor those counts reach the controller:
a real gateway has neither. There is no per-flow delay measurement; delay is
the round-trip probe's, and the probe is unclassified traffic.

Run from ``backend/`` with a running agent::

    QOSENSE_LAB_AGENT_TOKEN=... python -m evaluation.compare_live --repeats 3
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.enums import DataMode, Direction, ExperimentMode
from app.main import create_app
from evaluation.code_fingerprint import controller_fingerprint
from evaluation.keep_awake import keep_awake
from evaluation.real_world_links import LINK_PROFILES, link_profile

OUT = Path("evaluation/results/mode_comparison_live.json")
SCENARIOS = ("iso_during_call", "bottleneck_drop", "three_streams_gaming")
# Run only when asked for with --scenario: not part of the published comparison.
EXTRA_SCENARIOS = (
    "dual_stack_call", "real_4g_steady", "real_4g_variable", "real_app_traffic"
)
ALL_SCENARIOS = (*SCENARIOS, *EXTRA_SCENARIOS)


def _scenarios_in(runs: list[dict[str, Any]]) -> list[str]:
    """The scenarios these runs cover, in the standard order."""
    return [s for s in ALL_SCENARIOS if any(r["scenario_id"] == s for r in runs)]
MODES = (
    ExperimentMode.NO_QOS,
    ExperimentMode.FIXED_SHAPING,
    ExperimentMode.TRADITIONAL_ADAPTIVE,
    ExperimentMode.CLASSIFIER_ONLY,
)
# The CAKE baselines need CAKE and cake-autorate on the laboratory host, so
# they join a batch only when asked for (--cake, or --mode).
CAKE_MODES = (ExperimentMode.FIXED_CAKE, ExperimentMode.ADAPTIVE_CAKE)
# Modes that neither classify nor use QoSense's estimator: no accuracy and no
# estimator error.
NOT_ADAPTIVE = (ExperimentMode.NO_QOS, ExperimentMode.FIXED_SHAPING, *CAKE_MODES)
# A/A runs: the shipped mode run a second time on the same seed. The spread
# between the two copies is the testbed's own noise, the yardstick for any
# difference between modes.
AA_MODE = ExperimentMode.CLASSIFIER_ONLY
# Mode 4 joins a batch only when a Model 2 that passed its offline tests is
# loaded; a Mode 4 run without it would be Mode 3 under another name.
MODE_4 = ExperimentMode.FULL_QOSENSE
ALL_MODES = (*MODES, *CAKE_MODES, MODE_4)
WARMUP_SECONDS = 10.0
RECOVERED_BELOW_MS = 10.0
RECOVERED_FOR_SECONDS = 5.0
# A bulk transfer delivering less than this in a tick has stalled.
STALLED_BELOW_MBPS = 0.1
DELAY_SENSITIVE = ("INTERACTIVE", "GAMING_LIKE")
# A run with laboratory infrastructure faults measures the testbed, not the
# controller. It is kept in the file, marked, and left out of every median.
MAX_INVALID_TICKS = 3
INVALID = "INVALID_INFRASTRUCTURE"
# Added delay is the probe's round trip minus the lowest round trip it has
# seen. A round trip much shorter than the laboratory's emulated base RTT is
# impossible on this path: it means a probe crossed while the laboratory was
# swapping its delay emulator to change the link rate, and so saw only one
# direction's delay. That one sample lowers the baseline for the rest of the
# run and overstates every later delay by the difference, so the run measures
# the testbed, not the controller. Seen in 2 of 139 runs (2026-12-04).
BASELINE_FLOOR_FRACTION = 0.9


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def baseline_fault(lowest_baseline_ms: float | None, base_rtt_ms: float | None) -> bool:
    """Whether the measured idle baseline fell below what the emulated path allows."""
    return bool(
        lowest_baseline_ms
        and base_rtt_ms
        and lowest_baseline_ms < base_rtt_ms * BASELINE_FLOOR_FRACTION
    )


def invalid_reasons(
    watchdog_recoveries: int, invalid_ticks: int,
    lowest_baseline_ms: float | None, base_rtt_ms: float | None,
) -> list[str]:
    """Why a completed run measured the laboratory rather than the controller."""
    reasons = []
    if watchdog_recoveries > 0:
        reasons.append("WATCHDOG_ACTED")
    if invalid_ticks > MAX_INVALID_TICKS:
        reasons.append("TICKS_WITHOUT_MEASUREMENT")
    if baseline_fault(lowest_baseline_ms, base_rtt_ms):
        reasons.append("IDLE_BASELINE_BELOW_PATH_RTT")
    return reasons


def recorded_baseline(path: Path) -> tuple[dict[str, Any], float | None]:
    """A recording's header and the lowest idle baseline its snapshots report."""
    lowest: float | None = None
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        header = json.loads(handle.readline())
        for line in handle:
            record = json.loads(line)
            event = record.get("event") or {}
            if record.get("kind") != "event" or event.get("type") != "metrics.snapshot":
                continue
            value = (event.get("payload") or {}).get("idle_baseline_rtt_ms")
            if value and value > 0:
                lowest = value if lowest is None else min(lowest, value)
    return header, lowest


def recheck_loss(runs: list[dict[str, Any]]) -> list[str]:
    """Clear call and game loss figures over 100%, scored before the guard existed.

    The interval counts behind them were not kept, so the true figure cannot
    be recovered: the run keeps its other measurements and this one becomes
    unmeasured (``None``), not zero.
    """
    cleared = []
    for row in runs:
        value = row.get("delay_sensitive_loss_percent")
        if value is not None and value > 100.0:
            row["delay_sensitive_loss_percent"] = None
            row["scoring_faults"] = [*row.get("scoring_faults", []), "LOSS_COUNT_WRAPPED"]
            cleared.append(
                f"{row['scenario_id']} / {row['mode']} / seed {row['seed']}: call and game "
                f"loss {value:.3g}% is impossible; now unmeasured"
            )
    return cleared


def recheck_baseline(runs: list[dict[str, Any]], recordings: Path, until: str) -> list[str]:
    """Apply the idle-baseline check to completed runs measured before it existed.

    Each such run is matched to the latest LIVE recording of the same scenario,
    mode and seed made no later than ``until`` (when the results file was last
    written); the row names the recording it was checked against. Returns one
    line per run marked invalid.
    """
    limit = datetime.fromisoformat(until)
    latest: dict[tuple[Any, Any, Any], tuple[datetime, Path]] = {}
    for path in sorted(recordings.glob("*.jsonl.gz")):
        if path.name.endswith(".privileged.jsonl.gz"):
            continue
        try:
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                header = json.loads(handle.readline())
            recorded_at = datetime.fromisoformat(str(header["recorded_at"]))
        except (OSError, EOFError, ValueError, KeyError):
            continue  # unreadable, or still being written
        config = header.get("config") or {}
        if header.get("data_mode") != "LIVE" or recorded_at > limit:
            continue
        key = (config.get("scenario_id"), config.get("mode"), config.get("seed"))
        if key not in latest or recorded_at > latest[key][0]:
            latest[key] = (recorded_at, path)
    marked = []
    for row in runs:
        if row["status"] != "COMPLETED" or "idle_baseline_min_ms" in row:
            continue
        match = latest.get((row["scenario_id"], row["mode"], row["seed"]))
        if match is None:
            continue
        header, lowest = recorded_baseline(match[1])
        base = ((header.get("config") or {}).get("parameters") or {}).get("base_rtt_ms")
        row.update(recording=match[1].name, base_rtt_ms=base, idle_baseline_min_ms=lowest)
        if baseline_fault(lowest, base):
            row["status"] = INVALID
            row["invalid_reasons"] = ["IDLE_BASELINE_BELOW_PATH_RTT"]
            marked.append(
                f"{row['scenario_id']} / {row['mode']} / seed {row['seed']}: idle baseline "
                f"{lowest} ms on a {base} ms path ({match[1].name})"
            )
    return marked


def write_results(
    path: Path,
    runs: list[dict[str, Any]],
    repeats: int,
    code: Any,
    link: dict[str, Any] | None = None,
) -> None:
    extra = {"link_profile": link} if link is not None else {}
    path.write_text(
        json.dumps(
            {
                "data_mode": "LIVE",
                "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "repeats_requested": repeats,
                "controller_code": code,
                **extra,
                "summary": summarise(runs),
                "aa_noise": aa_noise(runs),
                "runs": runs,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def lab_plan(agent_url: str, token: str) -> dict[str, Any]:
    response = httpx.get(
        f"{agent_url}/scenarios", headers={"Authorization": f"Bearer {token}"}, timeout=10
    )
    response.raise_for_status()
    return {s["scenario_id"]: s for s in response.json()}


def true_download_mbps(scenario: dict[str, Any], t: float) -> float | None:
    """The laboratory's emulated download rate at ``t``, from its published plan.

    Scoring only: it is how the capacity estimator's error is measured. Runs
    use the plan's default rate (the batch sets no parameters).
    """
    base = scenario.get("download_mbps")
    if base is None:
        return None
    rate = float(base)
    for step in sorted(scenario.get("impairments") or [], key=lambda i: i["at_seconds"]):
        if step["at_seconds"] > t:
            break
        if step.get("download_mbps") is not None:
            rate = float(step["download_mbps"])
        elif step.get("download_fraction") is not None:
            rate = float(base) * float(step["download_fraction"])
    return rate


def aa_noise(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Run-to-run noise: the same mode and seed measured twice (A/A).

    For each scenario, the absolute difference in p95 added delay between the
    two copies. A difference between two modes smaller than this is not
    evidence of anything.
    """
    out: dict[str, Any] = {}
    for scenario_id in _scenarios_in(runs):
        main = {
            r["seed"]: r for r in runs
            if r["scenario_id"] == scenario_id and r["mode"] == AA_MODE.value
            and not r.get("aa_replicate") and r["status"] == "COMPLETED"
        }
        diffs = [
            abs(r["added_delay_p95_ms"] - main[r["seed"]]["added_delay_p95_ms"])
            for r in runs
            if r["scenario_id"] == scenario_id and r.get("aa_replicate")
            and r["status"] == "COMPLETED" and r["seed"] in main
            and r.get("added_delay_p95_ms") is not None
            and main[r["seed"]].get("added_delay_p95_ms") is not None
        ]
        out[scenario_id] = (
            {
                "mode": AA_MODE.value,
                "pairs": len(diffs),
                "p95_delay_abs_difference_median_ms": round(statistics.median(diffs), 3),
                "p95_delay_abs_difference_max_ms": round(max(diffs), 3),
            }
            if diffs
            else None
        )
    return out


def recovery_seconds(delays: list[tuple[float, float]], drop_at: float) -> float | None:
    """Seconds from the drop until delay stays below the threshold long enough."""
    run_start: float | None = None
    for t, d in delays:
        if t < drop_at:
            continue
        if d < RECOVERED_BELOW_MS:
            run_start = t if run_start is None else run_start
            if t - run_start >= RECOVERED_FOR_SECONDS:
                return round(run_start - drop_at, 1)
        else:
            run_start = None
    return None


def jain(values: list[float]) -> float | None:
    """Jain's fairness index: 1.0 when all equal, 1/n when one takes all."""
    if len(values) < 2 or not any(values):
        return None
    return round(sum(values) ** 2 / (len(values) * sum(v * v for v in values)), 4)


def delay_sensitive_loss(
    reports: list[dict[str, Any]], truth: dict[str, str]
) -> float | None:
    """Packet loss of call and game flows, from the receiving generator's counts.

    Only download-direction UDP flows: there the generator is the receiver and
    counts what arrived. Each report interval is counted once, however many
    times it was sampled. An interval reporting more lost than sent is left
    out: when packets arrive out of order across an interval boundary,
    ``iperf3`` can print that interval's negative loss as a wrapped unsigned
    number (about 1.8e19), which once scored a call at 1.8e16% loss
    (2026-12-04); the laboratory now reports such an interval's loss as
    unknown, and an unknown count is left out too, not counted as zero.
    Returns ``None`` when no interval was reported.
    """
    seen: dict[tuple[str, float], tuple[int, int]] = {}
    for report in reports:
        for name, flow in (report.get("flows") or {}).items():
            if (
                truth.get(name) in DELAY_SENSITIVE
                and flow.get("protocol") == "UDP"
                and flow.get("direction") == "DOWNLOAD"
                and flow.get("interval_start_seconds") is not None
                and flow.get("total_packets")
                and flow.get("lost_packets") is not None
                and int(flow["lost_packets"]) <= int(flow["total_packets"])
            ):
                key = (name, float(flow["interval_start_seconds"]))
                seen[key] = (int(flow["lost_packets"]), int(flow["total_packets"]))
    total = sum(t for _, t in seen.values())
    if not total:
        return None
    return round(sum(lost for lost, _ in seen.values()) / total * 100.0, 4)


def run_once(
    client: TestClient,
    scenario: dict[str, Any],
    mode: ExperimentMode,
    seed: int,
    on_created: Any = None,
    parameters: dict[str, float] | None = None,
) -> dict[str, Any]:
    """One LIVE run, scored. ``on_created(runtime)`` runs before it starts (soak test)."""
    scenario_id = scenario["scenario_id"]
    truth = {f["name"]: f["traffic_class"] for f in scenario["flows"]}
    planned = {f["name"]: f.get("rate_mbps") for f in scenario["flows"]}

    created = client.post(
        "/api/v1/experiments",
        json={
            "scenario_id": scenario_id,
            "mode": mode.value,
            "data_mode": DataMode.LIVE.value,
            "seed": seed,
            "parameters": parameters or {},
        },
    )
    created.raise_for_status()
    config = created.json()["config"]
    experiment_id = config["experiment_id"]
    base_rtt_ms = (config.get("parameters") or {}).get("base_rtt_ms")
    runtime = client.app.state.qosense.manager.get(experiment_id)
    if on_created is not None:
        on_created(runtime)

    delays: list[tuple[float, float]] = []
    jitter: list[float] = []
    loss: list[float] = []
    served: dict[str, list[float]] = {}
    # Per tick, each stream's delivered rate, to score fairness only while
    # every stream is running.
    stream_ticks: list[dict[str, float]] = []
    bulk_bits = 0.0
    all_bits = 0.0
    # Capacity estimator error against the laboratory's known rate, per tick.
    capacity_errors: list[float] = []
    estimator = runtime.capacity[Direction.DOWNLOAD]
    headroom = runtime.settings.capacity_headroom_fraction
    last_t: float | None = None
    bulk_stalled = 0.0
    invalid_ticks = 0
    lowest_baseline: float | None = None
    bulk_has_delivered: set[str] = set()
    bulk_after_warmup = [0.0]
    step = runtime.engine.step

    # The generators' own reports (received and lost packets), for scoring
    # only. The controller never sees them: a real gateway cannot read an
    # endpoint's loss counters.
    reports: list[dict[str, Any]] = []
    agent = runtime.engine._client
    get_metrics = agent.get_metrics

    def recorded(window_seconds: float = 2.0) -> dict[str, Any]:
        payload = get_metrics(window_seconds=window_seconds)
        if float(payload.get("elapsed_seconds") or 0.0) >= WARMUP_SECONDS:
            reports.append(payload)
        return payload

    agent.get_metrics = recorded  # type: ignore[method-assign]

    def observed():  # type: ignore[no-untyped-def]
        nonlocal bulk_bits, all_bits, bulk_stalled, invalid_ticks, lowest_baseline, last_t
        # The estimate as it stands now reflects evidence up to the last tick.
        if (
            mode not in NOT_ADAPTIVE
            and last_t is not None
            and last_t >= WARMUP_SECONDS
            and (usable := estimator.current(datetime.now(UTC)).usable_capacity_mbps)
            and (true_rate := true_download_mbps(scenario, last_t))
        ):
            capacity_errors.append(abs(usable / headroom - true_rate) / true_rate * 100.0)
        result = step()
        t = result.elapsed_seconds
        last_t = t
        if not result.measurement_valid:
            invalid_ticks += 1
        if result.idle_baseline_rtt_ms > 0:
            lowest_baseline = min(lowest_baseline or result.idle_baseline_rtt_ms,
                                  result.idle_baseline_rtt_ms)
        if t >= WARMUP_SECONDS:
            delays.append((t, result.added_delay_ms))
            jitter.append(result.jitter_ms)
            loss.append(result.packet_loss_percent)
        streams_now: dict[str, float] = {}
        for sample in result.flows:
            if not sample.active:
                continue
            mbps = sample.served_bps / 1e6
            served.setdefault(sample.flow_id, []).append(mbps)
            if truth.get(sample.flow_id) == "STREAMING_LIKE" and planned.get(sample.flow_id):
                streams_now[sample.flow_id] = mbps / planned[sample.flow_id]
            if t >= WARMUP_SECONDS:
                all_bits += sample.served_bps * runtime.engine.dt
            if truth.get(sample.flow_id) == "BULK":
                bulk_bits += sample.served_bps * runtime.engine.dt
                if t >= WARMUP_SECONDS:
                    bulk_after_warmup[0] += sample.served_bps * runtime.engine.dt
                if mbps >= STALLED_BELOW_MBPS:
                    bulk_has_delivered.add(sample.flow_id)
                elif t >= WARMUP_SECONDS and sample.flow_id in bulk_has_delivered:
                    # Started and then stopped making progress while running.
                    bulk_stalled += runtime.engine.dt
        if t >= WARMUP_SECONDS:
            stream_ticks.append(streams_now)
        return result

    runtime.engine.step = observed  # type: ignore[method-assign]

    classified: list[bool] = []
    classify = runtime.classifier.classify_flow

    def observed_classify(window, run_mode):  # type: ignore[no-untyped-def]
        result = classify(window, run_mode)
        if window.flow_id in truth:
            classified.append(result.predicted_class.value == truth[window.flow_id])
        return result

    runtime.classifier.classify_flow = observed_classify  # type: ignore[method-assign]

    client.post(f"/api/v1/experiments/{experiment_id}/start").raise_for_status()
    deadline = time.monotonic() + 400
    status = "RUNNING"
    while time.monotonic() < deadline:
        status = client.get(f"/api/v1/experiments/{experiment_id}").json()["status"]
        if status in ("COMPLETED", "STOPPED", "FAILED"):
            break
        time.sleep(2)
    else:
        client.post(f"/api/v1/experiments/{experiment_id}/stop")
        status = "TIMED_OUT"

    added = [d for _, d in delays]
    streaming = [
        statistics.fmean(rates) / planned[f]
        for f, rates in served.items()
        if truth.get(f) == "STREAMING_LIKE" and planned.get(f) and rates
    ]
    stream_names = {f for f, c in truth.items() if c == "STREAMING_LIKE" and planned.get(f)}
    all_streaming = [tick for tick in stream_ticks if stream_names and set(tick) == stream_names]
    stream_fairness = (
        jain([statistics.fmean(tick[f] for tick in all_streaming) for f in sorted(stream_names)])
        if len(stream_names) >= 2 and all_streaming
        else None
    )
    drop_at = None
    for imp in scenario.get("impairments", []) or []:
        drop_at = imp.get("at_seconds")
    if scenario_id == "bottleneck_drop" and drop_at is None:
        drop_at = 45.0

    run_minutes = (runtime.engine.elapsed_seconds or 0.0) / 60.0
    watchdog_recoveries = runtime.watchdog.alert_count
    reasons = invalid_reasons(watchdog_recoveries, invalid_ticks, lowest_baseline, base_rtt_ms)
    if status == "COMPLETED" and reasons:
        status = INVALID
    return {
        "scenario_id": scenario_id,
        "mode": mode.value,
        "seed": seed,
        "experiment_id": experiment_id,
        "status": status,
        "invalid_reasons": reasons,
        "invalid_ticks": invalid_ticks,
        "watchdog_recoveries": watchdog_recoveries,
        "base_rtt_ms": base_rtt_ms,
        "idle_baseline_min_ms": lowest_baseline,
        "added_delay_median_ms": _pct(added, 0.5),
        "added_delay_p95_ms": _pct(added, 0.95),
        "jitter_median_ms": _pct(jitter, 0.5),
        "loss_median_percent": _pct(loss, 0.5),
        "streaming_delivery": round(statistics.fmean(streaming), 4) if streaming else None,
        "bulk_transferred_megabytes": round(bulk_bits / 8e6, 1) if bulk_bits else None,
        "bulk_stalled_seconds": round(bulk_stalled, 1) if bulk_has_delivered else None,
        "delay_sensitive_loss_percent": delay_sensitive_loss(reports, truth),
        "stream_fairness_jain": stream_fairness,
        "recovery_seconds_after_drop": (
            recovery_seconds(delays, drop_at) if drop_at is not None else None
        ),
        "bulk_share_percent": (
            round(bulk_after_warmup[0] / all_bits * 100.0, 2) if all_bits else None
        ),
        "capacity_error_median_percent": (
            round(_pct(capacity_errors, 0.5), 2) if capacity_errors else None
        ),
        "capacity_error_p95_percent": (
            round(_pct(capacity_errors, 0.95), 2) if capacity_errors else None
        ),
        "policy_changes": runtime.policy_changes,
        "policy_changes_per_minute": (
            round(runtime.policy_changes / run_minutes, 3) if run_minutes > 0 else None
        ),
        "safety_rejections": runtime.safety_rejections,
        "rollbacks": runtime.rollbacks,
        "classification_accuracy": (
            round(sum(classified) / len(classified), 4)
            if classified and mode not in NOT_ADAPTIVE
            else None
        ),
    }


METRICS = [
    "added_delay_median_ms",
    "added_delay_p95_ms",
    "jitter_median_ms",
    "loss_median_percent",
    "streaming_delivery",
    "bulk_transferred_megabytes",
    "bulk_stalled_seconds",
    "delay_sensitive_loss_percent",
    "stream_fairness_jain",
    "recovery_seconds_after_drop",
    "bulk_share_percent",
    "capacity_error_median_percent",
    "capacity_error_p95_percent",
    "policy_changes",
    "policy_changes_per_minute",
    "safety_rejections",
    "rollbacks",
    "classification_accuracy",
]


def summarise(runs: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for scenario_id in _scenarios_in(runs):
        out[scenario_id] = {}
        for mode in [m for m in ALL_MODES if any(r["mode"] == m.value for r in runs)] or MODES:
            cell = [
                r for r in runs
                if r["scenario_id"] == scenario_id and r["mode"] == mode.value
                and not r.get("aa_replicate")
            ]
            rows = [r for r in cell if r["status"] == "COMPLETED"]
            out[scenario_id][mode.value] = {
                m: (
                    {
                        "runs": len(vals),
                        "median": round(statistics.median(vals), 3),
                        "min": round(min(vals), 3),
                        "max": round(max(vals), 3),
                    }
                    if (vals := [r[m] for r in rows if r.get(m) is not None])
                    else None
                )
                for m in METRICS
            }
            out[scenario_id][mode.value]["excluded_runs"] = len(cell) - len(rows)
            out[scenario_id][mode.value]["not_recovered_runs"] = sum(
                1
                for r in rows
                if scenario_id == "bottleneck_drop" and r["recovery_seconds_after_drop"] is None
            )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Repeated LIVE comparison of QoS modes.")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument(
        "--aa",
        action="store_true",
        help=f"Also run {AA_MODE.value} a second time on every seed (A/A), to measure "
        "the testbed's own run-to-run noise.",
    )
    parser.add_argument(
        "--mode",
        choices=[m.value for m in ALL_MODES],
        action="append",
        help="Run only this mode (repeatable). Default: every mode available.",
    )
    parser.add_argument(
        "--cake",
        action="store_true",
        help="Add the fixed and adaptive CAKE baselines (needs sch_cake and cake-autorate).",
    )
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument(
        "--scenario",
        choices=ALL_SCENARIOS,
        action="append",
        help="Run only this scenario (repeatable). Default: all three.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Keep runs already in --out and run only the missing scenario, mode and repeat "
        "combinations. Only valid if the controller code has not changed since.",
    )
    parser.add_argument(
        "--recheck",
        action="store_true",
        help="With --resume: apply checks added after the kept runs were measured. A run "
        "whose recording shows a corrupted delay baseline is marked invalid and measured "
        "again; an impossible loss figure (over 100%%) becomes unmeasured.",
    )
    parser.add_argument(
        "--without-mode-4",
        action="store_true",
        help="Leave Mode 4 out even when Model 2 is loaded.",
    )
    parser.add_argument(
        "--link",
        choices=sorted(LINK_PROFILES),
        help="Run on a link profile taken from public real-world measurements "
        "(evaluation/real_world_links.py) instead of each scenario's default link.",
    )
    parser.add_argument(
        "--agent-url", default=os.environ.get("QOSENSE_LAB_AGENT_URL", "http://127.0.0.1:8100")
    )
    args = parser.parse_args()
    if args.recheck and not args.resume:
        parser.error("--recheck only applies to runs kept with --resume")
    token = os.environ.get("QOSENSE_LAB_AGENT_TOKEN", "")
    if not token:
        raise SystemExit("Set QOSENSE_LAB_AGENT_TOKEN to the running agent's token.")

    plan = lab_plan(args.agent_url, token)
    link = link_profile(args.link) if args.link else None
    link_parameters: dict[str, float] | None = None
    if link is not None:
        if any(plan[s].get("impairments") for s in (args.scenario or SCENARIOS)):
            parser.error("--link applies only to scenarios without scheduled link changes")
        link_parameters = dict(link["parameters"])
        # Score the capacity estimator against the link actually emulated.
        for scenario_id in args.scenario or SCENARIOS:
            plan[scenario_id] = {
                **plan[scenario_id],
                "download_mbps": link_parameters["bottleneck_download_mbps"],
            }
        print(f"Link profile: {link['label']}", flush=True)
    settings = Settings(
        lab_agent_url=args.agent_url, lab_agent_token=token, enable_live_enforcement=True
    )
    from app.models.registry import MODEL_2, ModelRegistry

    registry = ModelRegistry(settings)
    modes: tuple[ExperimentMode, ...] = MODES
    if registry.is_ready(MODEL_2.key) and not args.without_mode_4:
        modes = (*MODES, MODE_4)
        print(f"Model 2 {registry.version(MODEL_2.key)} loaded: Mode 4 included.", flush=True)
    else:
        print("Mode 4 left out: " + registry.status(MODEL_2).detail, flush=True)
    if args.cake:
        modes = (*modes, *CAKE_MODES)
    if args.mode:
        modes = tuple(m for m in (*modes, *CAKE_MODES) if m.value in args.mode)
    # Fingerprint the controller code now, at the start: code edited while
    # the batch runs is not the code these runs measured.
    code = controller_fingerprint()
    runs: list[dict[str, Any]] = []
    if args.resume and args.out.exists():
        previous = json.loads(args.out.read_text(encoding="utf-8"))
        recorded = previous.get("controller_code")
        if previous.get("link_profile") != link:
            raise SystemExit("Cannot resume: the earlier runs used a different link profile.")
        if recorded is None or recorded != code:
            raise SystemExit(
                "Cannot resume: the controller code differs from the code the earlier "
                "runs measured. Start a fresh batch."
            )
        runs = previous["runs"]
        print(f"resuming with {len(runs)} completed runs", flush=True)
        if args.recheck:
            for line in recheck_baseline(
                runs, Path(settings.recordings_dir), previous["generated_at"]
            ):
                print(f"marked invalid: {line}", flush=True)
            for line in recheck_loss(runs):
                print(f"cleared: {line}", flush=True)
            write_results(args.out, runs, args.repeats, code, link)
    # Only valid runs count as done: an invalid one is measured again, and
    # its row stays in the file as a record of the fault.
    done = {
        (r["scenario_id"], r["mode"], r["seed"], bool(r.get("aa_replicate")))
        for r in runs
        if r["status"] == "COMPLETED"
    }
    started = time.monotonic()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    # A batch runs for hours: the computer must not sleep part-way through.
    with keep_awake(), TestClient(create_app(settings)) as client:
        for repeat in range(args.repeats):
            for scenario_id in args.scenario or SCENARIOS:
                arms = [(mode, False) for mode in modes]
                if args.aa and AA_MODE in modes:
                    arms.append((AA_MODE, True))
                for mode, replicate in arms:
                    if (scenario_id, mode.value, 2000 + repeat, replicate) in done:
                        continue
                    row = run_once(
                        client,
                        plan[scenario_id],
                        mode,
                        2000 + repeat,
                        parameters=link_parameters,
                    )
                    if args.link:
                        row["link_profile"] = args.link
                    if replicate:
                        row["aa_replicate"] = True
                    runs.append(row)
                    label = mode.value + (" (A/A)" if replicate else "")
                    print(
                        f"  rep {repeat} {scenario_id:<22} {label:<28} {row['status']:<10}"
                        f" delay p50 {row['added_delay_median_ms']} p95 {row['added_delay_p95_ms']}"
                        f" recovery {row['recovery_seconds_after_drop']}",
                        flush=True,
                    )
                    # Write as we go, so a long run interrupted part-way keeps
                    # every completed measurement.
                    write_results(args.out, runs, args.repeats, code, link)
    print(f"{len(runs)} LIVE runs in {round(time.monotonic() - started)} s -> {args.out}")
    print_summary(summarise(runs), args.scenario or SCENARIOS)


SUMMARY_ROWS = [
    ("added delay, median (ms)", "added_delay_median_ms"),
    ("added delay, p95 (ms)", "added_delay_p95_ms"),
    ("jitter, median (ms)", "jitter_median_ms"),
    ("call and game loss (%)", "delay_sensitive_loss_percent"),
    ("streams delivered / planned", "streaming_delivery"),
    ("stream fairness (Jain)", "stream_fairness_jain"),
    ("bulk transferred (MB)", "bulk_transferred_megabytes"),
    ("bulk stalled (s)", "bulk_stalled_seconds"),
    ("recovery after drop (s)", "recovery_seconds_after_drop"),
    ("bulk share of delivered (%)", "bulk_share_percent"),
    ("capacity error, median (%)", "capacity_error_median_percent"),
    ("policy changes per minute", "policy_changes_per_minute"),
    ("classification accuracy", "classification_accuracy"),
]


def print_summary(summary: dict[str, Any], scenario_ids: Any) -> None:
    """Medians per mode, LIVE. Every value was measured in this batch."""
    for scenario_id in scenario_ids:
        modes = summary[scenario_id]
        print()
        print(f"{scenario_id} (LIVE, medians)")
        present = list(modes)
        print(f"  {'':<30}" + "".join(f"{m:>22}" for m in present))
        for label, key in SUMMARY_ROWS:
            cells = [(modes[m].get(key) or {}).get("median") for m in present]
            if all(c is None for c in cells):
                continue
            print(f"  {label:<30}" + "".join(
                f"{'-' if c is None else c:>22}" for c in cells
            ))


if __name__ == "__main__":
    main()
