"""Pilot report for Model 2: is the data adequate, and does the pipeline work?

Reads the pilot manifest (``ml.model2.collect``), builds every run's table
from its recording and privileged sidecar, and reports:

* the adequacy measures the Round 2 recommendation asks for before any full
  collection (section 5.4): independent onsets per split, positive share per
  horizon, runs without any onset, and coverage of every design factor;
* a first B0 / B1 / LightGBM comparison on the pilot split, with the share
  of detected events warned early enough for the controller to act, using the
  reaction time measured by ``evaluation.reaction_time`` when it is present.

The comparison is **not a Model 2 result**. A pilot of about thirty runs
exists to size the full collection and to freeze the label specification;
its numbers have wide uncertainty and must not be quoted as performance.

    python -m ml.model2.pilot_report
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ml.model2.baseline import B0Params
from ml.model2.collect import MANIFEST
from ml.model2.dataset import RunTable, build_run_table, load_run, privileged_rows
from ml.model2.labels import LabelSpec
from ml.model2.train import compare_models

RECORDINGS = Path("recordings")
REPORT_JSON = Path("ml/reports/model2_pilot.json")
REPORT_MD = Path("../docs/MODEL_2_PILOT.md")
REACTION_JSON = Path("evaluation/results/reaction_time.json")
SPLITS = {"train": {1, 2, 3}, "validation": {4}, "test": {5}}
FALSE_ALARM_BUDGET_PER_HOUR = 30.0
FACTORS = {
    "scenario": lambda r: r["scenario_id"],
    "mode": lambda r: r["mode"],
    "download_mbps": lambda r: r["parameters"]["bottleneck_download_mbps"],
    "base_rtt_ms": lambda r: r["parameters"]["base_rtt_ms"],
    "buffer_packets": lambda r: r["parameters"]["queue_limit_packets"],
}


def _split_of(batch: int) -> str | None:
    return next((name for name, batches in SPLITS.items() if batch in batches), None)


def build(spec: LabelSpec) -> tuple[list[dict[str, Any]], dict[str, RunTable]]:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    runs = [r for r in manifest["runs"] if r["status"] == "COMPLETED" and r["recording"]]
    tables: dict[str, RunTable] = {}
    for run in runs:
        frames, sidecar = load_run(RECORDINGS, run["recording"])
        tables[run["recording"]] = build_run_table(
            run["recording"], frames, privileged_rows(sidecar), spec
        )
    return runs, tables


def adequacy(runs: list[dict[str, Any]], tables: dict[str, RunTable],
             spec: LabelSpec) -> dict[str, Any]:
    by_split: dict[str, dict[str, Any]] = {}
    for name in SPLITS:
        members = [r for r in runs if _split_of(r["batch"]) == name]
        onsets = sum(len(tables[r["recording"]].episodes) for r in members)
        prevalence = {}
        for horizon in spec.horizon_ticks:
            labels = [w.y for r in members for w in tables[r["recording"]].labels[horizon]
                      if w.y is not None]
            prevalence[str(horizon)] = {
                "windows": len(labels),
                "positive_share": round(sum(labels) / len(labels), 4) if labels else None,
            }
        by_split[name] = {
            "runs": len(members),
            "independent_onsets": onsets,
            "runs_without_onset": sum(
                1 for r in members if not tables[r["recording"]].episodes
            ),
            "by_horizon": prevalence,
        }
    coverage: dict[str, dict[str, dict[str, int]]] = {}
    for factor, key in FACTORS.items():
        cells: dict[str, dict[str, int]] = defaultdict(lambda: {"runs": 0, "onsets": 0})
        for run in runs:
            cell = cells[str(key(run))]
            cell["runs"] += 1
            cell["onsets"] += len(tables[run["recording"]].episodes)
        coverage[factor] = dict(cells)
    return {"by_split": by_split, "coverage": coverage}


ONSETS_WANTED = {"train": 100, "validation": 30, "test": 30}


def size_collection(runs: list[dict[str, Any]], tables: dict[str, RunTable]) -> dict[str, Any]:
    """How many runs the full collection needs at the pilot's onset rate."""
    onsets = sum(len(tables[r["recording"]].episodes) for r in runs)
    per_run = onsets / len(runs) if runs else 0.0
    times = sorted(datetime.fromisoformat(r["finished_at"]) for r in runs)
    minutes = (
        (times[-1] - times[0]).total_seconds() / 60.0 / (len(times) - 1)
        if len(times) > 1 else 0.0
    )
    shares = {"train": 0.6, "validation": 0.2, "test": 0.2}  # as the pilot's 18/6/6
    runs_needed = (
        max(
            math.ceil(round(ONSETS_WANTED[split] / per_run / share, 6))
            for split, share in shares.items()
        )
        if per_run else None
    )
    return {
        "onsets": onsets, "onsets_per_run": per_run, "minutes_per_run": minutes,
        "split_shares": shares,
        "runs_needed": runs_needed,
        "lab_hours_needed": None if runs_needed is None else runs_needed * minutes / 60.0,
    }


