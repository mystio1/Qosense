"""Controller adaptation: resizing, asymmetric steps, priority floors, drop detection.

Each test pins one behaviour found missing on 28 November 2026, when the
laboratory showed a link that fell from 100 to 20 Mbps staying shaped at
53.6 Mbps with 450 to 800 ms of added delay for over a minute.
"""

from __future__ import annotations

import statistics
from datetime import UTC, datetime, timedelta

from app.config import Settings
from app.control.capacity import CapacityEstimator
from app.control.policy_engine import MIN_HEADROOM_MBPS, PolicyEngine
from app.control.safety_guard import SafetyGuard
from app.domain.enums import (
    DataMode,
    DataQuality,
    Direction,
    ExperimentMode,
    PolicyProfile,
    TrafficClass,
)
from app.domain.experiment import ExperimentCreateRequest
from app.domain.metrics import CapacityEstimate
from app.domain.policy import ClassAllocation
from app.runtime.experiment import _materially_different
from app.state import AppState

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _capacity(usable: float, quality: DataQuality = DataQuality.GOOD) -> CapacityEstimate:
    return CapacityEstimate(
        direction=Direction.DOWNLOAD,
        usable_capacity_mbps=usable,
        delivery_rate_sample_mbps=usable,
        sample_count=5,
        sample_window_seconds=10.0,
        ewma_alpha=0.25,
        quality=quality,
        saturated_observation=True,
        reason="test",
        updated_at=T0,
        fallback_capacity_mbps=None,
    )


def _alloc(cls: TrafficClass, ceiling: float, floor: float = 0.0) -> ClassAllocation:
    return ClassAllocation(
        traffic_class=cls,
        ceiling_mbps=ceiling,
        guaranteed_floor_mbps=floor,
        share_of_capacity_percent=None,
    )


# ---------------------------------------------------------------------------
# Step bound is asymmetric
# ---------------------------------------------------------------------------


class TestAsymmetricStep:
    def test_tightening_happens_at_once(self) -> None:
        engine = PolicyEngine(Settings())
        current = [_alloc(TrafficClass.BULK, 90.0)]
        bounded = engine._bound_step([_alloc(TrafficClass.BULK, 15.0)], current, 19.0)
        assert bounded[0].ceiling_mbps == 15.0

    def test_loosening_is_still_limited(self) -> None:
        settings = Settings()
        engine = PolicyEngine(settings)
        current = [_alloc(TrafficClass.BULK, 10.0)]
        bounded = engine._bound_step([_alloc(TrafficClass.BULK, 90.0)], current, 100.0)
        limit = 100.0 * settings.max_policy_rate_step_percent / 100.0
        assert bounded[0].ceiling_mbps <= 10.0 + limit
        assert bounded[0].ceiling_mbps > 10.0

    def test_the_safety_guard_applies_the_same_rule(self) -> None:
        guard = SafetyGuard(Settings())
        current = [_alloc(TrafficClass.BULK, 90.0)]
        engine = PolicyEngine(Settings())
        down = engine._bound_step([_alloc(TrafficClass.BULK, 10.0)], current, 19.0)
        proposal = type("P", (), {"class_allocations": down})()
        check = guard._check_rate_change(proposal, current, _capacity(19.0))  # type: ignore[arg-type]
        assert check.passed, check.detail
        up_proposal = type("P", (), {"class_allocations": [_alloc(TrafficClass.BULK, 90.0)]})()
        check = guard._check_rate_change(  # type: ignore[arg-type]
            up_proposal, [_alloc(TrafficClass.BULK, 10.0)], _capacity(100.0)
        )
        assert not check.passed


# ---------------------------------------------------------------------------
# Allocation shape
# ---------------------------------------------------------------------------


