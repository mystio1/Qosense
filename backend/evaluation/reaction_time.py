"""Controller reaction time in the laboratory: decision to verified APPLIED.

Model 2 is only useful if its warning arrives earlier than the controller can
act on it (Round 2 Technical Recommendation, item 5: "choose the warning time
from our measured reaction time"). This script measures that reaction time
from recorded LIVE runs. Nothing is simulated or assumed: every number comes
from timestamps the controller and the laboratory agent recorded.

* **Direct reaction**: a decision until the laboratory agent has installed
  the policy and read it back from the kernel (`policy.applied`, status
  APPLIED, read-back matching the intent).
* **Held decision**: the cheapest eligible candidate was beaten only by one
  the minimum hold after the previous change kept out. The wait runs until
  that profile was applied, or the preference lapsed.
* **Blocked by the Safety Guard**: a change proposal was rejected; the wait
  runs until the next verified change.
* **A warning at a random tick**: what Model 2 would face. It waits for the
  next policy evaluation; if it needs a profile change, also for any hold
  still running; then the change takes the measured decision-to-APPLIED time.
  Evaluation times and holds are the ones recorded, not assumed.

    python -m evaluation.reaction_time --since 2026-12-04T08:47:00 --until 2026-12-04T09:47:00
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import Settings

RESULTS = Path("evaluation/results")
OUT = RESULTS / "reaction_time.json"
QOS_MODES = ("TRADITIONAL_ADAPTIVE", "CLASSIFIER_ONLY", "FULL_QOSENSE")
HOLD_VIOLATION = "VIOLATION_MIN_HOLD_NOT_SATISFIED"
SAME_TICK_SECONDS = 0.05  # an evaluation this close to a tick belongs to it


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _quantile(values: Sequence[float], q: float) -> float | None:
    """Linear-interpolated quantile; None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def summarise(values: Sequence[float]) -> dict[str, float | int | None]:
    return {
        "count": len(values),
        "median": _quantile(values, 0.5),
        "p90": _quantile(values, 0.9),
        "max": max(values) if values else None,
    }


@dataclass
class RunReaction:
    """Everything measured in one recorded run."""

    direct_s: list[float] = field(default_factory=list)
    apply_s: list[float] = field(default_factory=list)
    held_wait_s: list[float] = field(default_factory=list)
    held_lapsed: int = 0
    blocked_wait_s: list[float] = field(default_factory=list)
    blocked_never_applied: int = 0
    evaluation_gaps_s: list[float] = field(default_factory=list)
    # Per tick: seconds until the next evaluation, and until the next
    # evaluation at which a profile change would be outside the hold.
    wait_for_evaluation_s: list[float] = field(default_factory=list)
    wait_for_evaluation_and_hold_s: list[float] = field(default_factory=list)


