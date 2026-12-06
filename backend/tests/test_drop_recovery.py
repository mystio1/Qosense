"""Faster recovery after a speed drop: the link-collapse rule and verification.

See ``app/control/capacity.py`` (link collapse) and
``app/control/verification.py`` (reference at the moment of change).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.config import Settings
from app.control.capacity import CapacityEstimator
from app.control.verification import MeasurementWindow, Verifier
from app.domain.enums import DataMode, Direction, TrafficClass, VerificationOutcome
from app.domain.metrics import CapacityEstimate

T0 = datetime(2026, 12, 4, tzinfo=UTC)
COLLAPSED = "LINK_SLOWER_THAN_ESTIMATE_RESET_TO_DELIVERED_RATE"
RESTORED = "COLLAPSE_NOT_CONFIRMED_BY_FALLING_DELAY_RESTORED"


class Feed:
    def __init__(self, settings: Settings) -> None:
        self.estimator = CapacityEstimator(settings, Direction.DOWNLOAD)
        self.t = 0
        self.headroom = settings.capacity_headroom_fraction

    def tick(self, served: float, delay: float) -> CapacityEstimate:
        result = self.estimator.observe(
            served_mbps=served, offered_mbps=served * 1.02, queue_occupancy_percent=0.0,
            added_delay_ms=delay, elapsed_seconds=float(self.t),
            now=T0 + timedelta(seconds=self.t),
        )
        self.t += 1
        return result


def _calm_link(feed: Feed, *, last_delay: float) -> float:
    """A 90 Mbps link learned from saturated samples, then a few quiet seconds."""
    for _ in range(6):
        feed.tick(90.0, 12.0)
    for _ in range(4):
        estimate = feed.tick(85.0, last_delay)
    assert estimate.usable_capacity_mbps is not None
    return estimate.usable_capacity_mbps


class TestLinkCollapse:
    def test_a_sudden_drop_moves_the_estimate_to_the_delivered_rate(
        self, settings: Settings
    ) -> None:
        feed = Feed(settings)
        _calm_link(feed, last_delay=1.0)
        feed.tick(45.0, 40.0)
        estimate = feed.tick(45.0, 60.0)
        assert estimate.reason == COLLAPSED
        assert estimate.usable_capacity_mbps == pytest.approx(45.0 * feed.headroom)

    def test_one_sample_does_not_collapse_the_estimate(self, settings: Settings) -> None:
        # Even a deep fall with high delay waits for a second, steady sample.
        feed = Feed(settings)
        before = _calm_link(feed, last_delay=1.0)
        estimate = feed.tick(20.0, 40.0)
        assert estimate.reason != COLLAPSED
        assert estimate.usable_capacity_mbps is not None
        assert estimate.usable_capacity_mbps > before * 0.5
        assert feed.tick(20.0, 40.0).reason == COLLAPSED

    def test_no_collapse_when_delay_has_been_high_for_a_long_time(
        self, settings: Settings
    ) -> None:
        # Delay that has been high for seconds has another cause; a drop is sudden.
        feed = Feed(settings)
        _calm_link(feed, last_delay=1.0)
        for _ in range(6):  # the last low-delay tick is now more than 4 s ago
            feed.tick(85.0, 40.0)
        feed.tick(20.0, 40.0)
        estimate = feed.tick(20.0, 40.0)
        assert estimate.reason != COLLAPSED
        assert estimate.usable_capacity_mbps is not None
        assert estimate.usable_capacity_mbps > 40.0

    def test_a_collapse_is_undone_if_delay_does_not_fall(self, settings: Settings) -> None:
        feed = Feed(settings)
        before = _calm_link(feed, last_delay=1.0)
        feed.tick(45.0, 40.0)
        assert feed.tick(45.0, 40.0).reason == COLLAPSED
        reasons = [feed.tick(45.0, 40.0) for _ in range(11)]
        restored = [e for e in reasons if e.reason == RESTORED]
        assert len(restored) == 1
        assert restored[0].usable_capacity_mbps == pytest.approx(before)

    def test_a_collapse_is_kept_once_delay_falls(self, settings: Settings) -> None:
        feed = Feed(settings)
        _calm_link(feed, last_delay=1.0)
        feed.tick(20.0, 40.0)
        feed.tick(20.0, 60.0)
        feed.tick(20.0, 20.0)  # below half the peak: the link did shrink
        estimates = [feed.tick(19.0, 2.0) for _ in range(15)]
        assert all(e.reason != RESTORED for e in estimates)
        assert estimates[-1].usable_capacity_mbps is not None
        assert estimates[-1].usable_capacity_mbps < 25.0

    def test_no_second_collapse_while_the_first_is_unconfirmed(
        self, settings: Settings
    ) -> None:
        feed = Feed(settings)
        _calm_link(feed, last_delay=1.0)
        feed.tick(45.0, 40.0)
        assert feed.tick(45.0, 40.0).reason == COLLAPSED
        later = [feed.tick(15.0, 40.0), feed.tick(10.0, 40.0)]
        assert all(e.reason != COLLAPSED for e in later)


def _window(delays: list[float], bulk: list[float], loss: list[float] | None = None
            ) -> MeasurementWindow:
    window = MeasurementWindow()
    for i, delay in enumerate(delays):
        window.add(
            added_delay_ms=delay, jitter_ms=1.0,
            packet_loss_percent=(loss or [0.0] * len(delays))[i],
            queue_occupancy_percent=0.0,
            class_goodput_mbps={TrafficClass.BULK: bulk[i]},
        )
    return window


class TestVerificationAtTheMomentOfChange:
    def test_a_response_to_a_drop_is_not_judged_against_the_calm_before_it(
        self, settings: Settings
    ) -> None:
        # Fifteen calm seconds, then the link drops and delay, loss and bulk
        # move before the policy is applied. The policy brings delay down.
        before = _window(
            [0.5] * 15 + [500.0] * 5, [60.0] * 15 + [5.0] * 5, [0.0] * 15 + [30.0] * 5
        )
        after = _window([400.0] * 20, [4.5] * 20, [2.0] * 20)
        result = Verifier(settings).verify("p", before, after, DataMode.SIMULATION, T0)
        assert result.outcome is VerificationOutcome.ACCEPTABLE
        assert all(c.passed for c in result.criteria)
        assert "reference" in next(
            c.detail for c in result.criteria if c.name == "interactive_delay_not_worse"
        )

    def test_a_policy_that_makes_steady_delay_worse_still_fails(
        self, settings: Settings
    ) -> None:
        before = _window([5.0] * 20, [40.0] * 20)
        after = _window([80.0] * 20, [40.0] * 20)
        result = Verifier(settings).verify("p", before, after, DataMode.SIMULATION, T0)
        assert result.outcome is VerificationOutcome.DEGRADED

    def test_delay_worse_than_at_the_moment_of_change_still_fails(
        self, settings: Settings
    ) -> None:
        before = _window([0.5] * 15 + [100.0] * 5, [40.0] * 20)
        after = _window([300.0] * 20, [40.0] * 20)
        result = Verifier(settings).verify("p", before, after, DataMode.SIMULATION, T0)
        assert result.outcome is VerificationOutcome.DEGRADED