class TestAllocationShape:
    def _build(self, profile: PolicyProfile, demand: dict[TrafficClass, float], usable: float):  # type: ignore[no-untyped-def]
        return {
            a.traffic_class: a
            for a in PolicyEngine(Settings())._build_allocations(profile, demand, usable, []) or []
        }

    def test_floors_fit_the_capacity_in_priority_order(self) -> None:
        demand = {
            TrafficClass.INTERACTIVE: 3.0,
            TrafficClass.STREAMING_LIKE: 30.0,
            TrafficClass.BULK: 400.0,
        }
        allocs = self._build(PolicyProfile.PROTECT_INTERACTIVE, demand, 19.0)
        floors = sum(a.guaranteed_floor_mbps for a in allocs.values())
        assert floors <= 19.0 + 1e-6
        # The call is covered in full before streaming gets anything.
        assert allocs[TrafficClass.INTERACTIVE].guaranteed_floor_mbps >= 3.0
        # Bulk keeps its minimum: no starvation.
        assert allocs[TrafficClass.BULK].guaranteed_floor_mbps > 0

    def test_elastic_classes_may_borrow_the_whole_rate_when_protecting(self) -> None:
        demand = {TrafficClass.GAMING_LIKE: 0.6, TrafficClass.STREAMING_LIKE: 20.0}
        allocs = self._build(PolicyProfile.PROTECT_INTERACTIVE, demand, 42.0)
        assert allocs[TrafficClass.STREAMING_LIKE].ceiling_mbps == 42.0

    def test_limit_bulk_actually_limits_bulk(self) -> None:
        demand = {TrafficClass.INTERACTIVE: 3.0, TrafficClass.BULK: 400.0}
        allocs = self._build(PolicyProfile.LIMIT_BULK, demand, 95.0)
        assert allocs[TrafficClass.BULK].ceiling_mbps < 95.0

    def test_delay_sensitive_classes_keep_headroom_under_rebalancing(self) -> None:
        demand = {TrafficClass.INTERACTIVE: 1.6, TrafficClass.BULK: 400.0}
        allocs = self._build(PolicyProfile.REBALANCE_CLASSES, demand, 19.0)
        assert allocs[TrafficClass.INTERACTIVE].ceiling_mbps >= 1.6 + MIN_HEADROOM_MBPS - 1e-6

    def test_limit_bulk_is_ineligible_without_bulk(self) -> None:
        state = AppState.build(Settings(env="test", autorun_experiment_loop=False))
        runtime = state.manager.create(
            ExperimentCreateRequest(
                scenario_id="three_streams_gaming",
                mode=ExperimentMode.TRADITIONAL_ADAPTIVE,
                data_mode=DataMode.SIMULATION,
                seed=1,
                duration_seconds=40,
            )
        )
        # Record what the engine was given beside what it returned. The rule
        # set sometimes labels a stream as bulk, and then limiting "bulk" is a
        # legitimate choice from the controller's point of view, so only
        # evaluations in which the controller itself saw no bulk demand count.
        seen = []
        evaluate = runtime.policy_engine.evaluate

        def recorded(inputs):  # type: ignore[no-untyped-def]
            proposal = evaluate(inputs)
            seen.append((inputs.class_demand_mbps.get(TrafficClass.BULK, 0.0), proposal))
            return proposal

        runtime.policy_engine.evaluate = recorded  # type: ignore[method-assign]
        runtime.start()
        while runtime.status.value == "RUNNING":
            runtime.tick()
        no_bulk = [proposal for bulk, proposal in seen if bulk <= 0]
        assert no_bulk
        for proposal in no_bulk:
            assert proposal.profile is not PolicyProfile.LIMIT_BULK
            limit = [c for c in proposal.candidates if c.profile is PolicyProfile.LIMIT_BULK]
            assert limit
            assert "VIOLATION_NO_BULK_FLOW_TO_LIMIT" in limit[0].hard_constraint_violations


# ---------------------------------------------------------------------------
# Resizing an installed profile
# ---------------------------------------------------------------------------


