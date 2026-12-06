"""Fault injection against the real laboratory, with real processes.

Two faults, each ending in a state read back from the kernel:

1. **Controller killed.** A LIVE experiment runs in its own controller
   process. Once the controller has applied a policy, the process is killed
   without warning. The laboratory agent's watchdog must notice the missing
   heartbeats and install the known-safe profile, verified by read-back.
2. **Agent restarted with shaping installed** (``--agent-restart``). The agent
   process is killed while a controller policy is in the kernel and started
   again. Nothing is watching that policy any more, so the new agent must
   remove it at start-up and verify the gateway is unshaped.

Results go to ``evaluation/results/fault_injection.json``. Run from
``backend/`` with the agent running::

    QOSENSE_LAB_AGENT_TOKEN=... python -m evaluation.fault_injection [--agent-restart]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

AGENT_URL = os.environ.get("QOSENSE_LAB_AGENT_URL", "http://127.0.0.1:8100")
RESULTS = Path("evaluation/results/fault_injection.json")

# The controller process: one LIVE experiment, driven by the app's own loop.
CONTROLLER = r"""
import sys, time
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app
settings = Settings(lab_agent_url=sys.argv[1], lab_agent_token=sys.argv[2],
                    enable_live_enforcement=True, autorun_experiment_loop=True)
with TestClient(create_app(settings)) as c:
    r = c.post("/api/v1/experiments", json={"scenario_id": "iso_during_call",
               "mode": "TRADITIONAL_ADAPTIVE", "data_mode": "LIVE", "seed": 7})
    r.raise_for_status()
    eid = r.json()["config"]["experiment_id"]
    c.post(f"/api/v1/experiments/{eid}/start").raise_for_status()
    print("STARTED", eid, flush=True)
    while True:
        time.sleep(1)
