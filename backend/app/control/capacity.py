"""M3A - deterministic usable-capacity estimator.

This is not a machine-learning model. It estimates how much of the path is
actually usable from two kinds of observed evidence:

1. **Delivery-rate samples.** A sample only counts as evidence of capacity when
   the link was *saturated* while it was taken, that is, offered load met or
   exceeded what was served and a queue was present. A rate measured on an idle
   link says nothing about the ceiling.
2. **Delay trend.** Round-trip time rising above the idle baseline while the
   delivered rate stops rising is the signal that the path is at its limit.

Valid samples are smoothed with an exponentially weighted moving average::

    estimate <- estimate + alpha * (sample - estimate)

``alpha`` comes from configuration (``capacity_ewma_alpha``, default 0.25) so
its sensitivity can be tested. A larger alpha tracks a bottleneck change faster
and is noisier; a smaller alpha is steadier and slower.

The estimator never reads the configured laboratory bottleneck. It only ever
sees delivered rates and delays, exactly as it would against a real link. That
restriction is what makes the bottleneck-drop scenario a real test of it.
"""

from __future__ import annotations

from collections import deque
from datetime import UTC, datetime

from app.config import Settings
from app.domain.enums import DataQuality, Direction
from app.domain.metrics import CapacityEstimate

# A delivery-rate sample is only treated as capacity evidence when the queue is
# at least this deep, which means the link had more offered load than it could
# serve.
SATURATION_QUEUE_OCCUPANCY_PERCENT = 2.0
# A sample taken while our own shaper was the binding constraint says nothing
# about the link. Treating it as evidence creates a ratchet: shape below the
# link, measure the shaped rate, lower the estimate, shape lower again. The
# estimator therefore discards any sample where delivery reached this fraction
# of the rate we ourselves imposed.
SHAPING_LIMITED_FRACTION = 0.92
# Delivered throughput is a hard lower bound on capacity: the link provably
# carried it. The estimate is never allowed below the best rate actually
# delivered within this trailing window.
# Shortened from 20 s: the floor guards against our own shaping pulling the
# estimate down, but upward probing now does that job too, and a 20 s floor
# held a stale pre-drop estimate for 20 s after a real drop.
DELIVERED_FLOOR_WINDOW_SECONDS = 6.0
# Or when the delay has risen by at least this much above the idle baseline.
# Raised from 4 ms: in the laboratory, a few milliseconds of probe jitter is
# normal, and with only delivered rates visible a 4 ms blip while TCP briefly
# sent below our ceiling was taken as the link saturating at that lower rate,
# drifting a 100 Mbps estimate down to 71 Mbps. 10 ms separates real queueing
# from jitter; upward probing finds the rate when there is no queue at all.
SATURATION_ADDED_DELAY_MS = 10.0
# How much the estimate may move in one update, as a fraction of the current
# estimate. This bounds the response to a single odd sample.
MAX_STEP_FRACTION = 0.5
# Closed-loop backoff. Shaping only controls delay when the gateway is slower
# than the link. If delay stays above target while this direction is busy close
# to the rate we ourselves impose, the link is evidently slower than we are
# shaping, whatever the delivered-rate samples say. In the laboratory, counter
# noise let the delivered-rate floor sit about 5% high, which cancelled the
# headroom and left a 20 Mbps link shaped at 20.0 Mbps with 200 ms of delay.
# "Busy close to our own rate" is what attributes the delay to this direction:
# a direction carrying a small fraction of its shaped rate never backs off.
BACKOFF_DELAY_MS = 15.0
BACKOFF_BUSY_FRACTION = 0.8
BACKOFF_FACTOR = 0.9
BACKOFF_INTERVAL_SECONDS = 2.0
# Probing upward. Once we shape below the link we can never observe more than
# we allow, so an estimate that started low would stay low for ever: in the
# laboratory a 100 Mbps link was held at 18.9 Mbps after a first sample was
# taken while demand happened to be about 20 Mbps. When our own shaper is the
# limit and the link shows no queueing delay, the link can probably carry more,
# so the estimate rises a little. If that overshoots, delay appears and the
# backoff above takes it back down: one closed loop, driven by measured delay.
PROBE_DELAY_MS = 5.0
PROBE_FACTOR = 1.10
# Near the rate at which delay last appeared, probe gently. Probing at 10% a
# second right up to and past that point made the laboratory's 45 Mbps link
# saw-tooth between 38 and 54 Mbps with 20 to 70 ms of delay on every cycle.
# The remembered point is where the link has already shown it saturates.
PROBE_FACTOR_NEAR_LIMIT = 1.02
NEAR_LIMIT_FRACTION = 0.92
PROBE_INTERVAL_SECONDS = 1.0
# Probing pauses once the estimate is this far ahead of the rate actually
# applied. A resize lands only when it is material and after the hold time, so
# gentle 2% probes near the limit never landed on their own; they compounded
# from 95 to 120 Mbps, and when a resize finally landed the shaper jumped past
# the link. Pausing never lowers the estimate, so it cannot ratchet it down.
MAX_PROBE_LEAD_FRACTION = 0.15
# After a backoff, the estimate may approach the rate at which delay appeared
# but not pass it until this long has gone by without another backoff, like
# TCP's slow-start threshold. Without it, refreshing the shaper to the estimate
# ran into the link again and again: simulated delay p95 rose from 0.1 to
# 32 ms. Afterwards it probes past gently, so a link that got faster is found.
REPROBE_AFTER_SECONDS = 30.0
KNOWN_LIMIT_FRACTION = 0.97