class TestMaterialChange:
    def _proposal(self, total: float, allocs: list[ClassAllocation]):  # type: ignore[no-untyped-def]
        return type("P", (), {"based_on_capacity_mbps": total, "class_allocations": allocs})()

    def test_a_large_drop_in_total_is_material(self) -> None:
        installed = [_alloc(TrafficClass.BULK, 90.0)]
        assert _materially_different(
            self._proposal(19.0, [_alloc(TrafficClass.BULK, 15.0)]), installed, 95.0, 19.0
        )

    def test_estimate_jitter_is_not_material(self) -> None:
        installed = [_alloc(TrafficClass.BULK, 90.0)]
        assert not _materially_different(
            self._proposal(93.0, [_alloc(TrafficClass.BULK, 89.0)]), installed, 95.0, 95.0
        )

    def test_a_changed_class_set_is_material(self) -> None:
        installed = [_alloc(TrafficClass.BULK, 90.0)]
        proposal = self._proposal(
            95.0, [_alloc(TrafficClass.BULK, 90.0), _alloc(TrafficClass.INTERACTIVE, 4.0)]
        )
        assert _materially_different(proposal, installed, 95.0, 95.0)


# ---------------------------------------------------------------------------
# Capacity estimator
# ---------------------------------------------------------------------------


def _feed(est: CapacityEstimator, t: float, **kw: float) -> CapacityEstimate:
    return est.observe(now=T0 + timedelta(seconds=t), elapsed_seconds=t, **kw)  # type: ignore[arg-type]


class TestCapacityDropDetection:
    def test_our_own_shaping_still_does_not_ratchet_the_estimate(self) -> None:
        est = CapacityEstimator(Settings(), Direction.DOWNLOAD)
        for i in range(50):
            _feed(
                est,
                i * 0.2,
                served_mbps=95.0,
                offered_mbps=100.0,
                queue_occupancy_percent=10.0,
                added_delay_ms=10.0,
                shaped_total_mbps=None,
            )
        before = est.current(T0 + timedelta(seconds=10)).usable_capacity_mbps
        for i in range(50, 400):
            _feed(
                est,
                i * 0.2,
                served_mbps=60.0,
                offered_mbps=60.0,
                queue_occupancy_percent=0.0,
                added_delay_ms=0.5,
                shaped_total_mbps=62.0,
            )
        after = est.current(T0 + timedelta(seconds=80))
        # Never pulled down by our own shaping; probing may raise it.
        assert after.usable_capacity_mbps is not None and before is not None
        assert after.usable_capacity_mbps >= before
        # Delivering the shaped rate without a queue confirms the estimate.
        assert after.quality is DataQuality.GOOD


# ---------------------------------------------------------------------------
# End to end on the corrected simulator
# ---------------------------------------------------------------------------


class TestBottleneckDropRecovery:
    def test_delay_recovers_after_the_link_falls_from_100_to_20(self) -> None:
        state = AppState.build(
            Settings(env="test", autorun_experiment_loop=False, traffic_classifier_path="")
        )
        runtime = state.manager.create(
            ExperimentCreateRequest(
                scenario_id="bottleneck_drop",
                mode=ExperimentMode.TRADITIONAL_ADAPTIVE,
                data_mode=DataMode.SIMULATION,
                seed=1,
            )
        )
        delays: list[tuple[float, float]] = []
        step = runtime.engine.step

        def observed():  # type: ignore[no-untyped-def]
            result = step()
            delays.append((result.elapsed_seconds, result.added_delay_ms))
            return result

        runtime.engine.step = observed  # type: ignore[method-assign]
        runtime.start()
        while runtime.status.value == "RUNNING":
            runtime.tick()
        after = [d for t, d in delays if t >= 60.0]
        assert statistics.median(after) < 10.0
        assert runtime.safety_rejections == 0

    def test_simulated_ticks_are_stamped_with_simulated_time(self) -> None:
        state = AppState.build(Settings(env="test", autorun_experiment_loop=False))
        runtime = state.manager.create(
            ExperimentCreateRequest(
                scenario_id="iso_during_call",
                mode=ExperimentMode.NO_QOS,
                data_mode=DataMode.SIMULATION,
                seed=1,
                duration_seconds=30,
            )
        )
        first = runtime.engine.step()
        for _ in range(49):
            last = runtime.engine.step()
        gap = (last.timestamp - first.timestamp).total_seconds()
        assert abs(gap - (last.elapsed_seconds - first.elapsed_seconds)) < 1e-6


