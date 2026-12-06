"""Scoring functions used by the LIVE comparison."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from evaluation.compare_live import (
    INVALID,
    baseline_fault,
    delay_sensitive_loss,
    invalid_reasons,
    jain,
    recheck_baseline,
    recheck_loss,
)

TRUTH = {"call-down": "INTERACTIVE", "call-up": "INTERACTIVE", "tv1": "STREAMING_LIKE"}


def _report(**flows):  # type: ignore[no-untyped-def]
    return {"flows": flows}


def _udp(start: float, lost: int, total: int, direction: str = "DOWNLOAD") -> dict:  # type: ignore[type-arg]
    return {"protocol": "UDP", "direction": direction, "interval_start_seconds": start,
            "lost_packets": lost, "total_packets": total}


class TestJain:
    def test_equal_shares_are_perfectly_fair(self) -> None:
        assert jain([0.8, 0.8, 0.8]) == 1.0

    def test_one_taking_everything_scores_one_over_n(self) -> None:
        assert jain([1.0, 0.0, 0.0]) == pytest.approx(1 / 3, abs=1e-4)

    def test_fewer_than_two_flows_is_not_a_fairness_question(self) -> None:
        assert jain([0.9]) is None
        assert jain([0.0, 0.0]) is None


class TestDelaySensitiveLoss:
    def test_each_interval_counts_once_however_often_it_was_sampled(self) -> None:
        reports = [
            _report(**{"call-down": _udp(10.0, 4, 400)}),
            _report(**{"call-down": _udp(10.0, 4, 400)}),  # same interval again
            _report(**{"call-down": _udp(11.0, 0, 400)}),
        ]
        assert delay_sensitive_loss(reports, TRUTH) == 0.5  # 4 of 800

    def test_upload_flows_are_not_scored(self) -> None:
        # The sending generator cannot count what the far end lost.
        reports = [_report(**{"call-up": _udp(10.0, 40, 100, direction="UPLOAD")})]
        assert delay_sensitive_loss(reports, TRUTH) is None

    def test_other_classes_are_not_scored(self) -> None:
        reports = [_report(tv1=_udp(10.0, 50, 100))]
        assert delay_sensitive_loss(reports, TRUTH) is None

    def test_no_report_is_no_measurement_not_zero_loss(self) -> None:
        assert delay_sensitive_loss([], TRUTH) is None


def test_runs_with_laboratory_faults_are_counted_but_left_out_of_medians() -> None:
    from evaluation.compare_live import INVALID, summarise

    def row(status: str, delay: float) -> dict:  # type: ignore[type-arg]
        return {"scenario_id": "iso_during_call", "mode": "TRADITIONAL_ADAPTIVE",
                "status": status, "added_delay_median_ms": delay,
                "recovery_seconds_after_drop": None}

    cell = summarise([row("COMPLETED", 1.0), row("COMPLETED", 3.0), row(INVALID, 500.0),
                      row("TIMED_OUT", 900.0)])["iso_during_call"]["TRADITIONAL_ADAPTIVE"]
    assert cell["added_delay_median_ms"]["median"] == 2.0
    assert cell["added_delay_median_ms"]["max"] == 3.0
    assert cell["excluded_runs"] == 2


class TestImpossibleLossCounts:
    """iperf3 can print an interval's negative loss as a wrapped unsigned count."""

    def test_an_interval_losing_more_than_it_sent_is_left_out(self) -> None:
        reports = [
            _report(**{"call-down": _udp(10.0, 2, 400)}),
            _report(**{"call-down": _udp(11.0, 18446744073709551611, 400)}),
        ]
        assert delay_sensitive_loss(reports, TRUTH) == 0.5  # 2 of 400

    def test_a_stored_figure_over_100_percent_becomes_unmeasured(self) -> None:
        runs = [
            {"scenario_id": "iso_during_call", "mode": "CLASSIFIER_ONLY", "seed": 2001,
             "delay_sensitive_loss_percent": 1.7869038072815428e16},
            {"scenario_id": "iso_during_call", "mode": "NO_QOS", "seed": 2001,
             "delay_sensitive_loss_percent": 0.07},
        ]
        cleared = recheck_loss(runs)
        assert len(cleared) == 1
        assert runs[0]["delay_sensitive_loss_percent"] is None
        assert runs[0]["scoring_faults"] == ["LOSS_COUNT_WRAPPED"]
        assert runs[1]["delay_sensitive_loss_percent"] == 0.07
        assert "scoring_faults" not in runs[1]


