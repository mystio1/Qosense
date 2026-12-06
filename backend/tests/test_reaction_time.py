"""Controller reaction time, measured from recorded events (evaluation/reaction_time.py)."""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from evaluation.reaction_time import analyse_events, combine, held_profile, select_recordings

T0 = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
HOLD = 4.0


def _iso(seconds: float) -> str:
    return (T0 + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


class Run:
    """Builds the recorded event stream of one run, tick by tick."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self._n = 0

    def _id(self) -> str:
        self._n += 1
        return f"evt-{self._n:04d}"

    def tick(self, t: float) -> None:
        self.events.append({"event_id": self._id(), "type": "metrics.snapshot",
                            "timestamp": _iso(t), "payload": {"elapsed_seconds": t}})

    def decide(self, t: float, *, since: float, profile: str = "PROTECT_INTERACTIVE",
               applied_after: float | None = None, accepted: bool = True,
               candidates: list[dict[str, Any]] | None = None) -> str:
        evaluating = self._id()
        self.events.append({"event_id": evaluating, "type": "policy.evaluating",
                            "timestamp": _iso(t),
                            "payload": {"elapsed_seconds": t,
                                        "seconds_since_policy_change": since,
                                        "current_profile": "PROTECT_INTERACTIVE"}})
        policy_id = f"policy-{self._n}"
        self.events.append({"event_id": self._id(), "type": "policy.proposed",
                            "timestamp": _iso(t + 0.001),
                            "payload": {"policy_id": policy_id, "profile": profile,
                                        "source_event_ids": [evaluating],
                                        "safety": {"accepted": accepted},
                                        "candidates": candidates or []}})
        if applied_after is not None:
            self.events.append({"event_id": self._id(), "type": "policy.applied",
                                "timestamp": _iso(t + applied_after),
                                "payload": {"policy_id": policy_id, "status": "APPLIED",
                                            "completed_at": _iso(t + applied_after),
                                            "apply_duration_ms": applied_after * 900,
                                            "read_back": {"matches_intent": True}}})
        return policy_id


def _candidate(profile: str, cost: float, *violations: str) -> dict[str, Any]:
    return {"profile": profile, "total_cost": cost, "eligible": not violations,
            "hard_constraint_violations": list(violations)}


HOLD_ONLY = "VIOLATION_MIN_HOLD_NOT_SATISFIED"


class TestDirectReaction:
    def test_decision_to_verified_applied_is_measured_from_the_decision_tick(self) -> None:
        run = Run()
        run.tick(10.0)
        run.decide(10.0, since=9.0, applied_after=0.15)
        result = analyse_events(run.events, HOLD)
        assert result.direct_s == [pytest.approx(0.15)]

    def test_an_apply_whose_read_back_does_not_match_is_not_a_reaction(self) -> None:
        run = Run()
        run.decide(10.0, since=9.0, applied_after=0.15)
        run.events[-1]["payload"]["read_back"]["matches_intent"] = False
        assert analyse_events(run.events, HOLD).direct_s == []


class TestWarningAtARandomTick:
    def test_waits_for_the_next_evaluation(self) -> None:
        # Evaluations every other tick: a warning at t = 11 waits for t = 12.
        run = Run()
        for t in (10.0, 11.0, 12.0):
            run.tick(t)
        run.decide(10.0, since=9.0)
        run.decide(12.0, since=11.0)
        result = analyse_events(run.events, HOLD)
        assert result.wait_for_evaluation_s == [0.0, pytest.approx(1.0), 0.0]
        assert result.evaluation_gaps_s == [pytest.approx(2.0)]

    def test_a_profile_change_also_waits_for_the_hold(self) -> None:
        # A change at t = 9.5 holds profile changes until 13.5: the first
        # evaluation outside it is at t = 14.
        run = Run()
        run.tick(10.0)
        for t in (10.0, 12.0, 14.0):
            run.decide(t, since=t - 9.5)
        result = analyse_events(run.events, HOLD)
        assert result.wait_for_evaluation_and_hold_s == [pytest.approx(4.0)]
        assert result.wait_for_evaluation_s == [0.0]

    def test_combined_reaction_adds_the_measured_decision_to_applied_time(self) -> None:
        run = Run()
        run.tick(10.0)
        run.decide(10.0, since=9.0, applied_after=0.2)
        summary = combine([analyse_events(run.events, HOLD)], HOLD)
        reaction = summary["warning_at_a_random_tick"]["reaction_with_profile_change_s"]
        assert reaction["median"] == pytest.approx(0.2)
        assert summary["recommended_min_actionable_lead_seconds"] == pytest.approx(0.2)


class TestHeldDecisions:
    def test_a_cheaper_profile_kept_out_only_by_the_hold_is_held(self) -> None:
        proposal = {"profile": "PROTECT_INTERACTIVE", "candidates": [
            _candidate("KEEP_CURRENT", 0.30),
            _candidate("LIMIT_BULK", 0.10, HOLD_ONLY),
        ]}
        assert held_profile(proposal) == "LIMIT_BULK"

    def test_the_winner_is_the_cheapest_eligible_candidate_not_the_label(self) -> None:
        # The recorded profile names the installed one when KEEP_CURRENT wins.
        proposal = {"profile": "PROTECT_INTERACTIVE", "candidates": [
            _candidate("KEEP_CURRENT", 0.001),
            _candidate("PROTECT_INTERACTIVE", 0.32),
            _candidate("LIMIT_BULK", 0.24, HOLD_ONLY),
        ]}
        assert held_profile(proposal) is None

    def test_a_candidate_with_another_violation_is_not_held_by_the_hold(self) -> None:
        proposal = {"profile": "KEEP_CURRENT", "candidates": [
            _candidate("KEEP_CURRENT", 0.30),
            _candidate("LIMIT_BULK", 0.10, HOLD_ONLY, "VIOLATION_NO_BULK_FLOW_TO_LIMIT"),
        ]}
        assert held_profile(proposal) is None

    def test_held_until_applied_or_lapsed(self) -> None:
        held = [_candidate("KEEP_CURRENT", 0.30), _candidate("LIMIT_BULK", 0.10, HOLD_ONLY)]
        run = Run()
        run.decide(10.0, since=1.0, profile="PROTECT_INTERACTIVE", candidates=held)
        run.decide(12.0, since=3.0, profile="PROTECT_INTERACTIVE", candidates=held)
        run.decide(14.0, since=5.0, profile="LIMIT_BULK", applied_after=0.2)
        run.decide(20.0, since=6.0, profile="PROTECT_INTERACTIVE", candidates=held)
        # Preference gone: a different profile is applied, not the held one.
        run.decide(22.0, since=8.0, profile="PROTECT_INTERACTIVE", applied_after=0.1)
        result = analyse_events(run.events, HOLD)
        assert result.held_wait_s == [pytest.approx(4.2)]
        assert result.held_lapsed == 1


class TestBlockedBySafetyGuard:
    def test_waits_until_the_next_verified_change(self) -> None:
        run = Run()
        run.decide(10.0, since=9.0, accepted=False)
        run.decide(11.0, since=10.0, accepted=False)
        run.decide(12.0, since=11.0, applied_after=0.1)
        result = analyse_events(run.events, HOLD)
        assert result.blocked_wait_s == [pytest.approx(2.1)]


def test_a_recording_still_being_written_is_skipped(tmp_path: Path) -> None:
    (tmp_path / "20261204t090000z-x.jsonl.gz").write_bytes(b"")  # empty: being written
    complete = tmp_path / "20261204t090100z-y.jsonl.gz"
    with gzip.open(complete, "wt", encoding="utf-8") as handle:
        header = {"kind": "header", "recorded_at": "2026-12-04T09:01:00+00:00",
                  "data_mode": "LIVE", "config": {"mode": "CLASSIFIER_ONLY"}}
        handle.write(json.dumps(header) + "\n")
        handle.write(json.dumps({"kind": "event", "t": 0.0, "event": {
            "event_id": "e1", "type": "experiment.completed", "payload": {}}}) + "\n")
    chosen = select_recordings(tmp_path, "2026-12-04T09:00:00", "2026-12-04T10:00:00")
    assert chosen == [complete]
