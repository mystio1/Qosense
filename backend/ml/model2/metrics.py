"""Model 2 evaluation, counted per congestion event rather than per window.

One-second windows are strongly autocorrelated, so window-level accuracy
says little. These measures follow the Round 2 Technical Recommendation
(section 7.2):

* **Event recall**: share of onsets with at least one alarm in
  ``[τ0 − H, τ0)``. Missed-event rate is ``1 − recall``.
* **Event precision**: share of alarm episodes (consecutive alarm ticks
  merged) followed by an onset: one in ``(start, end + H]``.
* **False alarms per hour** of non-congested time: alarm episodes followed by
  no onset, divided by the hours spent outside any episode.
* **Lead time**: ``τ0`` minus the earliest alarm in ``[τ0 − H, τ0)``, per
  detected event; reported as a distribution.
* **Actionable share**: detected events whose lead time is at least the
  measured reaction time (alarm to verified ``APPLIED`` read-back).
* **PR-AUC** (average precision) over windows that are not excluded,
  reported beside the prevalence, which is what random scoring achieves.

Alarms raised inside an episode are ignored: by then the congestion is
already happening, and counting them would reward detection as prediction.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

from ml.model2.labels import Episode


@dataclass
class EventMetrics:
    events: int = 0
    detected: int = 0
    alarm_episodes: int = 0
    true_alarm_episodes: int = 0
    quiet_seconds: float = 0.0
    lead_times_seconds: list[float] = field(default_factory=list)
    min_actionable_lead_seconds: float | None = None

    @property
    def event_recall(self) -> float | None:
        return self.detected / self.events if self.events else None

    @property
    def missed_event_rate(self) -> float | None:
        recall = self.event_recall
        return None if recall is None else 1.0 - recall

    @property
    def event_precision(self) -> float | None:
        return self.true_alarm_episodes / self.alarm_episodes if self.alarm_episodes else None

    @property
    def false_alarms(self) -> int:
        return self.alarm_episodes - self.true_alarm_episodes

    @property
    def false_alarms_per_hour(self) -> float | None:
        hours = self.quiet_seconds / 3600.0
        return self.false_alarms / hours if hours > 0 else None

    @property
    def actionable_share(self) -> float | None:
        if self.min_actionable_lead_seconds is None or not self.lead_times_seconds:
            return None
        ok = [t for t in self.lead_times_seconds if t >= self.min_actionable_lead_seconds]
        return len(ok) / len(self.lead_times_seconds)

    def lead_quantile(self, q: float) -> float | None:
        if not self.lead_times_seconds:
            return None
        ordered = sorted(self.lead_times_seconds)
        return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]

    def merge(self, other: EventMetrics) -> EventMetrics:
        """Pool counts across runs; lead times are concatenated."""
        return EventMetrics(
            events=self.events + other.events,
            detected=self.detected + other.detected,
            alarm_episodes=self.alarm_episodes + other.alarm_episodes,
            true_alarm_episodes=self.true_alarm_episodes + other.true_alarm_episodes,
            quiet_seconds=self.quiet_seconds + other.quiet_seconds,
            lead_times_seconds=self.lead_times_seconds + other.lead_times_seconds,
            min_actionable_lead_seconds=self.min_actionable_lead_seconds,
        )


def alarm_runs(alarms: Sequence[bool]) -> list[tuple[int, int]]:
    """Consecutive alarm ticks merged into ``(start, end)`` episodes."""
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for t, on in enumerate(alarms):
        if on and start is None:
            start = t
        elif not on and start is not None:
            runs.append((start, t - 1))
            start = None
    if start is not None:
        runs.append((start, len(alarms) - 1))
    return runs


def event_metrics(
    alarms: Sequence[bool],
    episodes: Sequence[Episode],
    horizon: int,
    *,
    tick_seconds: float = 1.0,
    min_actionable_lead_seconds: float | None = None,
) -> EventMetrics:
    """Event-level metrics for one run."""
    n = len(alarms)
    inside = [False] * n
    for episode in episodes:
        for t in range(episode.onset, min(episode.end, n - 1) + 1):
            inside[t] = True
    # An alarm during an episode is detection, not prediction.
    predictive = [bool(a) and not inside[t] for t, a in enumerate(alarms)]

    out = EventMetrics(
        events=len(episodes),
        quiet_seconds=sum(1 for t in range(n) if not inside[t]) * tick_seconds,
        min_actionable_lead_seconds=min_actionable_lead_seconds,
    )
    for episode in episodes:
        window = range(max(0, episode.onset - horizon), episode.onset)
        early = [t for t in window if predictive[t]]
        if early:
            out.detected += 1
            out.lead_times_seconds.append((episode.onset - early[0]) * tick_seconds)

    onsets = [e.onset for e in episodes]
    for start, end in alarm_runs(predictive):
        out.alarm_episodes += 1
        if any(start < onset <= end + horizon for onset in onsets):
            out.true_alarm_episodes += 1
    return out


def average_precision(scores: Sequence[float], labels: Sequence[int]) -> float | None:
    """Area under the precision-recall curve as a step sum (as scikit-learn does).

    Ties are broken pessimistically: negatives before positives at equal
    score, so a constant score cannot look better than chance.
    """
    pairs = [(s, y) for s, y in zip(scores, labels, strict=True) if not math.isnan(s)]
    positives = sum(y for _, y in pairs)
    if positives == 0:
        return None
    pairs.sort(key=lambda p: (-p[0], p[1]))
    true_positives = 0
    ap = 0.0
    for rank, (_, y) in enumerate(pairs, start=1):
        if y:
            true_positives += 1
            ap += true_positives / rank
    return ap / positives


def prevalence(labels: Sequence[int]) -> float | None:
    return sum(labels) / len(labels) if labels else None


def brier_score(probabilities: Sequence[float], labels: Sequence[int]) -> float | None:
    if not labels:
        return None
    return sum((p - y) ** 2 for p, y in zip(probabilities, labels, strict=True)) / len(labels)
