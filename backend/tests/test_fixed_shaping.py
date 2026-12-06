"""The fixed-shaping baseline: one FQ-CoDel queue at a fixed rate, set once.

It answers the obvious question a reviewer asks: "why not just switch on
FQ-CoDel at 95% of the plan rate?". For the comparison to be fair the
baseline must really be fixed: installed once, never adapted, never classified.
"""

from __future__ import annotations

from app.domain.enums import EventType, ExperimentMode, PolicyProfile, TrafficClass
from app.state import AppState
from tests.conftest import build_runtime, run_to_completion


def _events(state: AppState, runtime, kind: EventType):  # type: ignore[no-untyped-def]
    return [
        e
        for e in state.bus.recent(limit=100_000, experiment_id=runtime.experiment_id)
        if e.type is kind
    ]


class TestFixedShaping:
    def test_installs_one_queue_once_and_never_changes_it(self, state: AppState) -> None:
        runtime = build_runtime(state, mode=ExperimentMode.FIXED_SHAPING, duration=40.0)
        run_to_completion(runtime)

        applied = _events(state, runtime, EventType.POLICY_APPLIED)
        assert len(applied) == 1
        assert runtime.policy_changes == 1
        assert len(runtime.policy_history) == 1

        proposal = runtime.policy_history[0].proposal
        assert proposal.reason_codes == ["FIXED_SHAPING"]
        assert proposal.profile is PolicyProfile.CONSERVATIVE_SAFE
        assert [a.traffic_class for a in proposal.class_allocations] == [TrafficClass.UNKNOWN]
        assert [a.traffic_class for a in proposal.upload_class_allocations] == [
            TrafficClass.UNKNOWN
        ]

    def test_the_rate_is_a_fixed_share_of_the_plan_rate(self, state: AppState) -> None:
        runtime = build_runtime(state, mode=ExperimentMode.FIXED_SHAPING, duration=20.0)
        runtime.start()
        for _ in range(30):
            runtime.tick()
        plan_down, plan_up, down, up = runtime.fixed_shaping_rates()
        fraction = runtime.settings.fixed_shaping_fraction

        assert down == round(plan_down * fraction, 4)
        assert up == round(plan_up * fraction, 4)
        proposal = runtime.policy_history[0].proposal
        assert proposal.class_allocations[0].ceiling_mbps == down
        assert proposal.based_on_capacity_mbps == down
        assert runtime.shaped_total_mbps == down

    def test_every_flow_shares_the_one_queue(self, state: AppState) -> None:
        runtime = build_runtime(state, mode=ExperimentMode.FIXED_SHAPING, duration=20.0)
        run_to_completion(runtime)
        # No flow is marked into a class: the simulator puts all of them in
        # the default queue, exactly as the laboratory does with no selectors.
        assert all(
            runtime.engine.mark_for(flow_id) is TrafficClass.UNKNOWN
            for flow_id in runtime.flow_states
        )

    def test_it_never_runs_a_verification_or_a_second_decision(self, state: AppState) -> None:
        runtime = build_runtime(state, mode=ExperimentMode.FIXED_SHAPING, duration=40.0)
        run_to_completion(runtime)
        assert len(_events(state, runtime, EventType.POLICY_PROPOSED)) == 1
        assert not _events(state, runtime, EventType.POLICY_REJECTED)

    def test_the_mode_is_available_and_explained(self, state: AppState) -> None:
        runtime = build_runtime(state, mode=ExperimentMode.FIXED_SHAPING, duration=5.0)
        availability = runtime.mode_availability
        assert availability.available
        assert "FQ-CoDel" in availability.detail
        assert "never" in availability.detail.lower() or "No classification" in (
            availability.detail
        )

    def test_the_same_seed_reproduces_the_same_result(self, state: AppState) -> None:
        first = build_runtime(state, mode=ExperimentMode.FIXED_SHAPING, duration=20.0, seed=7)
        run_to_completion(first)
        second = build_runtime(state, mode=ExperimentMode.FIXED_SHAPING, duration=20.0, seed=7)
        run_to_completion(second)

        def medians(runtime) -> dict[str, float | None]:  # type: ignore[no-untyped-def]
            return {s.metric: s.median for s in runtime.report().summaries}

        assert medians(first) == medians(second)