# ---------------------------------------------------------------------------
# Probe overshoot (simulated delay p95 was 35 to 58 ms before these)
# ---------------------------------------------------------------------------


class TestProbeOvershoot:
    def test_probing_pauses_once_ahead_of_the_applied_rate_without_lowering(self) -> None:
        from app.control.capacity import MAX_PROBE_LEAD_FRACTION

        settings = Settings()
        est = CapacityEstimator(settings, Direction.DOWNLOAD)
        for i in range(20):
            _feed(
                est,
                i * 0.2,
                served_mbps=95.0,
                offered_mbps=100.0,
                queue_occupancy_percent=10.0,
                added_delay_ms=20.0,
                shaped_total_mbps=None,
            )
        for i in range(20, 200):
            _feed(
                est,
                i * 0.2,
                served_mbps=90.0,
                offered_mbps=90.0,
                queue_occupancy_percent=0.0,
                added_delay_ms=0.5,
                shaped_total_mbps=90.0,
            )
        raw = est._estimate_mbps
        assert raw is not None
        # Probing really happened (without this the test passes if it never does)...
        assert raw > 95.0
        # ...and it stopped one lead step above the applied rate.
        ceiling = 90.0 / settings.capacity_headroom_fraction * (1 + MAX_PROBE_LEAD_FRACTION)
        assert raw <= ceiling + 1e-6

    def test_the_shaped_total_rises_at_most_one_step_per_resize(self) -> None:
        from app.control.policy_engine import MAX_TOTAL_RISE_FRACTION

        state = AppState.build(Settings(env="test", autorun_experiment_loop=False))
        runtime = state.manager.create(
            ExperimentCreateRequest(
                scenario_id="iso_during_call",
                mode=ExperimentMode.TRADITIONAL_ADAPTIVE,
                data_mode=DataMode.SIMULATION,
                seed=1,
            )
        )
        totals: list[float] = []
        runtime.start()
        while runtime.status.value == "RUNNING":
            runtime.tick()
            if runtime.shaped_total_mbps and (
                not totals or totals[-1] != runtime.shaped_total_mbps
            ):
                totals.append(runtime.shaped_total_mbps)
        rises = [b / a - 1 for a, b in zip(totals, totals[1:], strict=False) if b > a]
        assert all(r <= MAX_TOTAL_RISE_FRACTION + 1e-6 for r in rises)

    def test_tightening_is_not_held_back_but_loosening_is(self) -> None:
        settings = Settings()
        guard = SafetyGuard(settings)
        held = guard._check_hold_time(True, 1.0, tightening=False)
        free = guard._check_hold_time(True, 1.0, tightening=True)
        assert not held.passed
        assert free.passed
        assert "lowers" in free.detail


class TestProtectedClassCap:
    def test_a_greedy_flow_in_a_protected_class_cannot_take_the_tier(self) -> None:
        from app.control.policy_engine import DELAY_SENSITIVE_CLASS_CAP_SHARE

        engine = PolicyEngine(Settings())
        honest = engine._priority_floors(
            {TrafficClass.INTERACTIVE: 3.2, TrafficClass.GAMING_LIKE: 0.6}, 95.0
        )
        mislabelled = engine._priority_floors(
            {TrafficClass.INTERACTIVE: 93.2, TrafficClass.GAMING_LIKE: 0.6}, 95.0
        )
        budget = 95.0 * 0.9
        assert (
            mislabelled[TrafficClass.INTERACTIVE] <= budget * DELAY_SENSITIVE_CLASS_CAP_SHARE + 1e-6
        )
        # The real game keeps exactly what it had without the greedy flow.
        assert mislabelled[TrafficClass.GAMING_LIKE] == honest[TrafficClass.GAMING_LIKE]

    def test_a_small_link_is_not_capped_below_a_real_call(self) -> None:
        engine = PolicyEngine(Settings())
        floors = engine._priority_floors({TrafficClass.INTERACTIVE: 2.5}, 2.85)
        # 10 Mbps absolute allowance: on a 3 Mbps link the call is limited only by the budget.
        assert floors[TrafficClass.INTERACTIVE] >= 2.85 * 0.9 * 0.99