def measured_reaction(path: Path = REACTION_JSON) -> dict[str, Any] | None:
    """The controller reaction time measured in the laboratory, if it has been.

    A warning is actionable only if it comes at least this long before the
    onset: the 90th percentile of the time from a warning at a random moment
    to a verified profile change (``python -m evaluation.reaction_time``).
    """
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    lead = data.get("recommended_min_actionable_lead_seconds")
    if lead is None:
        return None
    return {
        "min_actionable_lead_seconds": float(lead),
        "source": path.as_posix(),
        "measured_at": data.get("generated_at"),
        "selection": data.get("selection"),
    }


def comparison(runs: list[dict[str, Any]], tables: dict[str, RunTable],
               horizon: int, min_lead: float | None = None) -> dict[str, Any] | None:
    parts = {name: [tables[r["recording"]] for r in runs if _split_of(r["batch"]) == name]
             for name in SPLITS}
    if not all(parts.values()):
        return None
    positives = sum(
        1 for t in parts["train"] for w in t.labels[horizon] if w.y == 1
    )
    if positives < 5:
        return None
    return compare_models(
        parts["train"], parts["validation"], parts["test"], horizon=horizon,
        max_false_alarms_per_hour=FALSE_ALARM_BUDGET_PER_HOUR, b0=B0Params(),
        min_actionable_lead_seconds=min_lead,
    )


def _fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}" if isinstance(value, float) else str(value)


