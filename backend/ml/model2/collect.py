"""Collect LIVE runs for Model 2 on the laboratory: a seeded, varied design.

Each run is an ordinary LIVE experiment through the public API, so it is
recorded (controller-visible state) with its privileged sidecar (emulator
truth for labels). The design varies what the Round 2 recommendation asks
for, within what the laboratory supports:

* scenario: disc image during a call, bandwidth drop, three streams + game;
* controller mode: Modes 1–3 only. Data collected while Model 2 acts would
  teach it its own successes as false alarms;
* link: download rate, base round-trip time, provider buffer size;
* events: when the bulk transfer starts, when and how far the link drops;
  in ``congestion_events`` (four events per run), when all of them happen.

Random loss is not varied: the simulator does not model it, so the two data
modes would stop meaning the same thing.

Runs are grouped into collection batches in order (batch = run index // size),
so splits can be chronological. Everything is written to a manifest as it
goes; ``--resume`` skips seeds already done. A run in which the laboratory
faulted (watchdog recovery, more than three ticks without a measurement, or a
delay baseline below the emulated path's round trip) is marked invalid and
collected again under the next seed. The checks are the LIVE comparison's
(``evaluation.compare_live.invalid_reasons``).

    QOSENSE_LAB_AGENT_TOKEN=... python -m ml.model2.collect --runs 30
"""

from __future__ import annotations

import argparse
import json
import os
import random
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from evaluation.code_fingerprint import controller_fingerprint
from evaluation.compare_live import invalid_reasons

MANIFEST = Path("ml/data/model2_pilot_manifest.json")
SCENARIOS = ("iso_during_call", "bottleneck_drop", "three_streams_gaming")
# Four congestion events per run, added after the pilot measured 0.67 onsets
# per run. Choose it with ``--scenarios``.
MULTI_EVENT_SCENARIO = "congestion_events"
KNOWN_SCENARIOS = (*SCENARIOS, MULTI_EVENT_SCENARIO)
MODES = ("NO_QOS", "TRADITIONAL_ADAPTIVE", "CLASSIFIER_ONLY")
DOWNLOAD_MBPS = (10.0, 20.0, 50.0, 100.0)
BASE_RTT_MS = (10.0, 18.0, 40.0, 100.0)
QUEUE_PACKETS = (150.0, 900.0, 3000.0)
DURATION_SECONDS = 120.0
SCENARIO_DURATION_SECONDS = {MULTI_EVENT_SCENARIO: 180.0}
# At 10 Mbps the call and the stream alone fill the link from the first
# seconds, so the run is one long congestion episode and its four events never
# count separately (re-pilot, 4 December 2026: 1 onset in each such run,
# against 1.75 per run at 20–100 Mbps).
MULTI_EVENT_DOWNLOAD_MBPS = (20.0, 50.0, 100.0)


def design(seed: int, scenarios: tuple[str, ...] = SCENARIOS) -> dict[str, Any]:
    """One run's settings, decided entirely by its seed and the scenario list."""
    rng = random.Random(seed)
    scenario = rng.choice(scenarios)
    download = rng.choice(
        MULTI_EVENT_DOWNLOAD_MBPS if scenario == MULTI_EVENT_SCENARIO else DOWNLOAD_MBPS
    )
    parameters: dict[str, float] = {
        "bottleneck_download_mbps": download,
        "bottleneck_upload_mbps": max(2.0, download / 5.0),
        "base_rtt_ms": rng.choice(BASE_RTT_MS),
        "queue_limit_packets": rng.choice(QUEUE_PACKETS),
        "duration_seconds": SCENARIO_DURATION_SECONDS.get(scenario, DURATION_SECONDS),
    }
    if scenario == "iso_during_call":
        parameters["download_start_after_seconds"] = float(rng.randint(25, 70))
    elif scenario == "bottleneck_drop":
        parameters["drop_at_seconds"] = float(rng.randint(30, 80))
        parameters["dropped_download_mbps"] = max(5.0, download * rng.choice((0.2, 0.5)))
    elif scenario == MULTI_EVENT_SCENARIO:
        parameters["event_shift_seconds"] = float(rng.randint(0, 15))
    return {"scenario_id": scenario, "mode": rng.choice(MODES), "seed": seed,
            "parameters": parameters}


