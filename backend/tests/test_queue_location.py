"""Where the queue forms: the gateway or the provider's buffer.

A gateway shaper only controls delay when the gateway is the narrowest point on
the path, that is when its shaped total is below the link (bottleneck) rate.
Shaped at or above the link rate, the backlog builds in the provider's
drop-tail buffer exactly as with no shaping, and the gateway's Controlled Delay
queue stays empty. These tests pin that physics, in both directions, and check
the simulator against measurements taken on the real Linux laboratory.
"""

from __future__ import annotations

import statistics
from datetime import UTC, datetime

import pytest

from app.config import Settings
from app.control.enforcement import (
    UPLOAD_UNSHAPED_TOTAL_MBPS,
    SimulatedEnforcer,
    shaped_totals_mbps,
)
from app.domain.enums import DataMode, Direction, PolicyProfile, Protocol, TrafficClass
from app.domain.experiment import FlowSpec, ScenarioDefinition
from app.domain.policy import ClassAllocation, PolicyProposal
from app.simulation.engine import CODEL_TARGET_MS, SimulationEngine, TickResult
from tests.conftest import build_engine

TICK_SECONDS = 0.2
PACKET_BITS = 1400 * 8.0


def _greedy_scenario(direction: Direction, queue_limit_packets: int = 900) -> ScenarioDefinition:
    """The laboratory set-up: 100 Mbps down, 20 Mbps up, 18 ms base RTT, one greedy TCP flow."""
    return ScenarioDefinition(
        scenario_id="lab_single_greedy",
        name="Single greedy transfer",
        summary="One greedy TCP transfer on the laboratory bottleneck.",
        default_duration_seconds=120.0,
        default_download_mbps=100.0,
        default_upload_mbps=20.0,
        default_base_rtt_ms=18.0,
        queue_limit_packets=queue_limit_packets,
        flows=[
            FlowSpec(
                flow_id="greedy",
                device_id="desktop",
                direction=direction,
                protocol=Protocol.TCP,
                true_class=TrafficClass.BULK,
                demand_model="GREEDY",
                start_seconds=10.0,
                nominal_demand_mbps=400.0,
                mean_packet_bytes=1460.0,
                packet_bytes_jitter=0.0,
            )
        ],
        parameters=[],
    )


def _engine(scenario: ScenarioDefinition, seed: int = 3) -> SimulationEngine:
    return SimulationEngine(
        scenario=scenario,
        parameters={},
        seed=seed,
        tick_seconds=TICK_SECONDS,
        duration_seconds=scenario.default_duration_seconds,
    )


def _run(engine: SimulationEngine, seconds: float) -> list[TickResult]:
    return [engine.step() for _ in range(int(round(seconds / engine.dt)))]


def _shape_bulk(engine: SimulationEngine, direction: Direction, total_mbps: float | None) -> None:
    """Shape one direction with a single bulk class, as the laboratory test did."""
    engine.set_flow_marks({"greedy": TrafficClass.BULK})
    classes = {TrafficClass.BULK: (total_mbps or 0.0, 1.0)}
    if direction is Direction.DOWNLOAD:
        engine.set_shaping(classes, None, download_total_mbps=total_mbps)
    else:
        engine.set_shaping(None, classes, upload_total_mbps=total_mbps)


def _idle_and_loaded(
    direction: Direction,
    total_mbps: float | None,
    queue_limit_packets: int = 900,
    seed: int = 3,
) -> tuple[list[TickResult], list[TickResult]]:
    """Idle ticks before the transfer, and settled ticks with it running."""
    engine = _engine(_greedy_scenario(direction, queue_limit_packets), seed=seed)
    idle = _run(engine, 9.0)
    if total_mbps is not None:
        _shape_bulk(engine, direction, total_mbps)
    loaded = _run(engine, 60.0)[-200:]  # the last 40 s, well past start-up
    return idle, loaded


def _median_rtt(ticks: list[TickResult]) -> float:
    return statistics.median(t.rtt_ms for t in ticks)