class CapacityEstimator:
    """Per-direction usable-capacity estimator with an explicit quality state."""

    def __init__(self, settings: Settings, direction: Direction) -> None:
        self._settings = settings
        self.direction = direction
        self._estimate_mbps: float | None = None
        self._last_valid_sample_at: datetime | None = None
        self._last_sample_mbps: float | None = None
        self._valid_sample_count = 0
        self._recent_samples: deque[float] = deque(maxlen=40)
        self._window_seconds = 0.0
        self._last_saturated = False
        self._reason = "NO_SAMPLES_YET"
        self._delivered_history: deque[tuple[datetime, float]] = deque(maxlen=400)
        self._last_backoff_at: datetime | None = None
        self._last_probe_at: datetime | None = None
        self._backoff_point_mbps: float | None = None

    def observe(
        self,
        *,
        served_mbps: float,
        offered_mbps: float,
        queue_occupancy_percent: float,
        added_delay_ms: float,
        elapsed_seconds: float,
        shaped_total_mbps: float | None = None,
        now: datetime | None = None,
    ) -> CapacityEstimate:
        """Feed one sampling interval of observations and return the estimate.

        ``shaped_total_mbps`` is the total rate this controller is itself
        imposing, when it is imposing one. It is the difference between "the
        link could not go faster" and "we would not let it", and without it
        the estimator mistakes its own policy for the link's limit.
        """
        now = now or datetime.now(UTC)
        self._window_seconds = elapsed_seconds

        if served_mbps > 0:
            self._delivered_history.append((now, served_mbps))
        self._prune_history(now)

        # Saturation is judged from measured delay only. The queue occupancy a
        # direction reports includes our own gateway's queue, which fills
        # whenever one of our class ceilings binds; counting it as link
        # saturation pulled a 100 Mbps link's estimate down to 42 Mbps in the
        # laboratory. Delay is also all a real home gateway can see of its
        # provider's queue. ``queue_occupancy_percent`` is still accepted so
        # callers need not change, and is reported, but it is not evidence.
        congested = added_delay_ms >= SATURATION_ADDED_DELAY_MS
        demand_met = offered_mbps >= served_mbps * 0.98
        shaping_limited = (
            shaped_total_mbps is not None
            and shaped_total_mbps > 0
            and served_mbps >= shaped_total_mbps * SHAPING_LIMITED_FRACTION
        )

        saturated = congested and demand_met and not shaping_limited
        self._last_saturated = saturated
        self._last_sample_mbps = served_mbps

        if self._should_back_off(served_mbps, added_delay_ms, shaped_total_mbps, now):
            assert self._estimate_mbps is not None
            # When queueing delay appears while this direction is busy, what
            # it is delivering is about what the link can carry. Back off from
            # that, and remember it as the limit, rather than from an estimate
            # that probing may already have pushed past the link: backing off
            # 10% from a 115 Mbps estimate on a 100 Mbps link still left the
            # shaper above the link, and delay stayed high for seconds.
            limit = min(self._estimate_mbps, served_mbps)
            self._backoff_point_mbps = limit
            self._estimate_mbps = limit * BACKOFF_FACTOR
            # Reset the delivered-rate floor to the new estimate, or the floor
            # would put the old, too-high value straight back.
            self._delivered_history.clear()
            self._delivered_history.append((now, self._estimate_mbps))
            self._last_backoff_at = now
            self._last_valid_sample_at = now
            self._reason = "DELAY_ABOVE_TARGET_WHILE_SHAPING_BACKED_OFF"
            return self.current(now=now)

        if saturated and served_mbps > 0:
            self._recent_samples.append(served_mbps)
            self._valid_sample_count += 1
            self._last_valid_sample_at = now
            self._apply_sample(served_mbps)
            self._reason = "SATURATED_DELIVERY_RATE_SAMPLE"
        elif (
            # Busy near our own rate, with no queueing delay: no evidence the
            # link is the limit. 80% rather than the 92% used to discard
            # samples, because real TCP under a fair-queuing gateway runs at
            # about 80 to 85% of the shaped rate; at 92% the laboratory never
            # probed and an estimate stayed wherever its first sample landed.
            shaped_total_mbps
            and served_mbps >= shaped_total_mbps * BACKOFF_BUSY_FRACTION
            and added_delay_ms < PROBE_DELAY_MS
            and self._estimate_mbps is not None
            and self._probe_due(now)
        ):
            near_limit = (
                self._backoff_point_mbps is not None
                and self._estimate_mbps >= self._backoff_point_mbps * NEAR_LIMIT_FRACTION
            )
            factor = PROBE_FACTOR_NEAR_LIMIT if near_limit else PROBE_FACTOR
            applied_equivalent = shaped_total_mbps / self._settings.capacity_headroom_fraction
            ceiling = applied_equivalent * (1.0 + MAX_PROBE_LEAD_FRACTION)
            if (
                self._backoff_point_mbps is not None
                and self._last_backoff_at is not None
                and (now - self._last_backoff_at).total_seconds() < REPROBE_AFTER_SECONDS
            ):
                ceiling = min(ceiling, self._backoff_point_mbps * KNOWN_LIMIT_FRACTION)
            self._estimate_mbps = max(
                self._estimate_mbps, min(self._estimate_mbps * factor, ceiling)
            )
            self._last_probe_at = now
            self._last_valid_sample_at = now
            self._reason = "SHAPER_LIMITED_WITHOUT_DELAY_PROBING_UPWARD"
        elif shaping_limited and not congested and self._estimate_mbps is not None:
            # The link carried everything our shaper let through, without a
            # queue building. That says nothing new about the ceiling, so the
            # estimate is unchanged, but it does confirm the estimate still
            # holds. Without this, shaping successfully below the link makes
            # the estimate go stale, and a stale estimate blocks every later
            # adjustment. A real drop builds a queue and ends the confirmation.
            self._last_valid_sample_at = now
            self._reason = "SHAPED_RATE_DELIVERED_WITHOUT_QUEUE_CONFIRMS_ESTIMATE"
        elif shaping_limited:
            self._reason = "SAMPLE_LIMITED_BY_OUR_OWN_SHAPING_IGNORED"
        elif self._estimate_mbps is None:
            self._reason = "LOW_DEMAND_CAPACITY_NOT_OBSERVABLE"
        else:
            self._reason = "NO_NEW_SATURATED_SAMPLE_RETAINING_ESTIMATE"

        # Stop an existing estimate ratcheting below what the link has just
        # been seen to carry. This is a floor on an estimate already made, not
        # grounds to invent one: a quiet link delivering a little says nothing
        # about its ceiling, and treating that as an estimate would shape a
        # fast link down to the trickle it happened to be carrying.
        if self._estimate_mbps is not None:
            floor = self._delivered_floor()
            if floor is not None and self._estimate_mbps < floor:
                self._estimate_mbps = floor
                self._reason = "RAISED_TO_OBSERVED_DELIVERED_RATE"

        return self.current(now=now)

    def _should_back_off(
        self,
        served_mbps: float,
        added_delay_ms: float,
        shaped_total_mbps: float | None,
        now: datetime,
    ) -> bool:
        if self._estimate_mbps is None or not shaped_total_mbps or shaped_total_mbps <= 0:
            return False
        if added_delay_ms < BACKOFF_DELAY_MS:
            return False
        if served_mbps < shaped_total_mbps * BACKOFF_BUSY_FRACTION:
            return False
        return not (
            self._last_backoff_at is not None
            and (now - self._last_backoff_at).total_seconds() < BACKOFF_INTERVAL_SECONDS
        )

    def _probe_due(self, now: datetime) -> bool:
        for last, interval in (
            (self._last_probe_at, PROBE_INTERVAL_SECONDS),
            (self._last_backoff_at, BACKOFF_INTERVAL_SECONDS),
        ):
            if last is not None and (now - last).total_seconds() < interval:
                return False
        return True

    def _prune_history(self, now: datetime) -> None:
        cutoff = now.timestamp() - DELIVERED_FLOOR_WINDOW_SECONDS
        while self._delivered_history and self._delivered_history[0][0].timestamp() < cutoff:
            self._delivered_history.popleft()

    def _delivered_floor(self) -> float | None:
        if not self._delivered_history:
            return None
        return max(rate for _, rate in self._delivered_history)

    def _apply_sample(self, sample_mbps: float) -> None:
        if self._estimate_mbps is None:
            self._estimate_mbps = sample_mbps
            return
        alpha = self._settings.capacity_ewma_alpha
        proposed = self._estimate_mbps + alpha * (sample_mbps - self._estimate_mbps)
        # Bound how far one update may move the estimate.
        ceiling = self._estimate_mbps * (1.0 + MAX_STEP_FRACTION)
        floor = self._estimate_mbps * (1.0 - MAX_STEP_FRACTION)
        self._estimate_mbps = min(max(proposed, floor), ceiling)

    def _quality(self, now: datetime) -> DataQuality:
        if self._estimate_mbps is None:
            return DataQuality.NO_DATA
        if self._last_valid_sample_at is None:
            return DataQuality.NO_DATA
        age = (now - self._last_valid_sample_at).total_seconds()
        if age > self._settings.capacity_sample_staleness_seconds:
            return DataQuality.STALE
        if self._valid_sample_count < 3:
            return DataQuality.LOW_CONFIDENCE
        return DataQuality.GOOD

    def current(self, now: datetime | None = None) -> CapacityEstimate:
        now = now or datetime.now(UTC)
        quality = self._quality(now)
        usable = self._estimate_mbps
        if usable is not None:
            # Keep a configured safety margin below the observed rate so a
            # policy built on this estimate does not immediately oversubscribe.
            usable = usable * self._settings.capacity_headroom_fraction

        return CapacityEstimate(
            direction=self.direction,
            usable_capacity_mbps=round(usable, 4) if usable is not None else None,
            delivery_rate_sample_mbps=(
                round(self._last_sample_mbps, 4) if self._last_sample_mbps is not None else None
            ),
            sample_count=self._valid_sample_count,
            sample_window_seconds=round(self._window_seconds, 3),
            ewma_alpha=self._settings.capacity_ewma_alpha,
            quality=quality,
            saturated_observation=self._last_saturated,
            reason=self._reason,
            updated_at=self._last_valid_sample_at,
            fallback_capacity_mbps=None,
        )

    def is_usable_for_policy(self, now: datetime | None = None) -> bool:
        """Whether the estimate is good enough to build a policy on."""
        return self._quality(now or datetime.now(UTC)) in (
            DataQuality.GOOD,
            DataQuality.LOW_CONFIDENCE,
        )
