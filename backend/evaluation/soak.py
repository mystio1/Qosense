"""Soak test: an hour of back-to-back LIVE runs, checked for slow faults.

One backend process runs the shipped mode through the three laboratory
scenarios again and again, for ``--minutes`` (default 60). Each run also
opens a short priority lease, as a user would. After every run it records:

* **memory** of the backend and the laboratory agent, plus the agent's
  threads, open files and child processes: steady growth means a leak;
* **leftover shaping**: the kernel must hold no shaping once a run stops;
* **stuck leases**: every lease must have expired by the end of its run;
* **watchdog recoveries**: the agent's watchdog should never have to act;
* **invalid runs**: laboratory faults, as in the comparison.

The verdict compares the first and last quarter of the samples, so the
start-up cost of loading models is not mistaken for growth.

The backend keeps its most recent finished runs in memory on purpose
(``app/runtime/retention.py``). The soak keeps only ``SOAK_KEEP_FINISHED`` so
that this window fills within the first few runs, and leaves those runs out
of the growth checks: what is measured is growth beyond the window, a leak.

    QOSENSE_LAB_AGENT_TOKEN=... python -m evaluation.soak --minutes 60
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import statistics
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.enums import ExperimentMode
from app.main import create_app
from app.runtime import retention
from evaluation.compare_live import SCENARIOS, lab_plan, run_once
from evaluation.keep_awake import keep_awake

OUT = Path("evaluation/results/soak.json")
MODE = ExperimentMode.CLASSIFIER_ONLY
LEASE_SECONDS = 20.0
# Growth allowed between the first and last quarter of the samples.
MAX_BACKEND_GROWTH_MB = 50.0
MAX_AGENT_GROWTH_MB = 20.0
MAX_AGENT_FD_GROWTH = 5
MAX_AGENT_THREAD_GROWTH = 3
# The agent keeps its traffic servers and delay probe between runs on purpose,
# so the count is never zero; generators left behind by each run show as growth.
MAX_AGENT_CHILD_GROWTH = 2
# Finished runs the backend keeps during the soak, and the samples taken while
# that window is still filling (left out of the growth checks).
SOAK_KEEP_FINISHED = 3
# One run takes about 2.2 minutes. A longer gap between samples means the
# computer slept, which stops the controller and invalidates the soak.
MAX_MINUTES_BETWEEN_SAMPLES = 10.0
WARMUP_SAMPLES = SOAK_KEEP_FINISHED + 1


def backend_rss_mb() -> float | None:
    """This process's resident memory, without extra dependencies."""
    if sys.platform == "win32":

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        psapi = ctypes.windll.psapi  # type: ignore[attr-defined]
        # The handle is 64 bits wide: without these declarations ctypes cuts
        # it to a 32-bit int and the call fails.
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_ulong
        ]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        ok = psapi.GetProcessMemoryInfo(
            kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
        )
        return round(counters.WorkingSetSize / 1e6, 2) if ok else None
    try:
        pages = int(Path("/proc/self/statm").read_text().split()[1])
        return round(pages * os.sysconf("SC_PAGE_SIZE") / 1e6, 2)
    except (OSError, ValueError):
        return None