class TestShapedBelowLink:
    @pytest.mark.parametrize(
        ("direction", "total_mbps"), [(Direction.DOWNLOAD, 95.0), (Direction.UPLOAD, 19.0)]
    )
    def test_probe_delay_stays_near_idle(self, direction: Direction, total_mbps: float) -> None:
        idle, loaded = _idle_and_loaded(direction, total_mbps)
        assert _median_rtt(loaded) - _median_rtt(idle) < 1.0
        assert max(t.rtt_ms for t in loaded) - _median_rtt(idle) < 2.0
        assert max(t.packet_loss_percent for t in loaded) == 0.0

    @pytest.mark.parametrize(
        ("direction", "total_mbps"), [(Direction.DOWNLOAD, 95.0), (Direction.UPLOAD, 19.0)]
    )
    def test_queue_moves_to_the_gateway_rather_than_vanishing(
        self, direction: Direction, total_mbps: float
    ) -> None:
        _, loaded = _idle_and_loaded(direction, total_mbps)
        samples = [t.directions[direction] for t in loaded]
        # The provider buffer never holds anything: the gateway never forwards
        # faster than the link drains.
        assert max(s.bottleneck_backlog_bits for s in samples) == pytest.approx(0.0, abs=1.0)
        assert all(s.served_bps <= s.link_bps + 1.0 for s in samples)
        # The backlog is at the gateway instead, held near the target.
        assert max(s.gateway_backlog_bits for s in samples) > 0.0
        assert max(s.gateway_standing_delay_ms for s in samples) <= CODEL_TARGET_MS + 1e-6
        assert sum(s.aqm_marked_bits for s in samples) > 0.0

    def test_the_greedy_flow_itself_waits_at_most_the_target(self) -> None:
        idle, loaded = _idle_and_loaded(Direction.DOWNLOAD, 95.0)
        greedy_rtts = [f.flow_rtt_ms for t in loaded for f in t.flows if f.flow_id == "greedy"]
        assert max(greedy_rtts) - _median_rtt(idle) <= CODEL_TARGET_MS + 1.0


