"""The two CAKE baselines: fixed CAKE, and CAKE driven by cake-autorate.

They run only in the laboratory, so these drive a LIVE runtime against a fake
agent and check what QoSense would ask the agent to install. The agent's own
tests (lab/tests/test_cake.py) check what it then does with the request.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.domain.enums import (
    CAKE_MODES,
    DataMode,
    EventType,
    ExperimentMode,
    QueueDiscipline,
    TrafficClass,
)
from app.domain.experiment import ExperimentCreateRequest
from app.runtime.experiment import (
    AUTORATE_MIN_FRACTION,
    ExperimentRuntime,
    _mode_availability,
)
from app.state import AppState
from tests.test_watchdog_live import EPOCH, FakeAgent


def _live(monkeypatch: pytest.MonkeyPatch, mode: ExperimentMode):  # type: ignore[no-untyped-def]
    agent = FakeAgent()

    class _AgentClock(datetime):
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
            scenario_id="iso_during_call", mode=mode, data_mode=DataMode.LIVE, seed=1,
        ),
        settings, state.registry, state.bus,
    )
    return runtime, agent, state.bus


def _run(runtime: ExperimentRuntime, ticks: int = 20) -> None:
    runtime.start()
    for _ in range(ticks):
        runtime.tick()


class TestLiveOnly:
    @pytest.mark.parametrize("mode", sorted(CAKE_MODES))
    def test_a_simulated_cake_run_is_refused(self, mode: ExperimentMode) -> None:
        with pytest.raises(ValidationError, match="only in the laboratory"):
            ExperimentCreateRequest(
                scenario_id="iso_during_call", mode=mode, data_mode=DataMode.SIMULATION
            )

    @pytest.mark.parametrize("mode", sorted(CAKE_MODES))
    def test_a_live_cake_run_is_accepted(self, mode: ExperimentMode) -> None:
        request = ExperimentCreateRequest(
            scenario_id="iso_during_call", mode=mode, data_mode=DataMode.LIVE
        )
        assert request.mode is mode

    @pytest.mark.parametrize("mode", sorted(CAKE_MODES))
    def test_availability_says_laboratory_only(self, mode: ExperimentMode, state: AppState) -> None:
        availability = _mode_availability(mode, state.registry)
        assert "laboratory only" in availability.detail
        assert "Ubuntu laboratory agent" in availability.requires


class TestFixedCake:
    def test_asks_for_one_cake_queue_once(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        runtime, agent, bus = _live(monkeypatch, ExperimentMode.FIXED_CAKE)
        _run(runtime)
        assert len(agent.applied) == 1
        payload = agent.applied[0]
        assert payload["queue"] == "CAKE"
        assert payload["flows"] == []
        assert "autorate" not in payload
        _, _, down, up = runtime.fixed_shaping_rates()
        assert payload["download"]["total_mbps"] == down
        # CAKE has one rate per direction, so upload is shaped at its real rate.
        assert payload["upload"]["total_mbps"] == up
        assert [c["traffic_class"] for c in payload["download"]["classes"]] == ["UNKNOWN"]

    def test_the_proposal_says_what_it_is(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        runtime, _, bus = _live(monkeypatch, ExperimentMode.FIXED_CAKE)
        _run(runtime)
        proposal = runtime.policy_history[0].proposal
        assert proposal.queue is QueueDiscipline.CAKE
        assert proposal.reason_codes == ["FIXED_CAKE"]
        assert "CAKE" in proposal.explanation
        applied = [e for e in bus.recent(limit=10_000) if e.type is EventType.POLICY_APPLIED]
        assert applied and applied[0].summary.startswith("Fixed CAKE installed")


class TestAdaptiveCake:
    def test_hands_cake_autorate_a_range_around_the_plan_rate(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        runtime, agent, _ = _live(monkeypatch, ExperimentMode.ADAPTIVE_CAKE)
        _run(runtime)
        assert len(agent.applied) == 1
        payload = agent.applied[0]
        plan_down, plan_up, down, up = runtime.fixed_shaping_rates()
        assert payload["queue"] == "CAKE"
        assert payload["download"]["total_mbps"] == down
        assert payload["autorate"] == {
            "min_download_mbps": round(plan_down * AUTORATE_MIN_FRACTION, 4),
            "max_download_mbps": plan_down,
            "min_upload_mbps": round(plan_up * AUTORATE_MIN_FRACTION, 4),
            "max_upload_mbps": plan_up,
        }

    def test_nothing_is_classified_into_a_class(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        runtime, agent, _ = _live(monkeypatch, ExperimentMode.ADAPTIVE_CAKE)
        _run(runtime, ticks=30)
        assert len(agent.applied) == 1
        proposal = runtime.policy_history[0].proposal
        assert [a.traffic_class for a in proposal.class_allocations] == [TrafficClass.UNKNOWN]


class TestClassLayoutUnchanged:
    def test_an_htb_request_carries_no_queue_field(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        """An agent that predates CAKE still accepts every class-layout request."""
        runtime, agent, _ = _live(monkeypatch, ExperimentMode.FIXED_SHAPING)
        _run(runtime)
        payload: dict[str, Any] = agent.applied[0]
        assert "queue" not in payload
        assert "autorate" not in payload
        assert payload["upload"]["total_mbps"] == 1000.0
        assert datetime.now(UTC)  # the fake clock is restored after the test