class TestHoldTimeOnlyYieldsToTightening:
    def test_changes_inside_the_hold_are_only_ever_tightenings(self) -> None:
        settings = Settings(env="test", autorun_experiment_loop=False, traffic_classifier_path="")
        hold = settings.policy_min_hold_seconds
        for scenario_id in ("bottleneck_drop", "iso_during_call", "three_streams_gaming"):
            state = AppState.build(settings)
            runtime = state.manager.create(
                ExperimentCreateRequest(
                    scenario_id=scenario_id,
                    mode=ExperimentMode.TRADITIONAL_ADAPTIVE,
                    data_mode=DataMode.SIMULATION,
                    seed=1,
                )
            )
            applied: list[tuple[float, float | None]] = []
            runtime.start()
            while runtime.status.value == "RUNNING":
                before = runtime.policy_changes
                runtime.tick()
                if runtime.policy_changes > before:
                    applied.append((runtime.engine.elapsed_seconds, runtime.shaped_total_mbps))
            assert applied, scenario_id
            for (t1, total1), (t2, total2) in zip(applied, applied[1:], strict=False):
                if t2 - t1 < hold - 1e-9:
                    assert total1 is not None and total2 is not None
                    assert total2 < total1, (scenario_id, t1, total1, t2, total2)


class TestEveryChangeIsVerified:
    def test_only_an_urgent_tightening_may_interrupt_a_verification(self) -> None:
        settings = Settings(env="test", autorun_experiment_loop=False, traffic_classifier_path="")
        for scenario_id in ("iso_during_call", "three_streams_gaming", "bottleneck_drop"):
            state = AppState.build(settings)
            runtime = state.manager.create(
                ExperimentCreateRequest(
                    scenario_id=scenario_id,
                    mode=ExperimentMode.TRADITIONAL_ADAPTIVE,
                    data_mode=DataMode.SIMULATION,
                    seed=1,
                )
            )
            runtime.start()
            while runtime.status.value == "RUNNING":
                runtime.tick()
            applied = [e for e in runtime.policy_history if e.enforcement]
            assert applied, scenario_id
            for entry, following in zip(applied, applied[1:], strict=False):
                if entry.verification is None:
                    before = entry.proposal.based_on_capacity_mbps
                    after = following.proposal.based_on_capacity_mbps
                    assert before is not None and after is not None
                    assert after < before, (scenario_id, entry.proposal.policy_id)


class TestUtilisation:
    def test_keeping_the_profile_refreshes_its_rates_to_capacity(self) -> None:
        state = AppState.build(
            Settings(env="test", autorun_experiment_loop=False, traffic_classifier_path="")
        )
        runtime = state.manager.create(
            ExperimentCreateRequest(
                scenario_id="three_streams_gaming",
                mode=ExperimentMode.TRADITIONAL_ADAPTIVE,
                data_mode=DataMode.SIMULATION,
                seed=1,
            )
        )
        runtime.start()
        while runtime.status.value == "RUNNING":
            runtime.tick()
        refreshed = [
            e
            for e in runtime.policy_history
            if "CURRENT_PROFILE_REFRESHED_TO_CAPACITY" in e.proposal.reason_codes
        ]
        assert refreshed
        # A refresh keeps the installed profile rather than proposing KEEP_CURRENT.
        assert all(e.proposal.profile is not PolicyProfile.KEEP_CURRENT for e in refreshed)

    def test_after_a_backoff_the_estimate_stays_below_the_known_limit_for_a_while(self) -> None:
        from app.control.capacity import KNOWN_LIMIT_FRACTION, REPROBE_AFTER_SECONDS

        est = CapacityEstimator(Settings(), Direction.DOWNLOAD)
        for i in range(20):
            _feed(
                est,
                i * 0.2,
                served_mbps=95.0,
                offered_mbps=100.0,
                queue_occupancy_percent=10.0,
                added_delay_ms=20.0,
                shaped_total_mbps=None,
            )
        # Delay appears while busy near our own rate: back off.
        _feed(
            est,
            5.0,
            served_mbps=90.0,
            offered_mbps=90.0,
            queue_occupancy_percent=0.0,
            added_delay_ms=40.0,
            shaped_total_mbps=95.0,
        )
        limit = est._backoff_point_mbps
        assert limit is not None
        t = 6.0
        while t < 5.0 + REPROBE_AFTER_SECONDS - 1:
            _feed(
                est,
                t,
                served_mbps=85.0,
                offered_mbps=85.0,
                queue_occupancy_percent=0.0,
                added_delay_ms=0.5,
                shaped_total_mbps=85.0,
            )
            assert est._estimate_mbps <= limit * KNOWN_LIMIT_FRACTION + 1e-6
            t += 1.0