class TestIdleBaselineCheck:
    """A round trip shorter than the emulated path's cannot be real."""

    def test_a_baseline_below_the_path_rtt_is_a_fault(self) -> None:
        assert baseline_fault(9.17, 18.0)
        assert not baseline_fault(18.1, 18.0)
        assert not baseline_fault(16.5, 18.0)  # within 10%: probe timing, not a fault

    def test_no_measurement_or_no_configured_path_is_not_a_fault(self) -> None:
        assert not baseline_fault(None, 18.0)
        assert not baseline_fault(9.0, None)

    def test_reasons_name_every_fault(self) -> None:
        assert invalid_reasons(0, 0, 18.1, 18.0) == []
        assert invalid_reasons(1, 4, 9.0, 18.0) == [
            "WATCHDOG_ACTED", "TICKS_WITHOUT_MEASUREMENT", "IDLE_BASELINE_BELOW_PATH_RTT",
        ]


def _recording(directory: Path, name: str, *, recorded_at: str, seed: int,
               baselines: list[float], mode: str = "CLASSIFIER_ONLY") -> Path:
    path = directory / name
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps({
            "kind": "header", "data_mode": "LIVE", "recorded_at": recorded_at,
            "config": {"scenario_id": "bottleneck_drop", "mode": mode, "seed": seed,
                       "parameters": {"base_rtt_ms": 18.0}},
        }) + "\n")
        for i, value in enumerate(baselines):
            handle.write(json.dumps({"kind": "event", "t": float(i), "event": {
                "type": "metrics.snapshot",
                "payload": {"elapsed_seconds": float(i), "idle_baseline_rtt_ms": value},
            }}) + "\n")
    return path


def _row(seed: int, mode: str = "CLASSIFIER_ONLY") -> dict:  # type: ignore[type-arg]
    return {"scenario_id": "bottleneck_drop", "mode": mode, "seed": seed,
            "status": "COMPLETED"}


class TestRecheckFromRecordings:
    def test_the_faulty_run_is_marked_and_the_clean_one_kept(self, tmp_path: Path) -> None:
        _recording(tmp_path, "a.jsonl.gz", recorded_at="2026-12-04T08:58:05+00:00",
                   seed=2000, baselines=[0.0, 18.1, 18.1, 9.17, 9.17])
        _recording(tmp_path, "b.jsonl.gz", recorded_at="2026-12-04T09:00:05+00:00",
                   seed=2001, baselines=[0.0, 18.1, 18.1])
        runs = [_row(2000), _row(2001)]
        marked = recheck_baseline(runs, tmp_path, "2026-12-04T10:00:00+00:00")
        assert len(marked) == 1 and "9.17" in marked[0]
        assert runs[0]["status"] == INVALID
        assert runs[0]["invalid_reasons"] == ["IDLE_BASELINE_BELOW_PATH_RTT"]
        assert runs[0]["recording"] == "a.jsonl.gz"
        assert runs[1]["status"] == "COMPLETED"
        assert runs[1]["idle_baseline_min_ms"] == pytest.approx(18.1)

    def test_matches_the_latest_recording_made_before_the_results(
        self, tmp_path: Path
    ) -> None:
        # An older batch's faulty recording of the same cell is not this run's,
        # and neither is a recording made after the results were written.
        _recording(tmp_path, "old.jsonl.gz", recorded_at="2026-12-03T22:00:00+00:00",
                   seed=2000, baselines=[18.1, 9.0])
        _recording(tmp_path, "this.jsonl.gz", recorded_at="2026-12-04T08:58:05+00:00",
                   seed=2000, baselines=[18.1, 18.1])
        _recording(tmp_path, "later.jsonl.gz", recorded_at="2026-12-04T11:00:00+00:00",
                   seed=2000, baselines=[18.1, 9.0])
        runs = [_row(2000)]
        assert recheck_baseline(runs, tmp_path, "2026-12-04T10:00:00+00:00") == []
        assert runs[0]["recording"] == "this.jsonl.gz"
        assert runs[0]["status"] == "COMPLETED"

    def test_runs_already_checked_or_invalid_are_left_alone(self, tmp_path: Path) -> None:
        _recording(tmp_path, "a.jsonl.gz", recorded_at="2026-12-04T08:58:05+00:00",
                   seed=2000, baselines=[18.1, 9.0])
        checked = {**_row(2000), "idle_baseline_min_ms": 18.1}
        invalid = {**_row(2000), "status": INVALID}
        assert recheck_baseline([checked, invalid], tmp_path, "2026-12-04T10:00:00+00:00") == []
        assert checked["status"] == "COMPLETED" and "recording" not in invalid