def main() -> None:
    spec = LabelSpec()
    runs, tables = build(spec)
    reaction = measured_reaction()
    min_lead = reaction["min_actionable_lead_seconds"] if reaction else None
    report: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "status": "PILOT: sizes the full collection; not a Model 2 result",
        "label_spec": {**spec.__dict__, "key": spec.key()},
        "valid_runs": len(runs),
        "invalid_runs": sum(
            1 for r in json.loads(MANIFEST.read_text(encoding="utf-8"))["runs"]
            if r["status"] != "COMPLETED"
        ),
        "adequacy": adequacy(runs, tables, spec),
        "sizing": size_collection(runs, tables),
        "reaction_time": reaction,
        "comparison": {
            str(h): comparison(runs, tables, h, min_lead) for h in spec.horizon_ticks
        },
        "not_yet_measured": [
            *(
                [] if reaction else [
                    "controller reaction time: run `python -m evaluation.reaction_time` "
                    "first; until then the actionable share is not reported"
                ]
            ),
            "confidence intervals: too few runs",
        ],
    }
    REPORT_JSON.parent.mkdir(parents=True, exist_ok=True)
    REPORT_JSON.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")

    split = report["adequacy"]["by_split"]
    lines = [
        "# Model 2 pilot",
        "",
        "Generated by `backend/ml/model2/pilot_report.py` from the pilot manifest and its "
        f"recordings ({report['generated_at']}). **This is a pilot. It sizes the full data "
        "collection and checks the pipeline end to end. Its model numbers come from about "
        "thirty runs and are not a Model 2 result; they must not be quoted as performance.**",
        "",
        f"Valid laboratory runs: {len(runs)}; runs set aside for laboratory faults: "
        f"{report['invalid_runs']}. Label specification `{spec.key()}`: added delay ≥ "
        f"{spec.delay_threshold_ms:g} ms with saturation evidence, persistence "
        f"{spec.persistence_ticks} ticks, refractory {spec.refractory_ticks} ticks.",
        "",
        "## Is there enough data?",
        "",
        "| Split | Runs | Independent onsets | Runs without an onset | "
        + " | ".join(f"Positive share, H = {h} s" for h in spec.horizon_ticks) + " |",
        "|---|---:|---:|---:|" + "---:|" * len(spec.horizon_ticks),
    ]
    for name, row in split.items():
        shares = [
            _fmt(row["by_horizon"][str(h)]["positive_share"]) for h in spec.horizon_ticks
        ]
        lines.append(
            f"| {name} | {row['runs']} | {row['independent_onsets']} | "
            f"{row['runs_without_onset']} | " + " | ".join(shares) + " |"
        )
    sizing = report["sizing"]
    lines += [
        "",
        "The recommendation's proposed bar for the full collection (to be agreed by the "
        "team) is at least 100 onsets for training and 30 each for validation and test, "
        "with a positive share between 3% and 30%.",
        "",
        f"**Sizing.** The pilot produced {sizing['onsets_per_run']:.2f} independent onsets per "
        f"run. At that rate the bar needs about {sizing['runs_needed']} runs, about "
        f"{sizing['lab_hours_needed']:.1f} laboratory hours at "
        f"{sizing['minutes_per_run']:.1f} minutes per run, unless the design is changed "
        "to produce more onsets per run.",
        "",
        "### Coverage of the design",
        "",
    ]
    for factor, cells in report["adequacy"]["coverage"].items():
        cells_text = ", ".join(
            f"{level}: {c['runs']} runs / {c['onsets']} onsets"
            for level, c in sorted(cells.items(), key=lambda kv: str(kv[0]))
        )
        lines.append(f"- **{factor}**: {cells_text}")
    lines += [
        "", "## First comparison (pilot only)", "",
        f"Thresholds are chosen on the validation runs only: the highest event recall "
        f"with at most {FALSE_ALARM_BUDGET_PER_HOUR:g} false alarms per hour. A dash in "
        "the event columns means no threshold met that budget on validation, so no "
        "operating point was chosen. With six validation runs (about 12 minutes), one "
        "false alarm already counts as about 5 per hour. PR-AUC (area under the "
        "precision-recall curve) needs no threshold; compare it with the prevalence, "
        "which is what a random score would get.",
        "",
    ]
    if reaction:
        lines += [
            f"**Actionable share** is the share of detected events warned at least "
            f"{min_lead:g} s before the onset. That is the controller's measured reaction "
            "time: the 90th percentile of the time from a warning at a random moment to a "
            "verified profile change in the laboratory (`evaluation/reaction_time.py`, "
            f"measured {reaction['measured_at']}; see `docs/RESULTS.md`). A warning can "
            f"come at most H seconds early, so at H below {min_lead:g} s no warning is "
            "actionable.",
            "",
        ]
    for horizon, models in report["comparison"].items():
        if models is None:
            lines.append(f"- H = {horizon} s: not enough positive windows to train.")
            continue
        lines += [
            f"### H = {horizon} s",
            "",
            "| Model | PR-AUC | Prevalence | Event recall | Event precision | "
            "False alarms / h | Lead time median (s) | Actionable share |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for model, m in models.items():
            lines.append(
                f"| {model} | {_fmt(m['pr_auc'])} | {_fmt(m['prevalence'])} | "
                f"{_fmt(m.get('event_recall'))} | {_fmt(m.get('event_precision'))} | "
                f"{_fmt(m.get('false_alarms_per_hour'), 1)} | "
                f"{_fmt(m.get('lead_time_median_s'), 1)} | "
                f"{_fmt(m.get('actionable_share'))} |"
            )
        lines.append("")
    lines += [
        "## Not measured yet",
        "",
        *[f"- {item}" for item in report["not_yet_measured"]],
        "",
    ]
    REPORT_MD.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print(f"Wrote {REPORT_JSON} and {REPORT_MD}")
    print(json.dumps(Counter(r["scenario_id"] for r in runs)))


if __name__ == "__main__":
    main()
