"""CPU cost of the controller, per component, measured on this machine.

Runs one full SIMULATION experiment per mode and times each control component
with ``time.perf_counter_ns``. The controller is single-threaded and the
machine was otherwise idle, so this tracks its CPU time; the process CPU clock
on Windows ticks only every 15.6 ms, too coarse for calls of microseconds. The
simulator's own step is timed separately and excluded from the controller
total, because on a real gateway there is no simulator: there the controller
reads kernel counters instead.

Run from ``backend/`` with::

    python -m evaluation.cpu_overhead
"""

from __future__ import annotations

import json
import platform
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.config import _DEFAULT_TRAFFIC_CLASSIFIER_PATH, Settings
from app.domain.enums import DataMode, Direction, ExperimentMode
from app.domain.experiment import ExperimentCreateRequest
from app.state import AppState

OUT = Path("evaluation/results/cpu_overhead.json")
SCENARIO = "iso_during_call"
MODES = (ExperimentMode.TRADITIONAL_ADAPTIVE, ExperimentMode.CLASSIFIER_ONLY)


def _timed(bucket: dict[str, list[int]], name: str, fn: Callable[..., Any]) -> Callable[..., Any]:
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter_ns()
        try:
            return fn(*args, **kwargs)
        finally:
            bucket.setdefault(name, []).append(time.perf_counter_ns() - started)

    return wrapper


def measure(mode: ExperimentMode) -> dict[str, Any]:
    settings = Settings(
        env="test",
        autorun_experiment_loop=False,
        traffic_classifier_path=_DEFAULT_TRAFFIC_CLASSIFIER_PATH,
        lab_agent_url="",
        lab_agent_token="",
        enable_live_enforcement=False,
    )
    state = AppState.build(settings)
    rt = state.manager.create(
        ExperimentCreateRequest(
            scenario_id=SCENARIO, mode=mode, data_mode=DataMode.SIMULATION, seed=1
        )
    )
    t: dict[str, list[int]] = {}
    rt.engine.step = _timed(t, "simulator_step_excluded", rt.engine.step)  # type: ignore[method-assign]
    rt.classifier.classify_flow = _timed(t, "classify_window", rt.classifier.classify_flow)  # type: ignore[method-assign]
    rt.policy_engine.evaluate = _timed(t, "policy_evaluate", rt.policy_engine.evaluate)  # type: ignore[method-assign]
    rt.safety_guard.evaluate = _timed(t, "safety_guard", rt.safety_guard.evaluate)  # type: ignore[method-assign]
    for d in (Direction.DOWNLOAD, Direction.UPLOAD):
        est = rt.capacity[d]
        est.observe = _timed(t, "capacity_observe", est.observe)  # type: ignore[method-assign]
    rt.observer.drain_windows = _timed(t, "observer_drain", rt.observer.drain_windows)  # type: ignore[method-assign]

    rt.start()
    ticks = 0
    total = 0
    while rt.status.value == "RUNNING":
        started = time.perf_counter_ns()
        rt.tick()
        total += time.perf_counter_ns() - started
        ticks += 1
    simulator = sum(t.get("simulator_step_excluded", []))
    controller = total - simulator
    sim_seconds = rt.engine.elapsed_seconds

    def stats(name: str) -> dict[str, float] | None:
        xs = sorted(t.get(name, []))
        if not xs:
            return None
        return {
            "calls": len(xs),
            "median_us": round(xs[len(xs) // 2] / 1000, 1),
            "p95_us": round(xs[int(0.95 * (len(xs) - 1))] / 1000, 1),
            "total_ms": round(sum(xs) / 1e6, 2),
        }

    return {
        "mode": mode.value,
        "scenario": SCENARIO,
        "simulated_seconds": sim_seconds,
        "ticks": ticks,
        "controller_cpu_ms_total": round(controller / 1e6, 1),
        "controller_cpu_ms_per_simulated_second": round(controller / 1e6 / sim_seconds, 3),
        "controller_cpu_percent_of_one_core": round(controller / 1e9 / sim_seconds * 100, 3),
        "components": {
            name: stats(name)
            for name in (
                "observer_drain",
                "classify_window",
                "capacity_observe",
                "policy_evaluate",
                "safety_guard",
            )
        },
        "simulator_cpu_ms_excluded": round(simulator / 1e6, 1),
    }


def main() -> None:
    result = {
        "machine": platform.processor() or platform.machine(),
        "python": platform.python_version(),
        "note": (
            "CPU time of the control process, simulator excluded. Measured on the development "
            "laptop, not on router hardware; a home router CPU is several times slower."
        ),
        "runs": [measure(mode) for mode in MODES],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    for r in result["runs"]:
        print(
            f"{r['mode']:<22} controller {r['controller_cpu_percent_of_one_core']}% of one core "
            f"({r['controller_cpu_ms_per_simulated_second']} ms CPU per second of traffic)"
        )
        for name, c in r["components"].items():
            if c:
                print(
                    f"    {name:<18} median {c['median_us']:>8} us"
                    f"  p95 {c['p95_us']:>8} us  x{c['calls']}"
                )
    print(f"machine: {result['machine']}")


if __name__ == "__main__":
    main()
