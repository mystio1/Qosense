"""The controller's side of the agent's enforcement watchdog, against a fake agent.

The watchdog itself runs in the laboratory agent and is tested there, including
with a real controller process killed mid-run. These tests check the other
half: the controller heartbeats after every completed LIVE tick, and when the
agent reports that its watchdog replaced the policy, the controller stops
believing its old policy is installed and says so.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.config import Settings
from app.domain.enums import DataMode, Direction, EventType, ExperimentMode
from app.domain.experiment import ExperimentCreateRequest
from app.lab.client import LabAgentError
from app.runtime.experiment import ExperimentRuntime
from app.state import AppState

EPOCH = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


class FakeAgent:
    """Answers the calls the LIVE runtime makes, from memory."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.ticks = 0
        self.heartbeats = 0
        self.applied: list[dict[str, Any]] = []
        self.recovery_count = 0
        self.last_recovery: dict[str, Any] | None = None
        self.down = False  # the agent cannot be reached
        self.probe_missing = False  # the agent answers, but its probe window is empty

    # lifecycle
    def list_scenarios(self) -> list[dict[str, Any]]:
        return [{"scenario_id": "iso_during_call", "flows": [
            {"name": "iso-download", "port": 5201, "protocol": "TCP"},
            {"name": "call-down", "port": 5202, "protocol": "UDP"},
        ]}]

    def start_scenario(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"notes": []}

    def stop_scenario(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"stopped": True}

    # measurement
    def get_metrics(self, window_seconds: float = 2.0) -> dict[str, Any]:
        self.ticks += 1
        if self.down:
            raise LabAgentError("connection refused")
        loaded = self.ticks > 3
        payload = {
            "elapsed_seconds": float(self.ticks),
            "probe": {"rtt_ms": 120.0 if loaded else 20.0, "rtt_min_ms": 20.0,
                      "jitter_ms": 2.0, "packet_loss_percent": 0.0},
            "flows": {
                "iso-download": {"direction": "DOWNLOAD", "protocol": "TCP",
                                 "throughput_mbps": 90.0 if loaded else 0.0,
                                 "running": loaded, "mean_packet_bytes": 1448.0,
                                 "total_bytes": self.ticks * 10_000_000},
                "call-down": {"direction": "DOWNLOAD", "protocol": "UDP",
                              "throughput_mbps": 1.5, "running": True,
                              "mean_packet_bytes": 200.0, "total_bytes": self.ticks * 180_000},
            },
            "classes": {"download": {}, "upload": {}},
            "directions": {
                "download": {"offered_mbps": 95.0, "served_mbps": 91.5},
                "upload": {"offered_mbps": 2.0, "served_mbps": 2.0},
            },
            "queues": {"gateway_download": {}, "gateway_upload": {}},
            "watchdog": {"recovery_count": self.recovery_count,
                         "last_recovery": self.last_recovery},
        }
        if self.probe_missing:
            payload["probe"] = {"rtt_ms": None, "rtt_min_ms": None, "jitter_ms": None,
                                "packet_loss_percent": None}
        return payload

    def heartbeat(self) -> dict[str, Any]:
        if self.down:
            raise LabAgentError("connection refused")
        self.heartbeats += 1
        return {"armed": bool(self.applied)}

    # enforcement
    def apply_policy(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.down:
            raise LabAgentError("connection refused")
        self.applied.append(payload)
        return {
            "status": "APPLIED", "policy_id": payload["policy_id"],
            "transaction_id": f"txn-{len(self.applied)}",
            "snapshot_id": f"snap-{len(self.applied)}",
            "apply_duration_ms": 40.0, "mismatches": [], "error": None,
            "read_back": {"source": "fake", "matches_intent": True,
                          "observed_class_rates_mbps": {}, "upload": {}, "download": {}},
        }

    def restore_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        return {"restored": True, "verified": True}

    def clear_policy(self) -> dict[str, Any]:
        return {"cleared": True}

    def watchdog_fires(self, silence: float = 3.4) -> None:
        self.recovery_count += 1
        self.last_recovery = {"heartbeat_silence_seconds": silence,
                              "outcome": "SAFE_PROFILE_VERIFIED", "recovery_ms": 120.0}


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    agent = FakeAgent()

    class _AgentClock(datetime):
        """LIVE ticks are stamped with wall time; here one tick is one second."""

        @classmethod
        def now(cls, tz=None):  # type: ignore[no-untyped-def,override]
            return EPOCH + timedelta(seconds=agent.ticks)

    monkeypatch.setattr("app.lab.source.datetime", _AgentClock)
    factory = lambda *a, **k: agent  # noqa: E731
    monkeypatch.setattr("app.runtime.experiment.LabAgentClient", factory)
    monkeypatch.setattr("app.control.lab_enforcer.LabAgentClient", factory)
    settings = Settings(
        env="test", autorun_experiment_loop=False, traffic_classifier_path="",
        lab_agent_url="http://agent.invalid", lab_agent_token="t",
        enable_live_enforcement=True, record_live_runs=False,
    )
    state = AppState.build(settings)
    runtime = ExperimentRuntime(
        ExperimentCreateRequest(
            scenario_id="iso_during_call", mode=ExperimentMode.TRADITIONAL_ADAPTIVE,
            data_mode=DataMode.LIVE, seed=1,
        ),
        settings, state.registry, state.bus,
    )
    return runtime, agent, state.bus


def _events(bus, kind: EventType) -> list[Any]:  # type: ignore[no-untyped-def]
    return [e for e in bus.recent(limit=10_000) if e.type is kind]


class TestHeartbeat:
    def test_every_completed_live_tick_sends_one_heartbeat(self, live) -> None:  # type: ignore[no-untyped-def]
        runtime, agent, _ = live
        runtime.start()
        for _ in range(12):
            runtime.tick()
        assert agent.heartbeats == agent.ticks == 12

    def test_a_tick_that_fails_part_way_sends_no_heartbeat(self, live, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        runtime, agent, _ = live
        runtime.start()
        runtime.tick()

        def broken(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("controller bug")

        monkeypatch.setattr(runtime, "_maybe_complete_verification", broken)
        with pytest.raises(RuntimeError):
            runtime.tick()
        assert agent.heartbeats == 1


class TestResynchronisation:
    def _run_until_applied(self, runtime, agent) -> None:  # type: ignore[no-untyped-def]
        runtime.start()
        for _ in range(30):
            runtime.tick()
            if agent.applied:
                return
        pytest.fail("the controller never applied a policy against the fake agent")

    def test_a_watchdog_recovery_is_noticed_and_trusted_state_is_dropped(self, live) -> None:  # type: ignore[no-untyped-def]
        runtime, agent, bus = live
        self._run_until_applied(runtime, agent)
        replaced = runtime.enforcer.installed_policy_id
        assert replaced is not None

        agent.watchdog_fires()
        runtime.tick()

        alerts = _events(bus, EventType.WATCHDOG_ALERT)
        assert len(alerts) == 1
        assert "known-safe profile" in alerts[0].summary
        assert runtime.watchdog.alert_count == 1
        # Whatever it does next, it never again claims the replaced policy is
        # installed, nor keeps verifying it.
        assert runtime.enforcer.installed_policy_id != replaced
        pending = runtime._pending_verification
        assert pending is None or pending[0] != replaced

    def test_the_controller_re_evaluates_after_a_recovery(self, live) -> None:  # type: ignore[no-untyped-def]
        runtime, agent, _ = live
        self._run_until_applied(runtime, agent)
        before = len(agent.applied)
        agent.watchdog_fires()
        for _ in range(8):
            runtime.tick()
        assert len(agent.applied) > before

    def test_recoveries_from_before_this_run_raise_no_alert(self, live) -> None:  # type: ignore[no-untyped-def]
        runtime, agent, bus = live
        agent.recovery_count = 4
        runtime.start()
        for _ in range(6):
            runtime.tick()
        assert _events(bus, EventType.WATCHDOG_ALERT) == []
        assert runtime.watchdog.alert_count == 0


class TestMissingMeasurements:
    """A gap in measurement is a gap, never a reading of zero delay."""

    def _loaded(self, runtime, agent) -> None:  # type: ignore[no-untyped-def]
        runtime.start()
        for _ in range(30):
            runtime.tick()
            if agent.applied:
                return
        pytest.fail("no policy was applied before the fault")

    def test_while_the_agent_is_unreachable_nothing_is_claimed_applied(self, live) -> None:  # type: ignore[no-untyped-def]
        runtime, agent, bus = live
        self._loaded(runtime, agent)
        applied_before = len(_events(bus, EventType.POLICY_APPLIED))
        estimate_before = runtime.capacity[Direction.DOWNLOAD].current().usable_capacity_mbps

        agent.down = True
        for _ in range(15):
            runtime.tick()

        assert len(_events(bus, EventType.POLICY_APPLIED)) == applied_before
        # Placeholder zeros did not move the capacity estimate.
        assert (
            runtime.capacity[Direction.DOWNLOAD].current().usable_capacity_mbps
            == estimate_before
        )

    def test_a_silent_probe_blocks_changes_once_measurements_are_stale(self, live) -> None:  # type: ignore[no-untyped-def]
        runtime, agent, bus = live
        self._loaded(runtime, agent)

        agent.probe_missing = True
        # Up to the 5 s freshness limit a change may still rest on the last
        # good measurement. Past it, nothing may be installed.
        for _ in range(6):
            runtime.tick()
        applied_at_limit = len(agent.applied)
        rejections_at_limit = len(_events(bus, EventType.POLICY_REJECTED))
        for _ in range(12):
            runtime.tick()

        assert len(agent.applied) == applied_at_limit
        stale = [
            e for e in _events(bus, EventType.POLICY_REJECTED)[rejections_at_limit:]
            if "measurements_fresh" in e.summary
        ]
        assert stale, "the Safety Guard never cited stale measurements"

    def test_measurement_age_grows_only_while_the_probe_is_silent(self, live) -> None:  # type: ignore[no-untyped-def]
        runtime, agent, _ = live
        runtime.start()
        for _ in range(3):
            runtime.tick()
        last_good = runtime._last_valid_measurement_at
        assert last_good is not None
        agent.probe_missing = True
        for _ in range(3):
            runtime.tick()
        assert runtime._last_valid_measurement_at == last_good
        assert runtime._measurement_age_seconds(last_good + timedelta(seconds=7)) == 7.0
        agent.probe_missing = False
        runtime.tick()
        assert runtime._last_valid_measurement_at != last_good

    def test_a_silent_probe_does_not_read_as_headroom(self, live) -> None:  # type: ignore[no-untyped-def]
        runtime, agent, _ = live
        self._loaded(runtime, agent)
        before = runtime.capacity[Direction.DOWNLOAD].current().usable_capacity_mbps

        agent.probe_missing = True  # traffic still flows; only delay is unknown
        for _ in range(20):
            runtime.tick()

        after = runtime.capacity[Direction.DOWNLOAD].current().usable_capacity_mbps
        assert after == before


def test_a_tick_without_a_probe_is_stored_as_missing_not_zero(live) -> None:  # type: ignore[no-untyped-def]
    runtime, agent, _ = live
    runtime.start()
    for _ in range(3):
        runtime.tick()
    assert runtime.latest_snapshot.added_delay_ms is not None
    agent.probe_missing = True
    runtime.tick()
    snapshot = runtime.latest_snapshot
    assert snapshot.added_delay_ms is None
    assert snapshot.rtt_ms is None
    assert snapshot.jitter_ms is None