class TestTrueDownloadRate:
    """The laboratory's known link rate, used only to score the estimator."""

    PLAN = {
        "download_mbps": 100.0,
        "impairments": [
            {"at_seconds": 95.0, "download_fraction": 0.2},
            {"at_seconds": 45.0, "download_mbps": 50.0},
            {"at_seconds": 120.0, "download_fraction": 1.0},
        ],
    }

    def test_follows_the_published_schedule_in_time_order(self) -> None:
        from evaluation.compare_live import true_download_mbps

        assert true_download_mbps(self.PLAN, 10.0) == 100.0
        assert true_download_mbps(self.PLAN, 45.0) == 50.0
        assert true_download_mbps(self.PLAN, 100.0) == 20.0
        assert true_download_mbps(self.PLAN, 130.0) == 100.0

    def test_unknown_without_a_plan_rate(self) -> None:
        from evaluation.compare_live import true_download_mbps

        assert true_download_mbps({}, 10.0) is None


class TestAANoise:
    def _row(self, seed: int, p95: float, replicate: bool = False) -> dict:
        row = {
            "scenario_id": "iso_during_call",
            "mode": "CLASSIFIER_ONLY",
            "seed": seed,
            "status": "COMPLETED",
            "added_delay_p95_ms": p95,
        }
        if replicate:
            row["aa_replicate"] = True
        return row

    def test_pairs_each_copy_with_its_own_seed(self) -> None:
        from evaluation.compare_live import aa_noise

        runs = [
            self._row(1, 2.0), self._row(1, 3.5, True),
            self._row(2, 4.0), self._row(2, 3.0, True),
            self._row(3, 9.0),  # no copy: not paired
        ]
        noise = aa_noise(runs)["iso_during_call"]
        assert noise["pairs"] == 2
        assert noise["p95_delay_abs_difference_median_ms"] == 1.25
        assert noise["p95_delay_abs_difference_max_ms"] == 1.5

    def test_copies_stay_out_of_the_mode_medians(self) -> None:
        from evaluation.compare_live import summarise

        runs = [self._row(1, 2.0), self._row(1, 50.0, True)]
        cell = summarise(runs)["iso_during_call"]["CLASSIFIER_ONLY"]
        assert cell["added_delay_p95_ms"]["runs"] == 1
        assert cell["added_delay_p95_ms"]["median"] == 2.0

    def test_no_pairs_is_none_not_zero(self) -> None:
        from evaluation.compare_live import aa_noise

        assert aa_noise([self._row(1, 2.0)])["iso_during_call"] is None