class TestShapedAtOrAboveLink:
    @pytest.mark.parametrize(
        ("direction", "total_mbps", "min_added_ms"),
        [
            # 900 packets of 1400 bytes is about 100 ms at 100 Mbps and 500 ms at 20 Mbps.
            (Direction.DOWNLOAD, 105.0, 40.0),
            (Direction.DOWNLOAD, 200.0, 40.0),
            (Direction.UPLOAD, 21.0, 300.0),
            (Direction.UPLOAD, 40.0, 300.0),
        ],
    )
    def test_bufferbloat_persists_in_the_provider_buffer(
        self, direction: Direction, total_mbps: float, min_added_ms: float
    ) -> None:
        idle, loaded = _idle_and_loaded(direction, total_mbps)
        _, unshaped = _idle_and_loaded(direction, None)
        added = _median_rtt(loaded) - _median_rtt(idle)
        assert added > min_added_ms
        # Close to the unshaped result: the shaper is not the bottleneck.
        assert added > 0.6 * (_median_rtt(unshaped) - _median_rtt(idle))
        samples = [t.directions[direction] for t in loaded]
        assert statistics.median(s.bottleneck_backlog_bits for s in samples) > 100 * PACKET_BITS
        # The gateway queue stays empty for the greedy flow.
        assert max(s.gateway_backlog_bits for s in samples) < PACKET_BITS

    def test_class_ceiling_below_link_still_protects_when_total_is_above(self) -> None:
        """Class ceilings limit what each flow is offered, whatever the total."""
        engine = _engine(_greedy_scenario(Direction.DOWNLOAD))
        idle = _run(engine, 9.0)
        engine.set_flow_marks({"greedy": TrafficClass.BULK})
        engine.set_shaping({TrafficClass.BULK: (30.0, 1.0)}, None, download_total_mbps=200.0)
        loaded = _run(engine, 40.0)[-100:]
        samples = [t.directions[Direction.DOWNLOAD] for t in loaded]
        assert max(s.served_bps for s in samples) <= 30e6 + 1.0
        assert max(s.bottleneck_backlog_bits for s in samples) == pytest.approx(0.0, abs=1.0)
        assert _median_rtt(loaded) - _median_rtt(idle) < 1.0

    def test_bottleneck_drop_under_a_stale_shaped_total_is_bufferbloat(self) -> None:
        """The case that exposed the bug: the link falls to 20 Mbps, the shaper stays at 95."""
        engine = build_engine(scenario_id="bottleneck_drop", duration=120.0)
        engine.set_flow_marks(
            {flow_id: runtime.spec.true_class for flow_id, runtime in engine.flows.items()}
        )
        shaping = {
            TrafficClass.INTERACTIVE: (4.0, 3.2),
            TrafficClass.STREAMING_LIKE: (25.0, 10.0),
            TrafficClass.BULK: (66.0, 2.0),
        }
        engine.set_shaping(shaping, shaping, download_total_mbps=95.0, upload_total_mbps=19.0)
        before = _run(engine, 44.0)[-50:]
        after = _run(engine, 30.0)[-50:]

        def call_added(ticks: list[TickResult]) -> float:
            return statistics.median(
                f.flow_rtt_ms - engine.base_rtt_ms
                for t in ticks
                for f in t.flows
                if f.flow_id == "call-down"
            )

        assert call_added(before) < 2.0
        assert call_added(after) > 100.0
        assert all(t.directions[Direction.DOWNLOAD].gateway_backlog_bits < 1e6 for t in after)

    def test_lowering_the_total_below_the_new_link_recovers(self) -> None:
        engine = build_engine(scenario_id="bottleneck_drop", duration=120.0)
        engine.set_flow_marks(
            {flow_id: runtime.spec.true_class for flow_id, runtime in engine.flows.items()}
        )
        shaping = {TrafficClass.INTERACTIVE: (4.0, 3.2), TrafficClass.BULK: (66.0, 2.0)}
        engine.set_shaping(shaping, shaping, download_total_mbps=95.0, upload_total_mbps=19.0)
        _run(engine, 60.0)
        engine.set_shaping(
            {
                TrafficClass.INTERACTIVE: (4.0, 3.2),
                TrafficClass.STREAMING_LIKE: (6.0, 3.0),
                TrafficClass.BULK: (8.0, 1.0),
            },
            shaping,
            download_total_mbps=18.0,
            upload_total_mbps=19.0,
        )
        settled = _run(engine, 20.0)[-25:]
        assert max(t.directions[Direction.DOWNLOAD].bottleneck_backlog_bits for t in settled) < 1.0
        assert (
            max(
                f.flow_rtt_ms - engine.base_rtt_ms
                for t in settled
                for f in t.flows
                if f.flow_id == "call-down"
            )
            < 3.0
        )