"""


class Agent:
    def __init__(self, token: str) -> None:
        self._client = httpx.Client(
            base_url=AGENT_URL, headers={"Authorization": f"Bearer {token}"}, timeout=10.0
        )

    def get(self, path: str) -> dict[str, Any]:
        response = self._client.get(path)
        response.raise_for_status()
        return response.json()

    def post(self, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        response = self._client.post(path, json=body or {})
        response.raise_for_status()
        return response.json()

    def healthy(self) -> bool:
        try:
            return self._client.get("/health", timeout=1.0).status_code == 200
        except httpx.HTTPError:
            return False


def _wait(condition, timeout: float, interval: float = 0.05) -> bool:  # type: ignore[no-untyped-def]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(interval)
    return False


def _download_classes(agent: Agent) -> dict[str, float]:
    state = agent.get("/tc-state")
    download = state.get("download") or {}
    return dict(download.get("class_ceilings_mbps") or {})


def _probe_rtt(agent: Agent) -> float | None:
    return (agent.get("/metrics?window_seconds=2").get("probe") or {}).get("rtt_ms")


def controller_killed(agent: Agent, token: str) -> dict[str, Any]:
    print("fault 1: controller process killed mid-run")
    before = agent.get("/watchdog")["recovery_count"]
    process = subprocess.Popen(  # noqa: S603 - fixed interpreter and script
        [sys.executable, "-c", CONTROLLER, AGENT_URL, token],
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    try:
        if not _wait(lambda: agent.get("/watchdog")["armed"], timeout=90, interval=0.5):
            raise SystemExit("the controller never applied a policy")
        time.sleep(6)  # let the controller settle under its own policy
        controller_policy = agent.get("/watchdog")["armed_by_policy_id"]
        classes_before = _download_classes(agent)
        rtt_before = _probe_rtt(agent)

        killed_at = time.monotonic()
        process.kill()
        process.wait(timeout=10)
        if not _wait(lambda: agent.get("/watchdog")["recovery_count"] > before, timeout=15):
            raise SystemExit("the watchdog did not act within 15 s")
        detected_after = time.monotonic() - killed_at
        record = agent.get("/watchdog")["last_recovery"]
        classes_after = _download_classes(agent)
        time.sleep(4)
        rtt_after = _probe_rtt(agent)  # generators still running, controller gone
    finally:
        if process.poll() is None:
            process.kill()
        agent.post("/scenario/stop")

    result = {
        "fault": "CONTROLLER_PROCESS_KILLED",
        "controller_policy_id": controller_policy,
        "download_classes_before": classes_before,
        "download_classes_after": classes_after,
        "kill_to_verified_safe_seconds": round(detected_after, 3),
        "watchdog_record": record,
        "probe_rtt_ms_before_kill": rtt_before,
        "probe_rtt_ms_under_safe_profile": rtt_after,
        "passed": (
            record.get("outcome") == "SAFE_PROFILE_VERIFIED"
            and set(classes_after) == {"UNKNOWN"}
        ),
    }
    print(json.dumps(result, indent=2))
    return result


def agent_restarted(agent: Agent, token: str) -> dict[str, Any]:
    print("fault 2: agent restarted with a controller policy installed")
    agent.post("/reset")
    payload = {
        "policy_id": "policy-fault-orphan",
        "profile": "PROTECT_INTERACTIVE",
        "download": {"total_mbps": 80.0, "classes": [
            {"traffic_class": "INTERACTIVE", "ceiling_mbps": 8.0, "floor_mbps": 4.0},
            {"traffic_class": "BULK", "ceiling_mbps": 60.0, "floor_mbps": 2.0}]},
        "upload": {"total_mbps": 1000.0, "classes": [
            {"traffic_class": "BULK", "ceiling_mbps": 1000.0, "floor_mbps": 1.0}]},
        "flows": [],
    }
    assert agent.post("/policy/apply", payload)["status"] == "APPLIED"
    classes_before = _download_classes(agent)

    subprocess.run(  # noqa: S603, S607 - fixed command
        ["wsl.exe", "-d", "Ubuntu-24.04", "-u", "root", "--", "pkill", "-9", "-f",
         "[u]vicorn agent.service"], check=False,
    )
    if not _wait(lambda: not agent.healthy(), timeout=10, interval=0.2):
        raise SystemExit("the agent did not stop")
    stopped_at = time.monotonic()
    # WSL stops processes once no wsl.exe session holds them, so the agent is
    # restarted as a long-lived wsl.exe process. It outlives this script.
    lab = Path(__file__).resolve().parents[2] / "lab"
    lab_in_wsl = "/mnt/" + lab.drive[0].lower() + lab.as_posix()[2:]
    subprocess.Popen(  # noqa: S603, S607 - fixed command
        ["wsl.exe", "-d", "Ubuntu-24.04", "-u", "root", "--", "bash", "-c",
         f"cd '{lab_in_wsl}' && QOSENSE_LAB_AGENT_TOKEN={token} bash scripts/run-agent.sh"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    if not _wait(agent.healthy, timeout=60, interval=0.5):
        raise SystemExit("the agent did not come back")
    back_after = time.monotonic() - stopped_at
    state = agent.get("/watchdog")
    classes_after = _download_classes(agent)
    record = state.get("last_recovery") or {}
    result = {
        "fault": "AGENT_RESTARTED_WITH_SHAPING_INSTALLED",
        "download_classes_before": classes_before,
        "download_classes_after_restart": classes_after,
        "agent_back_after_seconds": round(back_after, 3),
        "startup_record": record,
        "passed": (
            record.get("trigger") == "AGENT_START_FOUND_UNWATCHED_SHAPING"
            and record.get("outcome") == "SHAPING_REMOVED_VERIFIED"
            and not classes_after
        ),
    }
    print(json.dumps(result, indent=2))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--agent-restart", action="store_true",
                        help="Also kill and restart the agent (fault 2).")
    args = parser.parse_args()
    token = os.environ.get("QOSENSE_LAB_AGENT_TOKEN")
    if not token:
        raise SystemExit("Set QOSENSE_LAB_AGENT_TOKEN to the running agent's token.")
    agent = Agent(token)
    if not agent.healthy():
        raise SystemExit(f"No laboratory agent at {AGENT_URL}.")

    results = [controller_killed(agent, token)]
    if args.agent_restart:
        results.append(agent_restarted(agent, token))

    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps({
        "generated_at": datetime.now(UTC).isoformat(),
        "data_mode": "LIVE",
        "host": "Ubuntu 24.04 on WSL2 (development laptop)",
        "faults": results,
    }, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {RESULTS}; passed {sum(r['passed'] for r in results)}/{len(results)}")


if __name__ == "__main__":
    main()
