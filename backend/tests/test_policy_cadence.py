"""The controller evaluates its policy every second, whatever the tick length."""

from __future__ import annotations

import pytest

from app.runtime.experiment import POLICY_EVALUATION_INTERVAL_SECONDS, policy_evaluation_due


def _evaluated(ticks: list[float], tick_seconds: float) -> list[float]:
    last = -POLICY_EVALUATION_INTERVAL_SECONDS
    done = []
    for t in ticks:
        if policy_evaluation_due(t, last, tick_seconds):
            last = t
            done.append(t)
    return done


def test_the_simulator_still_evaluates_every_fifth_tick() -> None:
    ticks = [round(0.2 * i, 6) for i in range(26)]
    assert _evaluated(ticks, 0.2) == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]


def test_laboratory_ticks_slightly_under_one_second_are_each_evaluated() -> None:
    # The agent's clock: ticks about 0.98 s apart. Before the tolerance,
    # every other one was skipped and decisions came every 1.96 s.
    ticks = [round(0.15 + 0.98 * i, 3) for i in range(10)]
    assert _evaluated(ticks, 1.0) == ticks


def test_a_short_irregular_laboratory_tick_waits_for_the_next() -> None:
    assert _evaluated([41.5, 41.9, 42.9], 1.0) == [41.5, 42.9]


@pytest.mark.parametrize(
    ("gap", "tick", "due"),
    [(0.49, 1.0, False), (0.5, 1.0, True), (0.98, 1.0, True), (0.8, 0.2, False), (0.9, 0.2, True)],
)
def test_the_tolerance_is_half_a_tick(gap: float, tick: float, due: bool) -> None:
    assert policy_evaluation_due(10.0 + gap, 10.0, tick) is due
