"""The multi-event scenario built to collect Model 2 congestion onsets.

The simulator and the laboratory agent each define it. They must describe the
same experiment: same flows, same event times, same link changes.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from app.domain.enums import Direction
from app.simulation.scenarios import get_scenario
from ml.model2.collect import MULTI_EVENT_SCENARIO, SCENARIOS, design
from tests.conftest import build_engine

LAB = Path(__file__).resolve().parents[2] / "lab"


def _timeline(overrides: dict[str, float]) -> list[tuple[float, float, bool, bool]]:
    """(elapsed, download link Mbps, bulk-burst active, bulk-sync active) per tick."""
    engine = build_engine("congestion_events", duration=180.0, overrides=overrides)
    out = []
    while engine.elapsed_seconds < 179.0:
        engine.step()
        out.append(
            (
                engine.elapsed_seconds,
                engine.links[Direction.DOWNLOAD].link_mbps,
                engine.flows["bulk-burst"].active,
                engine.flows["bulk-sync"].active,
            )
        )
    return out


def _at(timeline, seconds: float):  # type: ignore[no-untyped-def]
    return min(timeline, key=lambda row: abs(row[0] - seconds))


class TestSimulatedSchedule:
    def test_four_events_happen_in_order(self) -> None:
        timeline = _timeline({"bottleneck_download_mbps": 50.0})
        assert _at(timeline, 10)[1:] == (50.0, False, False)
        assert _at(timeline, 30)[1:] == (50.0, True, False)  # first bulk transfer
        assert _at(timeline, 55)[1:] == (50.0, False, False)  # it has stopped
        assert _at(timeline, 80)[1:] == (50.0, False, True)  # second bulk transfer
        assert _at(timeline, 100)[1] == pytest.approx(10.0)  # a fifth
        assert _at(timeline, 130)[1] == pytest.approx(50.0)  # restored
        assert _at(timeline, 160)[1] == pytest.approx(25.0)  # half

    def test_the_shift_moves_every_event_together(self) -> None:
        timeline = _timeline({"bottleneck_download_mbps": 50.0, "event_shift_seconds": 10.0})
        assert _at(timeline, 25)[2] is False  # first transfer now starts at 30 s
        assert _at(timeline, 35)[2] is True
        assert _at(timeline, 52)[2] is True  # and stops at 55 s
        assert _at(timeline, 58)[2] is False
        assert _at(timeline, 70)[3] is False  # second starts at 75 s
        assert _at(timeline, 80)[3] is True
        assert _at(timeline, 100)[1] == pytest.approx(50.0)  # drop now at 105 s
        assert _at(timeline, 110)[1] == pytest.approx(10.0)
        assert _at(timeline, 160)[1] == pytest.approx(25.0)

    def test_the_shift_is_bounded(self) -> None:
        bound = {p.name: p for p in get_scenario("congestion_events").parameters}
        shift = bound["event_shift_seconds"]
        assert (shift.minimum, shift.maximum, shift.default) == (0.0, 15.0, 0.0)

    def test_other_scenarios_ignore_the_shift(self) -> None:
        """The parameter is undeclared elsewhere, so it is dropped before the engine."""
        engine = build_engine("bottleneck_drop", overrides={"event_shift_seconds": 10.0})
        assert "event_shift_seconds" not in engine.parameters


class TestSameExperimentInTheLaboratory:
    @pytest.fixture(scope="class")
    def lab_scenario(self):  # type: ignore[no-untyped-def]
        sys.path.insert(0, str(LAB))
        try:
            from agent.scenarios import get_scenario as get_lab_scenario
        finally:
            sys.path.remove(str(LAB))
        return get_lab_scenario("congestion_events")

    def test_flows_and_their_times_match(self, lab_scenario) -> None:  # type: ignore[no-untyped-def]
        sim = get_scenario("congestion_events")
        sim_flows = {
            f.flow_id: (f.start_seconds, f.stop_seconds, f.true_class.value)
            for f in sim.flows
        }
        lab_flows = {
            f.name: (f.start_seconds, f.stop_seconds, f.traffic_class)
            for f in lab_scenario.flows
        }
        assert sim_flows == lab_flows

    def test_link_changes_match(self, lab_scenario) -> None:  # type: ignore[no-untyped-def]
        sim = get_scenario("congestion_events")
        assert [(s.at_seconds, s.download_fraction) for s in sim.impairments] == [
            (s.at_seconds, s.download_fraction) for s in lab_scenario.impairments
        ]

    def test_parameters_and_duration_match(self, lab_scenario) -> None:  # type: ignore[no-untyped-def]
        sim = get_scenario("congestion_events")
        # Defaults must agree. Of the bounds, only the shift is this scenario's
        # own; the shared bounds differ slightly between the two registries.
        assert {p.name: p.default for p in sim.parameters} == {
            p.name: p.default for p in lab_scenario.parameters
        }
        sim_shift = next(p for p in sim.parameters if p.name == "event_shift_seconds")
        lab_shift = next(p for p in lab_scenario.parameters if p.name == "event_shift_seconds")
        assert (sim_shift.minimum, sim_shift.maximum) == (lab_shift.minimum, lab_shift.maximum)
        assert sim.default_duration_seconds == lab_scenario.duration_seconds


class TestCollectionDesign:
    def test_the_default_design_is_the_pilots(self) -> None:
        assert all(design(seed)["scenario_id"] in SCENARIOS for seed in range(200))

    def test_multi_event_runs_are_longer_and_shifted(self) -> None:
        plans = [design(seed, (MULTI_EVENT_SCENARIO,)) for seed in range(60)]
        assert {p["scenario_id"] for p in plans} == {MULTI_EVENT_SCENARIO}
        assert {p["parameters"]["duration_seconds"] for p in plans} == {180.0}
        # A 10 Mbps link is congested from the start, merging every event into one.
        assert {p["parameters"]["bottleneck_download_mbps"] for p in plans} == {20.0, 50.0, 100.0}
        shifts = {p["parameters"]["event_shift_seconds"] for p in plans}
        assert shifts <= {float(s) for s in range(16)}
        assert len(shifts) > 5