def run_one(client: TestClient, plan: dict[str, Any]) -> dict[str, Any]:
    created = client.post("/api/v1/experiments", json={
        "scenario_id": plan["scenario_id"], "mode": plan["mode"], "data_mode": "LIVE",
        "seed": plan["seed"], "parameters": plan["parameters"],
    })
    created.raise_for_status()
    experiment_id = created.json()["config"]["experiment_id"]
    runtime = client.app.state.qosense.manager.get(experiment_id)

    invalid = 0
    lowest_baseline: float | None = None
    step = runtime.engine.step

    def counted():  # type: ignore[no-untyped-def]
        nonlocal invalid, lowest_baseline
        result = step()
        if not result.measurement_valid:
            invalid += 1
        if result.idle_baseline_rtt_ms > 0:
            lowest_baseline = min(lowest_baseline or result.idle_baseline_rtt_ms,
                                  result.idle_baseline_rtt_ms)
        return result

    runtime.engine.step = counted  # type: ignore[method-assign]
    client.post(f"/api/v1/experiments/{experiment_id}/start").raise_for_status()
    recording = runtime._recorder.path.name if runtime._recorder else None  # noqa: SLF001
    deadline = time.monotonic() + plan["parameters"]["duration_seconds"] + 120
    status = "RUNNING"
    while time.monotonic() < deadline:
        status = client.get(f"/api/v1/experiments/{experiment_id}").json()["status"]
        if status in ("COMPLETED", "STOPPED", "FAILED"):
            break
        time.sleep(2)
    else:
        client.post(f"/api/v1/experiments/{experiment_id}/stop")
        status = "TIMED_OUT"
    reasons = invalid_reasons(
        runtime.watchdog.alert_count, invalid, lowest_baseline,
        plan["parameters"].get("base_rtt_ms"),
    )
    if status == "COMPLETED" and reasons:
        status = "INVALID_INFRASTRUCTURE"
    return {**plan, "status": status, "recording": recording, "invalid_ticks": invalid,
            "invalid_reasons": reasons, "idle_baseline_min_ms": lowest_baseline,
            "watchdog_recoveries": runtime.watchdog.alert_count,
            "finished_at": datetime.now(UTC).isoformat()}


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect LIVE runs for Model 2.")
    parser.add_argument("--runs", type=int, default=30, help="Valid runs wanted.")
    parser.add_argument("--batch-size", type=int, default=6)
    parser.add_argument("--first-seed", type=int, default=50_000)
    parser.add_argument("--out", type=Path, default=MANIFEST)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--scenarios", nargs="+", choices=KNOWN_SCENARIOS,
                        default=list(SCENARIOS),
                        help="Scenarios to draw from (default: the pilot's three).")
    args = parser.parse_args()
    scenarios = tuple(args.scenarios)
    token = os.environ.get("QOSENSE_LAB_AGENT_TOKEN")
    if not token:
        raise SystemExit("Set QOSENSE_LAB_AGENT_TOKEN to the running agent's token.")

    code = controller_fingerprint()
    runs: list[dict[str, Any]] = []
    if args.resume and args.out.exists():
        previous = json.loads(args.out.read_text(encoding="utf-8"))
        if previous.get("controller_code") != code:
            raise SystemExit("Cannot resume: the controller code has changed.")
        runs = previous["runs"]
    settings = Settings(lab_agent_url=os.environ.get("QOSENSE_LAB_AGENT_URL",
                                                      "http://127.0.0.1:8100"),
                        lab_agent_token=token, enable_live_enforcement=True)
    seed = max([r["seed"] for r in runs], default=args.first_seed - 1) + 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with TestClient(create_app(settings)) as client:
        while sum(r["status"] == "COMPLETED" for r in runs) < args.runs:
            valid_so_far = sum(r["status"] == "COMPLETED" for r in runs)
            plan = design(seed, scenarios)
            row = run_one(client, plan)
            row["batch"] = valid_so_far // args.batch_size + 1
            runs.append(row)
            print(f"  seed {seed} batch {row['batch']} {plan['scenario_id']:<22} "
                  f"{plan['mode']:<22} {row['status']}", flush=True)
            args.out.write_text(json.dumps({
                "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "data_mode": "LIVE", "controller_code": code,
                "batch_size": args.batch_size, "scenarios": list(scenarios), "runs": runs,
            }, indent=2) + "\n", encoding="utf-8")
            seed += 1
    print(f"{sum(r['status'] == 'COMPLETED' for r in runs)} valid runs -> {args.out}")


if __name__ == "__main__":
    main()