class TestShapedTotal:
    def test_defaults_to_the_sum_of_class_ceilings(self) -> None:
        engine = build_engine()
        engine.set_shaping(
            {TrafficClass.BULK: (40.0, 1.0), TrafficClass.INTERACTIVE: (5.0, 2.0)}, None
        )
        assert engine.shaped_total_mbps(Direction.DOWNLOAD) == pytest.approx(45.0)
        assert engine.shaped_total_mbps(Direction.UPLOAD) is None

    def test_an_explicit_total_wins(self) -> None:
        engine = build_engine()
        shaping = {TrafficClass.BULK: (95.0, 1.0), TrafficClass.INTERACTIVE: (95.0, 0.0)}
        engine.set_shaping(shaping, shaping, download_total_mbps=95.0, upload_total_mbps=19.0)
        assert engine.shaped_total_mbps(Direction.DOWNLOAD) == pytest.approx(95.0)
        assert engine.shaped_total_mbps(Direction.UPLOAD) == pytest.approx(19.0)
        result = engine.step()
        assert result.directions[Direction.DOWNLOAD].shaped_total_bps == pytest.approx(95e6)

    def test_removing_shaping_discards_the_gateway_queue(self) -> None:
        engine = _engine(_greedy_scenario(Direction.DOWNLOAD))
        _run(engine, 9.0)
        _shape_bulk(engine, Direction.DOWNLOAD, 95.0)
        ticks = _run(engine, 20.0)
        assert any(t.directions[Direction.DOWNLOAD].gateway_backlog_bits > 0 for t in ticks)
        engine.set_shaping(None, None)
        assert engine.links[Direction.DOWNLOAD].gateway_backlog_bits == {}
        assert engine.shaped_total_mbps(Direction.DOWNLOAD) is None
        assert engine.step().directions[Direction.DOWNLOAD].shaped_total_bps is None

    def test_shaped_runs_with_explicit_totals_are_deterministic(self) -> None:
        def series() -> list[tuple[float, float]]:
            engine = build_engine(scenario_id="bottleneck_drop", seed=5, duration=80.0)
            shaping = {TrafficClass.BULK: (60.0, 2.0), TrafficClass.INTERACTIVE: (4.0, 3.0)}
            engine.set_shaping(shaping, shaping, download_total_mbps=95.0, upload_total_mbps=19.0)
            return [
                (r.rtt_ms, r.directions[Direction.DOWNLOAD].gateway_backlog_bits)
                for r in _run(engine, 70.0)
            ]

        assert series() == series()

    def test_simulated_enforcer_uses_the_same_totals_as_the_lab_enforcer(
        self, settings: Settings
    ) -> None:
        engine = build_engine()
        proposal = PolicyProposal(
            policy_id="policy-test",
            experiment_id="exp-test",
            profile=PolicyProfile.CONSERVATIVE_SAFE,
            created_at=datetime.now(UTC),
            data_mode=DataMode.SIMULATION,
            explanation="test",
            class_allocations=[
                ClassAllocation(
                    traffic_class=TrafficClass.BULK, ceiling_mbps=90.0, guaranteed_floor_mbps=2.0
                ),
                ClassAllocation(
                    traffic_class=TrafficClass.INTERACTIVE,
                    ceiling_mbps=90.0,
                    guaranteed_floor_mbps=0.0,
                ),
            ],
            upload_class_allocations=[
                ClassAllocation(
                    traffic_class=TrafficClass.BULK, ceiling_mbps=12.0, guaranteed_floor_mbps=1.0
                ),
                ClassAllocation(
                    traffic_class=TrafficClass.INTERACTIVE,
                    ceiling_mbps=6.0,
                    guaranteed_floor_mbps=0.0,
                ),
            ],
            based_on_capacity_mbps=90.0,
        )
        # Upload is deliberately not shaped below the link (see
        # UPLOAD_UNSHAPED_TOTAL_MBPS); download uses the capacity estimate.
        assert shaped_totals_mbps(proposal) == (90.0, UPLOAD_UNSHAPED_TOTAL_MBPS)
        enforcer = SimulatedEnforcer(settings, engine)
        snapshot = enforcer.snapshot()
        enforcer.apply_policy(proposal)
        assert engine.shaped_total_mbps(Direction.DOWNLOAD) == pytest.approx(90.0)
        assert engine.shaped_total_mbps(Direction.UPLOAD) == pytest.approx(
            UPLOAD_UNSHAPED_TOTAL_MBPS
        )
        enforcer.restore_snapshot(snapshot)
        assert engine.shaped_total_mbps(Direction.DOWNLOAD) is None