def _quarter_growth(samples: list[dict[str, Any]], key: str) -> float | None:
    values = [s[key] for s in samples if s.get(key) is not None]
    if len(values) < 4:
        return None
    quarter = max(1, len(values) // 4)
    return round(statistics.median(values[-quarter:]) - statistics.median(values[:quarter]), 2)


def verdict(samples: list[dict[str, Any]], warmup: int = 0) -> dict[str, Any]:
    """Pass or fail on each check, with the numbers behind it.

    The first ``warmup`` samples are left out of the growth checks only.
    """
    steady = samples[warmup:]
    growth = {
        key: _quarter_growth(steady, key)
        for key in (
            "backend_rss_mb",
            "agent_rss_mb",
            "agent_open_fds",
            "agent_threads",
            "agent_child_processes",
        )
    }
    limits = {
        "backend_rss_mb": MAX_BACKEND_GROWTH_MB,
        "agent_rss_mb": MAX_AGENT_GROWTH_MB,
        "agent_open_fds": MAX_AGENT_FD_GROWTH,
        "agent_threads": MAX_AGENT_THREAD_GROWTH,
        "agent_child_processes": MAX_AGENT_CHILD_GROWTH,
    }
    checks = {
        f"{key}_growth": {
            "value": value,
            "limit": limits[key],
            "passed": None if value is None else value <= limits[key],
        }
        for key, value in growth.items()
    }
    last = samples[-1] if samples else {}
    first = samples[0] if samples else {}
    checks["leftover_shaping"] = {
        "value": sum(1 for s in samples if s["shaping_left"]),
        "passed": not any(s["shaping_left"] for s in samples),
    }
    checks["stuck_leases"] = {
        "value": sum(s["leases_still_active"] for s in samples),
        "passed": all(s["leases_still_active"] == 0 for s in samples),
    }
    recoveries = (last.get("watchdog_recoveries") or 0) - (first.get("watchdog_recoveries") or 0)
    checks["watchdog_recoveries"] = {"value": recoveries, "passed": recoveries == 0}
    gaps = [
        later["elapsed_minutes"] - earlier["elapsed_minutes"]
        for earlier, later in zip(samples, samples[1:], strict=False)
    ]
    if samples:
        gaps.insert(0, samples[0]["elapsed_minutes"])
    longest = round(max(gaps), 2) if gaps else 0.0
    checks["computer_stayed_awake"] = {
        "value": longest,
        "limit": MAX_MINUTES_BETWEEN_SAMPLES,
        "passed": longest <= MAX_MINUTES_BETWEEN_SAMPLES,
    }
    invalid = sum(1 for s in samples if s["run_status"] != "COMPLETED")
    checks["invalid_runs"] = {"value": invalid, "passed": invalid == 0}
    # Too short a soak to measure growth is not a pass.
    results = [c["passed"] for c in checks.values()]
    return {"passed": None not in results and all(results), "checks": checks}


class Agent:
    def __init__(self, url: str, token: str) -> None:
        self._http = httpx.Client(
            base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=10
        )

    def get(self, path: str) -> dict[str, Any]:
        response = self._http.get(path)
        response.raise_for_status()
        return response.json()


def sample(
    run: dict[str, Any], agent: Agent, leases: list[dict[str, Any]], started: float
) -> dict[str, Any]:
    process = agent.get("/process")
    tc = agent.get("/tc-state")
    watchdog = agent.get("/watchdog")
    shaped = any(
        (tc.get(direction) or {}).get("class_ceilings_mbps") for direction in ("upload", "download")
    )
    rss_kb = process.get("rss_kb")
    return {
        "elapsed_minutes": round((time.monotonic() - started) / 60.0, 2),
        "scenario_id": run["scenario_id"],
        "seed": run["seed"],
        "run_status": run["status"],
        "added_delay_p95_ms": run["added_delay_p95_ms"],
        "backend_rss_mb": backend_rss_mb(),
        "backend_threads": threading.active_count(),
        "agent_rss_mb": round(rss_kb / 1000.0, 2) if rss_kb is not None else None,
        "agent_threads": process.get("threads"),
        "agent_open_fds": process.get("open_fds"),
        "agent_child_processes": process.get("child_processes"),
        "shaping_left": shaped,
        "leases_opened": len(leases),
        "leases_still_active": sum(1 for lease in leases if lease.get("status") == "ACTIVE"),
        "watchdog_recoveries": watchdog.get("recovery_count"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--minutes", type=float, default=60.0)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument(
        "--agent-url", default=os.environ.get("QOSENSE_LAB_AGENT_URL", "http://127.0.0.1:8100")
    )
    args = parser.parse_args()
    token = os.environ.get("QOSENSE_LAB_AGENT_TOKEN", "")
    if not token:
        raise SystemExit("Set QOSENSE_LAB_AGENT_TOKEN to the running agent's token.")

    plan = lab_plan(args.agent_url, token)
    agent = Agent(args.agent_url, token)
    settings = Settings(
        lab_agent_url=args.agent_url, lab_agent_token=token, enable_live_enforcement=True
    )
    retention.KEEP_FINISHED = SOAK_KEEP_FINISHED
    samples: list[dict[str, Any]] = []
    started = time.monotonic()
    started_at = datetime.now(UTC).isoformat()
    args.out.parent.mkdir(parents=True, exist_ok=True)

    with keep_awake() as awake, TestClient(create_app(settings)) as client:
        print(f"asked the computer not to sleep: {awake}", flush=True)
        run_number = 0
        while time.monotonic() - started < args.minutes * 60.0:
            scenario_id = SCENARIOS[run_number % len(SCENARIOS)]
            opened: list[str] = []

            def open_lease(runtime: Any, opened: list[str] = opened) -> None:
                target = sorted(d.device_id for d in runtime.topology.devices)[0]
                response = client.post(
                    "/api/v1/intents",
                    json={
                        "target_id": target,
                        "duration_seconds": LEASE_SECONDS,
                        "reason": "soak test",
                        "experiment_id": runtime.experiment_id,
                    },
                )
                if response.status_code == 201:
                    opened.append(response.json()["intent_id"])

            run = run_once(client, plan[scenario_id], MODE, 3000 + run_number, open_lease)
            leases = [
                lease
                for lease in client.get(
                    "/api/v1/intents", params={"experiment_id": run["experiment_id"]}
                ).json()
                if lease["intent_id"] in opened
            ] if run.get("experiment_id") else []
            row = sample(run, agent, leases, started)
            samples.append(row)
            print(
                f"  {row['elapsed_minutes']:6.1f} min  {scenario_id:<22} {row['run_status']:<10}"
                f" backend {row['backend_rss_mb']} MB  agent {row['agent_rss_mb']} MB"
                f" fds {row['agent_open_fds']} children {row['agent_child_processes']}"
                f" shaping left {row['shaping_left']} leases active {row['leases_still_active']}",
                flush=True,
            )
            run_number += 1
            args.out.write_text(
                json.dumps(
                    {
                        "data_mode": "LIVE",
                        "mode": MODE.value,
                        "started_at": started_at,
                        "minutes_requested": args.minutes,
                        "backend_keeps_finished_runs": SOAK_KEEP_FINISHED,
                        "warmup_samples": WARMUP_SAMPLES,
                        "samples": samples,
                        "verdict": verdict(samples, WARMUP_SAMPLES),
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
    result = verdict(samples, WARMUP_SAMPLES)
    print(f"{len(samples)} runs in {round((time.monotonic() - started) / 60, 1)} min -> {args.out}")
    for name, check in result["checks"].items():
        print(f"  {name:<28} {check['value']!s:<10} {'pass' if check['passed'] else 'FAIL'}")
    print("SOAK PASSED" if result["passed"] else "SOAK FAILED")


if __name__ == "__main__":
    main()