def _winner(candidates: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    eligible = [c for c in candidates if c.get("eligible") and c.get("total_cost") is not None]
    return min(eligible, key=lambda c: c["total_cost"]) if eligible else None


def held_profile(proposal: Mapping[str, Any]) -> str | None:
    """A profile cheaper than the winner that only the minimum hold kept out."""
    candidates = proposal.get("candidates") or []
    winner = _winner(candidates)
    if winner is None:
        return None
    held = [
        c for c in candidates
        if (c.get("hard_constraint_violations") or []) == [HOLD_VIOLATION]
        and c.get("total_cost") is not None
        and c["total_cost"] < winner["total_cost"]
    ]
    return min(held, key=lambda c: c["total_cost"])["profile"] if held else None


def _since(payload: Mapping[str, Any]) -> float:
    value = payload.get("seconds_since_policy_change")
    return math.inf if value is None else float(value)


def analyse_events(events: Iterable[Mapping[str, Any]], hold_seconds: float) -> RunReaction:
    """Measure one run from its recorded events (envelopes, in order)."""
    evaluations: dict[str, Mapping[str, Any]] = {}
    proposals: list[Mapping[str, Any]] = []
    applied: dict[str, Mapping[str, Any]] = {}
    ticks: list[float] = []
    for event in events:
        kind = event.get("type")
        payload = event.get("payload") or {}
        if kind == "metrics.snapshot" and payload.get("elapsed_seconds") is not None:
            ticks.append(float(payload["elapsed_seconds"]))
        elif kind == "policy.evaluating":
            evaluations[event["event_id"]] = event
        elif kind == "policy.proposed":
            proposals.append(event)
        elif kind == "policy.applied":
            read_back = payload.get("read_back") or {}
            if payload.get("status") == "APPLIED" and read_back.get("matches_intent"):
                applied[payload["policy_id"]] = payload

    out = RunReaction()

    def tick_time(proposal: Mapping[str, Any]) -> datetime:
        sources = proposal["payload"].get("source_event_ids") or []
        source = evaluations.get(sources[0]) if sources else None
        return _ts((source or proposal)["timestamp"])

    for proposal in proposals:
        done = applied.get(proposal["payload"]["policy_id"])
        if done is not None:
            out.direct_s.append((_ts(done["completed_at"]) - tick_time(proposal)).total_seconds())
            out.apply_s.append(float(done["apply_duration_ms"]) / 1000.0)

    # Held decisions: consecutive proposals in which the hold alone kept out a
    # cheaper profile. Resolved when the next proposal selects and applies it.
    i = 0
    while i < len(proposals):
        held = held_profile(proposals[i]["payload"])
        if held is None:
            i += 1
            continue
        start = tick_time(proposals[i])
        j = i
        while j + 1 < len(proposals) and held_profile(proposals[j + 1]["payload"]) == held:
            j += 1
        after = proposals[j + 1] if j + 1 < len(proposals) else None
        done = applied.get(after["payload"]["policy_id"]) if after is not None else None
        if after is not None and after["payload"]["profile"] == held and done is not None:
            out.held_wait_s.append((_ts(done["completed_at"]) - start).total_seconds())
        else:
            out.held_lapsed += 1
        i = j + 1

    # Proposals for a change that the Safety Guard rejected.
    i = 0
    while i < len(proposals):
        payload = proposals[i]["payload"]
        rejected = not (payload.get("safety") or {}).get("accepted", True)
        if not rejected or payload["profile"] == "KEEP_CURRENT":
            i += 1
            continue
        start = tick_time(proposals[i])
        j = i
        while j + 1 < len(proposals) and not (
            proposals[j + 1]["payload"].get("safety") or {}
        ).get("accepted", True):
            j += 1
        later = [
            _ts(applied[p["payload"]["policy_id"]]["completed_at"])
            for p in proposals[j + 1:] if p["payload"]["policy_id"] in applied
        ]
        if later:
            out.blocked_wait_s.append((later[0] - start).total_seconds())
        else:
            out.blocked_never_applied += 1
        i = j + 1

    # A warning raised at a recorded tick, acted on at recorded evaluations.
    schedule = sorted(
        (float(e["payload"]["elapsed_seconds"]), _since(e["payload"]))
        for e in evaluations.values()
        if (e.get("payload") or {}).get("elapsed_seconds") is not None
    )
    out.evaluation_gaps_s = [b[0] - a[0] for a, b in zip(schedule, schedule[1:], strict=False)]
    for tick in ticks:
        upcoming = [(at, since) for at, since in schedule if at >= tick - SAME_TICK_SECONDS]
        if not upcoming:
            continue
        out.wait_for_evaluation_s.append(max(0.0, upcoming[0][0] - tick))
        free = next((at for at, since in upcoming if since >= hold_seconds), None)
        if free is not None:
            out.wait_for_evaluation_and_hold_s.append(max(0.0, free - tick))
    return out


def load_events(path: Path) -> tuple[Mapping[str, Any], list[Mapping[str, Any]]]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        records = [json.loads(line) for line in handle]
    header = records[0]
    return header, [r["event"] for r in records if r.get("kind") == "event"]


def select_recordings(directory: Path, since: str, until: str) -> list[Path]:
    """Complete LIVE recordings of the QoS modes made inside [since, until]."""
    chosen: list[Path] = []
    for path in sorted(directory.glob("*.jsonl.gz")):
        if ".privileged" in path.name:
            continue
        try:
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                header = json.loads(handle.readline())
        except (OSError, EOFError, ValueError):
            continue  # still being written, or damaged: not a complete run
        recorded = header.get("recorded_at") or ""
        config = header.get("config") or {}
        if not (since <= recorded <= until) or header.get("data_mode") != "LIVE":
            continue
        if config.get("mode") not in QOS_MODES:
            continue
        _, events = load_events(path)
        if not any(e.get("type") == "experiment.completed" for e in events):
            continue
        chosen.append(path)
    return chosen


def combine(runs: Sequence[RunReaction], hold_seconds: float) -> dict[str, Any]:
    direct = [v for r in runs for v in r.direct_s]
    typical = _quantile(direct, 0.5) or 0.0
    gaps = [v for r in runs for v in r.evaluation_gaps_s]
    no_switch = [typical + v for r in runs for v in r.wait_for_evaluation_s]
    switch = [typical + v for r in runs for v in r.wait_for_evaluation_and_hold_s]
    p90 = _quantile(switch, 0.9)
    return {
        "hold_seconds": hold_seconds,
        "direct_decision_to_applied_s": summarise(direct),
        "kernel_install_and_read_back_s": summarise([v for r in runs for v in r.apply_s]),
        "evaluation_gaps_s": {
            **summarise(gaps),
            "share_longer_than_1_5_s": (
                sum(1 for g in gaps if g > 1.5) / len(gaps) if gaps else None
            ),
        },
        "held_by_minimum_hold": {
            "episodes": sum(len(r.held_wait_s) + r.held_lapsed for r in runs),
            "applied_when_hold_ended": summarise([v for r in runs for v in r.held_wait_s]),
            "preference_lapsed": sum(r.held_lapsed for r in runs),
        },
        "blocked_by_safety_guard": {
            "episodes": sum(len(r.blocked_wait_s) + r.blocked_never_applied for r in runs),
            "until_next_verified_change": summarise([v for r in runs for v in r.blocked_wait_s]),
            "never_applied": sum(r.blocked_never_applied for r in runs),
        },
        "warning_at_a_random_tick": {
            "reaction_without_profile_change_s": summarise(no_switch),
            "reaction_with_profile_change_s": summarise(switch),
        },
        "recommended_min_actionable_lead_seconds": (
            None if p90 is None else math.ceil(p90 * 10) / 10
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--recordings", type=Path, default=Path("recordings"))
    parser.add_argument("--since", required=True, help="UTC ISO time, inclusive.")
    parser.add_argument("--until", required=True, help="UTC ISO time, inclusive.")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()

    hold = Settings().policy_min_hold_seconds
    paths = select_recordings(args.recordings, args.since, args.until)
    if not paths:
        raise SystemExit("No complete LIVE QoS-mode recordings in that window.")
    runs: list[RunReaction] = []
    cells: Counter[str] = Counter()
    for path in paths:
        header, events = load_events(path)
        config = header.get("config") or {}
        cells[f"{config.get('scenario_id')} / {config.get('mode')}"] += 1
        runs.append(analyse_events(events, hold))
    result = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "data_mode": "LIVE",
        "selection": {"since": args.since, "until": args.until, "recordings": len(paths),
                      "by_scenario_and_mode": dict(sorted(cells.items()))},
        **combine(runs, hold),
    }
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "selection"}, indent=2))
    print(f"{len(paths)} recordings -> {args.out}")


if __name__ == "__main__":
    main()