class TestSoftLimit:
    """Early queueing delay at our own rate marks the link's limit (5 Dec 2026)."""

    def _warm(self, est: CapacityEstimator, rate: float = 110.0) -> None:
        for i in range(20):
            _feed(
                est,
                i * 0.2,
                served_mbps=rate,
                offered_mbps=rate + 5,
                queue_occupancy_percent=10.0,
                added_delay_ms=20.0,
                shaped_total_mbps=None,
            )

    def _busy(self, est: CapacityEstimator, t: float, delay: float, served: float = 93.0):  # type: ignore[no-untyped-def]
        return _feed(
            est,
            t,
            served_mbps=served,
            offered_mbps=served,
            queue_occupancy_percent=0.0,
            added_delay_ms=delay,
            shaped_total_mbps=98.0,
        )

    def test_early_delay_at_our_rate_stops_probing_past_it(self) -> None:
        from app.control.capacity import KNOWN_LIMIT_FRACTION, REPROBE_AFTER_SECONDS

        settings = Settings()
        est = CapacityEstimator(settings, Direction.DOWNLOAD)
        self._warm(est, rate=100.0)
        self._busy(est, 6.0, 7.0)
        self._busy(est, 7.0, 7.5)
        assert est._limit_seen_at is not None
        held = est._estimate_mbps
        assert held is not None
        t = 8.0
        while t < 7.0 + REPROBE_AFTER_SECONDS - 1:
            self._busy(est, t, 0.5)
            # Never probed past just below where the link began to queue...
            limit = 98.0 / settings.capacity_headroom_fraction
            assert est._estimate_mbps <= limit * KNOWN_LIMIT_FRACTION + 1e-6
            t += 1.0
        # ...and never lowered by it either.
        assert est._estimate_mbps >= held - 1e-6

    def test_without_early_delay_the_same_link_is_probed(self) -> None:
        est = CapacityEstimator(Settings(), Direction.DOWNLOAD)
        self._warm(est, rate=100.0)
        held = est._estimate_mbps
        assert held is not None
        for t in range(6, 20):
            self._busy(est, float(t), 0.5)
        assert est._estimate_mbps > held

    def test_a_single_early_tick_is_not_a_limit(self) -> None:
        est = CapacityEstimator(Settings(), Direction.DOWNLOAD)
        self._warm(est)
        self._busy(est, 6.0, 7.0)
        self._busy(est, 7.0, 0.5)
        self._busy(est, 8.0, 7.0)
        assert est._limit_seen_at is None

    def test_early_delay_on_a_lightly_used_direction_is_not_ours(self) -> None:
        est = CapacityEstimator(Settings(), Direction.DOWNLOAD)
        self._warm(est)
        self._busy(est, 6.0, 7.0, served=30.0)
        self._busy(est, 7.0, 7.5, served=30.0)
        assert est._limit_seen_at is None
