"""Labelled Model 1 *evaluation* data from the real Linux laboratory.

This is the honesty check on a simulation-trained model. Each run is a real
``LIVE`` experiment driven through the public API against the laboratory
agent: real ``iperf3`` traffic, real ``tc`` shaping, and features computed by
the same M1 observer from the kernel's own per-flow byte and packet counters.

Labels come from the laboratory's generator plan, published by the agent at
``GET /scenarios`` as each flow's ``traffic_class``. As in simulation, ground
truth is the generator configuration, never a prediction.

These windows are **never used for training**. They answer one question: does
a model trained on simulated households still classify real traffic?

Known property of the laboratory generators, stated before any result: every
TCP flow is ``iperf3`` sending full-size segments. A rate-limited TCP stream
and a web flow therefore have the same packet sizes as a bulk transfer, and
differ only in rate and duty cycle. Results for those classes measure that
generator limitation as much as either classifier.

Requires a running agent. Run from ``backend/`` with::

    QOSENSE_LAB_AGENT_TOKEN=... python -m ml.live_dataset --repeats 2
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.enums import DataMode, ExperimentMode
from app.domain.metrics import FlowFeatureWindow
from app.main import create_app
from app.models.window_features import FEATURE_NAMES, feature_vector
from ml.sim_dataset import COLUMNS

SCENARIOS = ("iso_during_call", "bottleneck_drop", "three_streams_gaming")
MODES = (ExperimentMode.NO_QOS, ExperimentMode.TRADITIONAL_ADAPTIVE)


def lab_truth(agent_url: str, token: str) -> dict[str, dict[str, str]]:
    """Per scenario, flow name to the generator's intended class."""
    response = httpx.get(
        f"{agent_url}/scenarios", headers={"Authorization": f"Bearer {token}"}, timeout=10
    )
    response.raise_for_status()
    return {
        s["scenario_id"]: {f["name"]: f["traffic_class"] for f in s["flows"]}
        for s in response.json()
    }


def collect_run(
    client: TestClient,
    scenario_id: str,
    mode: ExperimentMode,
    repeat: int,
    truth: dict[str, str],
) -> list[dict[str, Any]]:
    created = client.post(
        "/api/v1/experiments",
        json={
            "scenario_id": scenario_id,
            "mode": mode.value,
            "data_mode": DataMode.LIVE.value,
            "seed": 1000 + repeat,
        },
    )
    created.raise_for_status()
    experiment_id = created.json()["config"]["experiment_id"]
    runtime = client.app.state.qosense.manager.get(experiment_id)

    captured: list[FlowFeatureWindow] = []
    original = runtime.classifier.classify_flow

    def capture(window: FlowFeatureWindow, run_mode: ExperimentMode):  # type: ignore[no-untyped-def]
        captured.append(window)
        return original(window, run_mode)

    runtime.classifier.classify_flow = capture  # type: ignore[method-assign]
    client.post(f"/api/v1/experiments/{experiment_id}/start").raise_for_status()

    deadline = time.monotonic() + 400
    while time.monotonic() < deadline:
        status = client.get(f"/api/v1/experiments/{experiment_id}").json()["status"]
        if status in ("COMPLETED", "STOPPED", "FAILED"):
            break
        time.sleep(2)
    else:
        client.post(f"/api/v1/experiments/{experiment_id}/stop")
        status = "TIMED_OUT"

    run_id = f"live-{scenario_id}-{mode.value.lower()}-{repeat}"
    rows: list[dict[str, Any]] = []
    for window in captured:
        label = truth.get(window.flow_id)
        if label is None:
            continue
        row: dict[str, Any] = {
            "run_id": run_id,
            "split": "live_eval",
            "seed": 1000 + repeat,
            "source": "LIVE",
            "tick_seconds": runtime.tick_seconds,
            "flow_id": window.flow_id,
            "elapsed_seconds": "",
            "shaping_active": "",
            "label": label,
        }
        row.update(dict(zip(FEATURE_NAMES, feature_vector(window), strict=True)))
        rows.append(row)
    print(f"  {run_id:<52} {status:<10} {len(rows):>4} windows", flush=True)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect labelled LIVE windows for evaluation.")
    parser.add_argument("--out", type=Path, default=Path("ml/data/model1_live_eval_v1.csv"))
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument(
        "--agent-url", default=os.environ.get("QOSENSE_LAB_AGENT_URL", "http://127.0.0.1:8100")
    )
    args = parser.parse_args()

    token = os.environ.get("QOSENSE_LAB_AGENT_TOKEN", "")
    if not token:
        raise SystemExit("Set QOSENSE_LAB_AGENT_TOKEN to the running agent's token.")

    truth = lab_truth(args.agent_url, token)
    settings = Settings(
        lab_agent_url=args.agent_url, lab_agent_token=token, enable_live_enforcement=True
    )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with (
        TestClient(create_app(settings)) as client,
        args.out.open("w", newline="", encoding="utf-8") as handle,
    ):
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for repeat in range(args.repeats):
            for scenario_id in SCENARIOS:
                for mode in MODES:
                    rows = collect_run(client, scenario_id, mode, repeat, truth[scenario_id])
                    writer.writerows(rows)
                    handle.flush()
                    total += len(rows)

    digest = hashlib.sha256(args.out.read_bytes()).hexdigest()
    print(f"{total} LIVE windows written to {args.out}  sha256 {digest}")


if __name__ == "__main__":
    main()