class TestRealLabCalibration:
    """Simulator against the real Linux laboratory.

    Ground truth (real ``tc``; ``netem`` bottleneck 100 Mbps down and 20 Mbps
    up, 18 ms base round-trip time, ``netem`` limit 900 packets; one greedy TCP
    download; ``ping`` and kernel queue counters):

    * idle round-trip time 18.4 ms;
    * no shaping: 295 to 345 ms (280 to 325 ms added), about 300 packets in the
      bottleneck queue, 0 % loss;
    * gateway shaped below the bottleneck with Hierarchical Token Bucket and
      Fair Queuing Controlled Delay: 18.5 ms (about 0.1 ms added), about 8 to 10
      packets queued, now at the gateway.

    The laboratory's bottleneck queue held about 300 *kernel* packets for about
    300 ms at 100 Mbps, which is roughly 3.75 MB, so each queued entry was a
    segmentation-offload aggregate of about 12 KB rather than one 1400-byte
    packet. The simulator counts 1400-byte packets, so the unshaped check uses
    a buffer whose *byte* depth matches the laboratory's observed upper delay
    (325 ms). That level is therefore set from the measurement, not predicted;
    what is tested is that a greedy flow keeps a drop-tail buffer near full
    rather than collapsing it, and that shaping below the link removes it.
    """

    LAB_IDLE_RTT_MS = 18.4
    LAB_UNSHAPED_ADDED_MS = (280.0, 325.0)
    LAB_SHAPED_ADDED_MS = 0.1
    LAB_SHAPED_QUEUE_PACKETS = (8, 10)
    # 325 ms of 100 Mbps in 1400-byte packets.
    LAB_EQUIVALENT_BUFFER_PACKETS = round(0.325 * 100e6 / PACKET_BITS)

    def test_idle_rtt_matches(self) -> None:
        idle, _ = _idle_and_loaded(Direction.DOWNLOAD, None)
        assert _median_rtt(idle) == pytest.approx(self.LAB_IDLE_RTT_MS, abs=1.0)

    @pytest.mark.parametrize("seed", [1, 2, 3])
    def test_unshaped_greedy_download_is_bufferbloat(self, seed: int) -> None:
        idle, loaded = _idle_and_loaded(
            Direction.DOWNLOAD, None, self.LAB_EQUIVALENT_BUFFER_PACKETS, seed=seed
        )
        added = sorted(t.rtt_ms - _median_rtt(idle) for t in loaded)
        median_added = statistics.median(added)
        low, high = self.LAB_UNSHAPED_ADDED_MS
        assert low - 40.0 <= median_added <= high + 15.0
        # The sawtooth must not drain the buffer: the 10th percentile stays high.
        assert added[len(added) // 10] > 0.6 * low
        # The laboratory saw no loss; the simulator's flow has no receive-window
        # limit, so it overflows the buffer now and then. Keep that small.
        assert statistics.mean(t.packet_loss_percent for t in loaded) < 3.0

    @pytest.mark.parametrize("seed", [1, 2, 3])
    def test_shaped_below_bottleneck_matches(self, seed: int) -> None:
        idle, loaded = _idle_and_loaded(
            Direction.DOWNLOAD, 95.0, self.LAB_EQUIVALENT_BUFFER_PACKETS, seed=seed
        )
        added = _median_rtt(loaded) - _median_rtt(idle)
        assert added == pytest.approx(self.LAB_SHAPED_ADDED_MS, abs=0.5)
        gateway_packets = statistics.mean(
            t.directions[Direction.DOWNLOAD].gateway_backlog_bits / PACKET_BITS for t in loaded
        )
        low, high = self.LAB_SHAPED_QUEUE_PACKETS
        assert low / 4 <= gateway_packets <= high * 3
        assert max(
            t.directions[Direction.DOWNLOAD].bottleneck_backlog_bits for t in loaded
        ) == pytest.approx(0.0, abs=1.0)

    def test_shaping_cuts_added_delay_by_two_orders_of_magnitude(self) -> None:
        idle, unshaped = _idle_and_loaded(
            Direction.DOWNLOAD, None, self.LAB_EQUIVALENT_BUFFER_PACKETS
        )
        _, shaped = _idle_and_loaded(Direction.DOWNLOAD, 95.0, self.LAB_EQUIVALENT_BUFFER_PACKETS)
        baseline = _median_rtt(idle)
        unshaped_added = _median_rtt(unshaped) - baseline
        shaped_added = max(0.05, _median_rtt(shaped) - baseline)
        assert unshaped_added / shaped_added > 100.0
