"""Model 2 event metrics and the B0 rule baseline."""

from __future__ import annotations

import math

import pytest

from ml.model2.baseline import B0Params, RunForTuning, b0_alarm, b0_score, tune_b0
from ml.model2.labels import Episode
from ml.model2.metrics import (
    EventMetrics,
    alarm_runs,
    average_precision,
    brier_score,
    event_metrics,
    prevalence,
)

ONSET = 20
EPISODE = Episode(onset=ONSET, confirmed=ONSET + 2, end=ONSET + 5, direction="down")


def _alarms(n: int, *ticks: int) -> list[bool]:
    on = set(ticks)
    return [t in on for t in range(n)]


class TestEventMetrics:
    def test_consecutive_alarms_are_one_alarm_episode(self) -> None:
        assert alarm_runs(_alarms(10, 2, 3, 4, 7)) == [(2, 4), (7, 7)]

    def test_an_alarm_within_the_horizon_before_the_onset_detects_the_event(self) -> None:
        m = event_metrics(_alarms(40, ONSET - 5), [EPISODE], horizon=5)
        assert m.event_recall == 1.0
        assert m.lead_times_seconds == [5.0]

    def test_an_alarm_earlier_than_the_horizon_does_not_count(self) -> None:
        m = event_metrics(_alarms(40, ONSET - 6), [EPISODE], horizon=5)
        assert m.event_recall == 0.0
        assert m.missed_event_rate == 1.0

    def test_an_alarm_during_the_episode_is_detection_and_ignored(self) -> None:
        m = event_metrics(_alarms(40, ONSET, ONSET + 1), [EPISODE], horizon=5)
        assert m.event_recall == 0.0
        assert m.alarm_episodes == 0  # neither a prediction nor a false alarm

    def test_lead_time_is_measured_from_the_earliest_alarm_in_the_window(self) -> None:
        m = event_metrics(_alarms(40, ONSET - 4, ONSET - 1), [EPISODE], horizon=5,
                          tick_seconds=1.0)
        assert m.lead_times_seconds == [4.0]

    def test_an_alarm_followed_by_no_onset_is_a_false_alarm_per_quiet_hour(self) -> None:
        n = 3600
        m = event_metrics(_alarms(n, 100, 101, 2000), [], horizon=5)
        assert m.alarm_episodes == 2 and m.false_alarms == 2
        assert m.false_alarms_per_hour == pytest.approx(2.0)

    def test_quiet_time_excludes_congested_ticks(self) -> None:
        m = event_metrics(_alarms(40), [EPISODE], horizon=5)
        assert m.quiet_seconds == 40 - (EPISODE.end - EPISODE.onset + 1)

    def test_precision_counts_alarm_episodes_followed_by_an_onset(self) -> None:
        m = event_metrics(_alarms(40, ONSET - 3, 5), [EPISODE], horizon=5)
        assert m.alarm_episodes == 2
        assert m.event_precision == 0.5

    def test_actionable_share_uses_the_measured_reaction_time(self) -> None:
        m = EventMetrics(lead_times_seconds=[1.0, 2.0, 4.0, 6.0], min_actionable_lead_seconds=3.0)
        assert m.actionable_share == 0.5
        assert EventMetrics(lead_times_seconds=[1.0]).actionable_share is None

    def test_runs_pool_by_counts_not_by_averaging_rates(self) -> None:
        a = event_metrics(_alarms(40, ONSET - 2), [EPISODE], horizon=5)
        b = event_metrics(_alarms(40), [EPISODE], horizon=5)
        pooled = a.merge(b)
        assert (pooled.events, pooled.detected) == (2, 1)
        assert pooled.event_recall == 0.5


class TestScoreMetrics:
    def test_perfect_ranking_has_average_precision_one(self) -> None:
        assert average_precision([0.9, 0.8, 0.1, 0.0], [1, 1, 0, 0]) == pytest.approx(1.0)

    def test_a_constant_score_cannot_beat_prevalence(self) -> None:
        labels = [1, 0, 0, 1, 0, 0, 0, 1]
        ap = average_precision([0.5] * len(labels), labels)
        assert ap is not None and ap <= prevalence(labels)  # type: ignore[operator]

    def test_no_positives_means_no_average_precision(self) -> None:
        assert average_precision([0.1, 0.2], [0, 0]) is None

    def test_brier_score(self) -> None:
        assert brier_score([1.0, 0.0], [1, 0]) == 0.0
        assert brier_score([0.5, 0.5], [1, 0]) == 0.25


class TestB0:
    BUSY = {"down_utilisation_est": 0.9, "delay_slope_5s": 3.0, "flow_arrivals_5s": 0.0}

    def test_climbing_delay_on_a_busy_link_raises_an_alarm(self) -> None:
        assert b0_alarm(self.BUSY, B0Params())

    def test_climbing_delay_on_a_quiet_link_does_not(self) -> None:
        assert not b0_alarm({**self.BUSY, "down_utilisation_est": 0.3}, B0Params())

    def test_a_new_flow_on_a_busy_link_raises_an_alarm(self) -> None:
        features = {"down_utilisation_est": 0.75, "delay_slope_5s": 0.0, "flow_arrivals_5s": 1.0}
        assert b0_alarm(features, B0Params())

    def test_missing_inputs_never_raise_an_alarm(self) -> None:
        assert not b0_alarm({**self.BUSY, "down_utilisation_est": math.nan}, B0Params())
        assert b0_score({}, B0Params()) == 0.0

    def test_the_score_at_one_is_exactly_the_alarm_rule(self) -> None:
        for slope in (0.0, 1.0, 2.0, 5.0):
            for util in (0.2, 0.7, 0.85, 0.99):
                f = {"down_utilisation_est": util, "delay_slope_5s": slope,
                     "flow_arrivals_5s": 0.0}
                assert b0_alarm(f, B0Params()) == (b0_score(f, B0Params()) >= 1.0)


class TestTuning:
    def _run(self) -> RunForTuning:
        # Quiet and busy-but-flat ticks, then delay climbs before the onset.
        features = []
        for t in range(120):
            slope = 3.0 if ONSET + 40 - 5 <= t < ONSET + 40 else 0.5
            util = 0.92 if t >= 30 else 0.4
            features.append({"down_utilisation_est": util, "delay_slope_5s": slope,
                             "flow_arrivals_5s": 0.0})
        episode = Episode(onset=ONSET + 40, confirmed=ONSET + 42, end=ONSET + 50,
                          direction="down")
        return RunForTuning(features, [episode])

    def test_tuning_meets_the_false_alarm_budget(self) -> None:
        result = tune_b0([self._run()] * 3, horizon=5, max_false_alarms_per_hour=1.0)
        assert result is not None
        params, metrics = result
        assert metrics.event_recall == 1.0
        assert (metrics.false_alarms_per_hour or 0.0) <= 1.0
        assert params.delay_slope_ms_per_s > 0.5  # must not fire on the flat slope

    def test_an_impossible_budget_returns_nothing_rather_than_relaxing_it(self) -> None:
        run = RunForTuning(
            [{"down_utilisation_est": 0.99, "delay_slope_5s": 50.0, "flow_arrivals_5s": 1.0}]
            * 60,
            [],
        )
        assert tune_b0([run], horizon=5, max_false_alarms_per_hour=0.0) is None
