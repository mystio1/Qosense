"""Congestion-onset labels for Model 2, computed offline from a whole run.

The target follows the Round 2 Technical Recommendation (Rev. 2, section 6.3)
and ``docs/ML_SPEC.md`` section 3.

* A tick **qualifies** in a direction when the probe shows loaded delay
  (``added_delay ≥ D_thr``) *and* there is saturation evidence in that
  direction: true utilisation ``≥ U_thr``, or the emulated bottleneck queue or
  the gateway queue ``≥ Q_thr`` full. Utilisation and the bottleneck queue are
  privileged laboratory values: they may define labels, never features.
* An **episode** starts at the *first* qualifying tick of a run of at least
  ``P`` consecutive qualifying ticks (the onset, τ0). Persistence is confirmed
  in hindsight at τ0 + P − 1; that tick is never used as the event time. The
  episode lasts until ``R`` consecutive ticks do not qualify; its end is the
  last qualifying tick before that gap.
* A window at tick ``t`` is **positive** for horizon ``H`` when an onset falls
  in ``(t, t + H]``, negative when none does, and **excluded** when ``t`` is
  inside an episode (that would be detection, not prediction), when the
  measurement at ``t`` is missing, or when ``(t, t + H]`` runs so close to the
  end of the recording that an onset there could not be confirmed.

One clarification of the recommendation. Read literally, "preceded by ≥ R
non-qualifying ticks" would let a single unconfirmed blip suppress the onset
of real congestion that follows it within ``R`` ticks. Its stated purpose is
to stop one oscillating episode from being counted as many onsets, so ``R`` is
applied *between episodes*: an episode ends only after ``R`` quiet ticks, and
an unconfirmed blip does not block a later onset.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass

DIRECTIONS = ("down", "up")


@dataclass(frozen=True)
class LabelSpec:
    """Every choice that defines a label. Freeze before looking at test data."""

    delay_threshold_ms: float = 30.0  # D_thr: matches added_delay_target_ms
    utilisation_threshold: float = 0.9  # U_thr: served ÷ configured rate
    queue_threshold_percent: float = 25.0  # Q_thr: occupancy of a queue
    persistence_ticks: int = 3  # P
    refractory_ticks: int = 10  # R
    horizon_ticks: tuple[int, ...] = (2, 3, 5, 10)  # candidate H values
    version: str = "label-spec-draft"

    def __post_init__(self) -> None:
        if self.persistence_ticks < 1 or self.refractory_ticks < 1:
            raise ValueError("Persistence and refractory periods must be at least one tick.")
        if not self.horizon_ticks or min(self.horizon_ticks) < 1:
            raise ValueError("Every horizon must be at least one tick.")

    def key(self) -> str:
        """Content hash: any change to a threshold is a different dataset."""
        blob = json.dumps(asdict(self), sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class TickEvidence:
    """What the labeller may use at one tick. ``None`` means not measured."""

    added_delay_ms: float | None
    down_utilisation: float | None = None  # privileged
    up_utilisation: float | None = None  # privileged
    down_bottleneck_queue_percent: float | None = None  # privileged
    up_bottleneck_queue_percent: float | None = None  # privileged
    down_gateway_queue_percent: float | None = None
    up_gateway_queue_percent: float | None = None


@dataclass(frozen=True)
class Qualification:
    down: bool
    up: bool
    missing: bool

    @property
    def any(self) -> bool:
        return self.down or self.up


@dataclass(frozen=True)
class Episode:
    onset: int  # τ0, the first qualifying tick: the event time
    confirmed: int  # τ0 + P − 1, used only to decide the episode was real
    end: int  # last qualifying tick before R quiet ticks
    direction: str  # "down", "up" or "both", whichever qualified at the onset


@dataclass(frozen=True)
class WindowLabel:
    tick: int
    horizon: int
    y: int | None  # 1, 0, or None when excluded
    excluded: str | None  # "in_episode", "missing", "censored" or None


def _at_least(value: float | None, threshold: float) -> bool:
    return value is not None and value >= threshold


def qualify(evidence: TickEvidence, spec: LabelSpec) -> Qualification:
    if evidence.added_delay_ms is None:
        return Qualification(down=False, up=False, missing=True)
    loaded = evidence.added_delay_ms >= spec.delay_threshold_ms

    def saturated(direction: str) -> bool:
        return (
            _at_least(getattr(evidence, f"{direction}_utilisation"), spec.utilisation_threshold)
            or _at_least(
                getattr(evidence, f"{direction}_bottleneck_queue_percent"),
                spec.queue_threshold_percent,
            )
            or _at_least(
                getattr(evidence, f"{direction}_gateway_queue_percent"),
                spec.queue_threshold_percent,
            )
        )

    return Qualification(
        down=loaded and saturated("down"), up=loaded and saturated("up"), missing=False
    )


def find_episodes(qualified: Sequence[Qualification], spec: LabelSpec) -> list[Episode]:
    """Confirmed congestion episodes, in order. Unconfirmed blips are not episodes."""
    flags = [q.any for q in qualified]
    n = len(flags)
    persistence, refractory = spec.persistence_ticks, spec.refractory_ticks
    episodes: list[Episode] = []
    i = 0
    while i < n:
        if not (i + persistence <= n and all(flags[i : i + persistence])):
            i += 1
            continue
        onset, confirmed = i, i + persistence - 1
        last_qualifying, quiet, k = confirmed, 0, confirmed + 1
        while k < n:
            if flags[k]:
                last_qualifying, quiet = k, 0
            else:
                quiet += 1
                if quiet >= refractory:
                    break
            k += 1
        at_onset = qualified[onset]
        direction = (
            "both" if at_onset.down and at_onset.up else "down" if at_onset.down else "up"
        )
        episodes.append(Episode(onset, confirmed, last_qualifying, direction))
        i = last_qualifying + 1
    return episodes


def label_windows(
    qualified: Sequence[Qualification], episodes: Sequence[Episode], horizon: int,
    spec: LabelSpec,
) -> list[WindowLabel]:
    """One label per tick for one horizon, with the reason for every exclusion."""
    n = len(qualified)
    inside = [False] * n
    for episode in episodes:
        for t in range(episode.onset, episode.end + 1):
            inside[t] = True
    onsets = [e.onset for e in episodes]
    # The latest tick at which an onset could still be confirmed in this run.
    last_confirmable_onset = n - spec.persistence_ticks
    labels: list[WindowLabel] = []
    for t in range(n):
        if inside[t]:
            labels.append(WindowLabel(t, horizon, None, "in_episode"))
        elif qualified[t].missing:
            labels.append(WindowLabel(t, horizon, None, "missing"))
        elif any(t < onset <= t + horizon for onset in onsets):
            labels.append(WindowLabel(t, horizon, 1, None))
        elif t + horizon > last_confirmable_onset:
            # An onset in (t, t + H] could exist but not be confirmable yet.
            labels.append(WindowLabel(t, horizon, None, "censored"))
        else:
            labels.append(WindowLabel(t, horizon, 0, None))
    return labels


def label_run(
    evidence: Sequence[TickEvidence], spec: LabelSpec
) -> tuple[list[Qualification], list[Episode], dict[int, list[WindowLabel]]]:
    """Qualify every tick, find the episodes, and label every candidate horizon."""
    qualified = [qualify(e, spec) for e in evidence]
    episodes = find_episodes(qualified, spec)
    labels = {h: label_windows(qualified, episodes, h, spec) for h in spec.horizon_ticks}
    return qualified, episodes, labels
