"""Repeated comparison of QoS modes on the real Linux laboratory.

Every run is a real ``LIVE`` experiment driven through the public API against
the laboratory agent: real ``iperf3`` traffic through real network namespaces,
real ``tc`` shaping read back from the kernel. Each scenario runs in each mode
the same number of times, interleaved so that slow drift in the host affects
every mode alike.

What a real gateway cannot observe is not used: the laboratory reports
delivered rates, not offered demand, and has no per-flow delay. Flows are
therefore scored against the laboratory's own generator plan, published by the
agent at ``GET /scenarios``: each flow's intended class and, where set, its
planned rate.

Run from ``backend/`` with a running agent::

    QOSENSE_LAB_AGENT_TOKEN=... python -m evaluation.compare_live --repeats 3
"""

from __future__ import annotations

import argparse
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
from app.domain.enums import DataMode, ExperimentMode
from app.main import create_app

OUT = Path("evaluation/results/mode_comparison_live.json")
SCENARIOS = ("iso_during_call", "bottleneck_drop", "three_streams_gaming")
MODES = (
    ExperimentMode.NO_QOS,
    ExperimentMode.TRADITIONAL_ADAPTIVE,
    ExperimentMode.CLASSIFIER_ONLY,
)
WARMUP_SECONDS = 10.0
RECOVERED_BELOW_MS = 10.0
RECOVERED_FOR_SECONDS = 5.0


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def lab_plan(agent_url: str, token: str) -> dict[str, Any]:
    response = httpx.get(
        f"{agent_url}/scenarios", headers={"Authorization": f"Bearer {token}"}, timeout=10
    )
    response.raise_for_status()
    return {s["scenario_id"]: s for s in response.json()}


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


def run_once(
    client: TestClient, scenario: dict[str, Any], mode: ExperimentMode, seed: int
) -> dict[str, Any]:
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
        },
    )
    created.raise_for_status()
    experiment_id = created.json()["config"]["experiment_id"]
    runtime = client.app.state.qosense.manager.get(experiment_id)

    delays: list[tuple[float, float]] = []
    jitter: list[float] = []
    loss: list[float] = []
    served: dict[str, list[float]] = {}
    bulk_bits = 0.0
    step = runtime.engine.step

    def observed():  # type: ignore[no-untyped-def]
        nonlocal bulk_bits
        result = step()
        t = result.elapsed_seconds
        if t >= WARMUP_SECONDS:
            delays.append((t, result.added_delay_ms))
            jitter.append(result.jitter_ms)
            loss.append(result.packet_loss_percent)
        for sample in result.flows:
            if not sample.active:
                continue
            served.setdefault(sample.flow_id, []).append(sample.served_bps / 1e6)
            if truth.get(sample.flow_id) == "BULK":
                bulk_bits += sample.served_bps * runtime.engine.dt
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
    drop_at = None
    for imp in scenario.get("impairments", []) or []:
        drop_at = imp.get("at_seconds")
    if scenario_id == "bottleneck_drop" and drop_at is None:
        drop_at = 45.0

    return {
        "scenario_id": scenario_id,
        "mode": mode.value,
        "seed": seed,
        "status": status,
        "added_delay_median_ms": _pct(added, 0.5),
        "added_delay_p95_ms": _pct(added, 0.95),
        "jitter_median_ms": _pct(jitter, 0.5),
        "loss_median_percent": _pct(loss, 0.5),
        "streaming_delivery": round(statistics.fmean(streaming), 4) if streaming else None,
        "bulk_transferred_megabytes": round(bulk_bits / 8e6, 1) if bulk_bits else None,
        "recovery_seconds_after_drop": (
            recovery_seconds(delays, drop_at) if drop_at is not None else None
        ),
        "policy_changes": runtime.policy_changes,
        "safety_rejections": runtime.safety_rejections,
        "rollbacks": runtime.rollbacks,
        "classification_accuracy": (
            round(sum(classified) / len(classified), 4)
            if classified and mode is not ExperimentMode.NO_QOS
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
    "recovery_seconds_after_drop",
    "policy_changes",
    "safety_rejections",
    "rollbacks",
    "classification_accuracy",
]


def summarise(runs: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for scenario_id in SCENARIOS:
        out[scenario_id] = {}
        for mode in MODES:
            rows = [r for r in runs if r["scenario_id"] == scenario_id and r["mode"] == mode.value]
            out[scenario_id][mode.value] = {
                m: (
                    {
                        "runs": len(vals),
                        "median": round(statistics.median(vals), 3),
                        "min": round(min(vals), 3),
                        "max": round(max(vals), 3),
                    }
                    if (vals := [r[m] for r in rows if r[m] is not None])
                    else None
                )
                for m in METRICS
            }
            out[scenario_id][mode.value]["not_recovered_runs"] = sum(
                1
                for r in rows
                if scenario_id == "bottleneck_drop" and r["recovery_seconds_after_drop"] is None
            )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Repeated LIVE comparison of QoS modes.")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Keep runs already in --out and run only the missing scenario, mode and repeat "
        "combinations. Only valid if the controller code has not changed since.",
    )
    parser.add_argument(
        "--agent-url", default=os.environ.get("QOSENSE_LAB_AGENT_URL", "http://127.0.0.1:8100")
    )
    args = parser.parse_args()
    token = os.environ.get("QOSENSE_LAB_AGENT_TOKEN", "")
    if not token:
        raise SystemExit("Set QOSENSE_LAB_AGENT_TOKEN to the running agent's token.")

    plan = lab_plan(args.agent_url, token)
    settings = Settings(
        lab_agent_url=args.agent_url, lab_agent_token=token, enable_live_enforcement=True
    )
    runs: list[dict[str, Any]] = []
    if args.resume and args.out.exists():
        runs = json.loads(args.out.read_text(encoding="utf-8"))["runs"]
        print(f"resuming with {len(runs)} completed runs", flush=True)
    done = {(r["scenario_id"], r["mode"], r["seed"]) for r in runs}
    started = time.monotonic()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with TestClient(create_app(settings)) as client:
        for repeat in range(args.repeats):
            for scenario_id in SCENARIOS:
                for mode in MODES:
                    if (scenario_id, mode.value, 2000 + repeat) in done:
                        continue
                    row = run_once(client, plan[scenario_id], mode, 2000 + repeat)
                    runs.append(row)
                    print(
                        f"  rep {repeat} {scenario_id:<22} {mode.value:<22} {row['status']:<10}"
                        f" delay p50 {row['added_delay_median_ms']} p95 {row['added_delay_p95_ms']}"
                        f" recovery {row['recovery_seconds_after_drop']}",
                        flush=True,
                    )
                    # Write as we go, so a long run interrupted part-way keeps
                    # every completed measurement.
                    args.out.write_text(
                        json.dumps(
                            {
                                "data_mode": "LIVE",
                                "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
                                "repeats_requested": args.repeats,
                                "summary": summarise(runs),
                                "runs": runs,
                            },
                            indent=2,
                        )
                        + "\n",
                        encoding="utf-8",
                    )
    print(f"{len(runs)} LIVE runs in {round(time.monotonic() - started)} s -> {args.out}")


if __name__ == "__main__":
    main()
