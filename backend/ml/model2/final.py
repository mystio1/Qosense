"""Model 2: train once, calibrate on validation, test once, save the artifact.

Reads a collection manifest (``ml.model2.collect``). Splits are by collection
batch, chronological: batches 1–3 train, 4 validation, 5 test. Everything that
is chosen — B0's parameters (on train), every alarm threshold and the
calibration (on validation) — is chosen before the test runs are scored, and
the test runs are scored once.

**Acceptance rules, fixed before the test split is read** (``ACCEPTANCE``):

1. Within the false-alarm budget on test (30 per hour), LightGBM catches more
   congestion events than B0, the rule-based early warning; or as many with
   fewer false alarms.
2. LightGBM ranks windows better than B0 on test (higher PR-AUC).
3. Its calibrated probability is better than knowing only the base rate
   (test Brier score below that of always predicting the training prevalence).

Model 2 is saved as ``PASSED_OFFLINE`` only if all three hold. Otherwise the
artifact is still saved for inspection, marked ``FAILED_OFFLINE``, and the
model registry refuses to load it. Passing offline does not make Mode 4
useful: the four-mode laboratory comparison decides that (Round 2 item 6:
drop Model 2 if Mode 4 does not beat Mode 3).

Optionally, ``--unseen`` names a second manifest of runs in scenarios the
model never trained on. They are scored with the frozen threshold and
reported separately; they do not decide acceptance.

    python -m ml.model2.final --manifest ml/data/model2_manifest.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from ml.model2.baseline import B0Params, RunForTuning, tune_b0
from ml.model2.dataset import RunTable, build_run_table, load_run, privileged_rows
from ml.model2.features import FEATURE_NAMES, FEATURE_SPEC_VERSION, feature_spec_key
from ml.model2.labels import LabelSpec
from ml.model2.metrics import brier_score
from ml.model2.train import (
    b0_scorer,
    choose_threshold,
    evaluate,
    fit_logistic,
    train_lightgbm_model,
    windows,
)

RECORDINGS = Path("recordings")
ARTIFACT_DIR = Path("app/models/artifacts/congestion_predictor")
REPORT_JSON = Path("ml/reports/model2_final.json")
REPORT_MD = Path("../docs/MODEL_2_REPORT.md")
REACTION_JSON = Path("evaluation/results/reaction_time.json")
SPLITS = {"train": {1, 2, 3}, "validation": {4}, "test": {5}}
HORIZON_TICKS = 5  # 5 s: the shortest pilot horizon above the measured reaction time
FALSE_ALARM_BUDGET_PER_HOUR = 30.0
SEED = 0
ACCEPTANCE = (
    "more_events_than_B0_within_budget",
    "higher_pr_auc_than_B0",
    "brier_better_than_base_rate",
)


def _split_of(batch: int) -> str | None:
    return next((name for name, batches in SPLITS.items() if batch in batches), None)


def load_tables(
    manifest_path: Path, spec: LabelSpec
) -> tuple[dict[str, Any], dict[str, list[RunTable]]]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    parts: dict[str, list[RunTable]] = {name: [] for name in SPLITS}
    parts["all"] = []
    for run in manifest["runs"]:
        if run["status"] != "COMPLETED" or not run.get("recording"):
            continue
        frames, sidecar = load_run(RECORDINGS, run["recording"])
        table = build_run_table(run["recording"], frames, privileged_rows(sidecar), spec)
        parts["all"].append(table)
        split = _split_of(run["batch"])
        if split:
            parts[split].append(table)
    return manifest, parts


def platt_fit(scores: Sequence[float], labels: Sequence[int]) -> tuple[float, float]:
    """Platt scaling on the logit of the raw score: p = sigmoid(a * logit(s) + b)."""
    from sklearn.linear_model import LogisticRegression

    x = np.asarray([[_logit(s)] for s in scores])
    model = LogisticRegression(C=1e6, max_iter=1000)
    model.fit(x, np.asarray(labels))
    return float(model.coef_[0][0]), float(model.intercept_[0])


def _logit(p: float) -> float:
    p = min(1 - 1e-6, max(1e-6, p))
    return math.log(p / (1 - p))


def calibrated(raw: float, a: float, b: float) -> float:
    return 1.0 / (1.0 + math.exp(-(a * _logit(raw) + b)))


def acceptance(
    lgbm: dict[str, Any], b0: dict[str, Any], base_rate_brier: float | None
) -> dict[str, bool]:
    def within(m: dict[str, Any]) -> bool:
        rate = m.get("false_alarms_per_hour")
        return rate is not None and rate <= FALSE_ALARM_BUDGET_PER_HOUR

    l_recall, b_recall = lgbm.get("event_recall") or 0.0, b0.get("event_recall") or 0.0
    l_rate = lgbm.get("false_alarms_per_hour") or 0.0
    b_rate = b0.get("false_alarms_per_hour") or 0.0
    more_events = within(lgbm) and (
        l_recall > b_recall or (l_recall == b_recall and l_rate < b_rate)
    )
    return {
        "more_events_than_B0_within_budget": bool(more_events),
        "higher_pr_auc_than_B0": (lgbm.get("pr_auc") or 0.0) > (b0.get("pr_auc") or 0.0),
        "brier_better_than_base_rate": (
            base_rate_brier is not None
            and lgbm.get("brier") is not None
            and lgbm["brier"] < base_rate_brier
        ),
    }


def _reaction_lead() -> float | None:
    if not REACTION_JSON.exists():
        return None
    return json.loads(REACTION_JSON.read_text(encoding="utf-8")).get(
        "recommended_min_actionable_lead_seconds"
    )


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def run(manifest_path: Path, unseen_path: Path | None) -> dict[str, Any]:
    spec = LabelSpec()
    manifest, parts = load_tables(manifest_path, spec)
    train, validation, test = parts["train"], parts["validation"], parts["test"]
    if not (train and validation and test):
        raise SystemExit("Need runs in every split (batches 1–5).")
    h = HORIZON_TICKS
    min_lead = _reaction_lead()

    # ---- fit on train -------------------------------------------------------
    x, y = windows(train, h)
    x_val, y_val = windows(validation, h)
    tuned = tune_b0(
        [RunForTuning(t.features, t.episodes) for t in train], h, FALSE_ALARM_BUDGET_PER_HOUR
    )
    # If no B0 setting keeps its own alarm rule within budget on train, B0 is
    # still compared, with its documented defaults; its threshold is chosen on
    # validation like every other model's.
    b0_params = tuned[0] if tuned else B0Params()
    model = train_lightgbm_model(x, y, x_val, y_val, SEED)

    def raw_scorer(features):  # type: ignore[no-untyped-def]
        matrix = np.asarray(
            [[float(f.get(n, math.nan)) for n in FEATURE_NAMES] for f in features], dtype=float
        )
        return model.predict_proba(matrix)[:, 1].tolist()

    # ---- calibrate on validation ---------------------------------------------
    val_scores = [s for t in validation for s in raw_scorer(t.features)]
    val_labels_all: list[int] = []
    val_scores_labelled: list[float] = []
    for t in validation:
        scores = raw_scorer(t.features)
        for w in t.labels[h]:
            if w.y is not None:
                val_scores_labelled.append(scores[w.tick])
                val_labels_all.append(w.y)
    a, b = platt_fit(val_scores_labelled, val_labels_all)
    del val_scores

    def lgbm_scorer(features):  # type: ignore[no-untyped-def]
        return [calibrated(s, a, b) for s in raw_scorer(features)]

    scorers = {
        "B0_rules": b0_scorer(b0_params),
        "B1_logistic": fit_logistic(x, y, SEED),
        "LightGBM": lgbm_scorer,
    }

    # ---- every threshold on validation, then test once -----------------------
    thresholds: dict[str, float | None] = {}
    results: dict[str, dict[str, Any]] = {}
    for name, scorer in scorers.items():
        val = {t.run_id: scorer(t.features) for t in validation}
        thresholds[name] = choose_threshold(validation, val, h, FALSE_ALARM_BUDGET_PER_HOUR)
        results[name] = evaluate(
            test, scorer, h, thresholds[name], min_actionable_lead_seconds=min_lead
        )

    train_prevalence = float(y.mean()) if len(y) else None
    test_labels = [w.y for t in test for w in t.labels[h] if w.y is not None]
    base_rate_brier = (
        brier_score([train_prevalence] * len(test_labels), test_labels)
        if train_prevalence is not None else None
    )
    verdicts = acceptance(results["LightGBM"], results["B0_rules"], base_rate_brier)
    # No threshold within budget on validation means Model 2 would never alarm.
    passed = all(verdicts.values()) and thresholds["LightGBM"] is not None

    unseen: dict[str, Any] | None = None
    if unseen_path is not None:
        _, unseen_parts = load_tables(unseen_path, spec)
        unseen_tables = unseen_parts["all"]
        unseen = {
            "runs": len(unseen_tables),
            "onsets": sum(len(t.episodes) for t in unseen_tables),
            "models": {
                name: evaluate(unseen_tables, scorer, h, thresholds[name],
                               min_actionable_lead_seconds=min_lead)
                for name, scorer in scorers.items()
            },
        }

    # ---- save ---------------------------------------------------------------
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    model_path = ARTIFACT_DIR / "model.txt"
    model.booster_.save_model(str(model_path))
    version = f"m2-{datetime.now(UTC):%Y%m%d}-{_sha(model_path)[:8]}"
    meta = {
        "model_name": "congestion_predictor",
        "model_version": version,
        "format": "lightgbm-text",
        "status": "PASSED_OFFLINE" if passed else "FAILED_OFFLINE",
        "features": FEATURE_NAMES,
        "feature_spec_version": FEATURE_SPEC_VERSION,
        "feature_spec_key": feature_spec_key(),
        "label_spec": {**spec.__dict__, "key": spec.key()},
        "horizon_ticks": h,
        "horizon_seconds": float(h),
        "calibration": {"method": "platt", "a": a, "b": b},
        "alarm_threshold": thresholds["LightGBM"],
        "false_alarm_budget_per_hour": FALSE_ALARM_BUDGET_PER_HOUR,
        "trained_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "manifest": str(manifest_path),
        "manifest_sha": _sha(manifest_path),
        "controller_code": manifest.get("controller_code"),
        "acceptance": verdicts,
    }
    (ARTIFACT_DIR / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    def count(tables: list[RunTable]) -> dict[str, Any]:
        labels = [w.y for t in tables for w in t.labels[h] if w.y is not None]
        return {
            "runs": len(tables),
            "onsets": sum(len(t.episodes) for t in tables),
            "windows": len(labels),
            "positive_share": round(sum(labels) / len(labels), 4) if labels else None,
        }

    report = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "data_mode": "LIVE",
        "status": meta["status"],
        "model_version": version,
        "horizon_seconds": float(h),
        "min_actionable_lead_seconds": min_lead,
        "false_alarm_budget_per_hour": FALSE_ALARM_BUDGET_PER_HOUR,
        "splits": {name: count(parts[name]) for name in SPLITS},
        "b0_params": b0_params.__dict__,
        "b0_tuned_within_budget": tuned is not None,
        "calibration": meta["calibration"],
        "thresholds": thresholds,
        "test": results,
        "base_rate_brier": base_rate_brier,
        "acceptance": verdicts,
        "unseen": unseen,
    }
    REPORT_JSON.parent.mkdir(parents=True, exist_ok=True)
    REPORT_JSON.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    return report


def _f(value: Any, digits: int = 3) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}" if isinstance(value, float) else str(value)


MODEL_LABELS = {
    "B0_rules": "B0, rule-based early warning",
    "B1_logistic": "B1, logistic regression",
    "LightGBM": "Model 2, LightGBM (calibrated)",
}


def _model_table(models: dict[str, dict[str, Any]]) -> list[str]:
    lines = [
        "| Model | PR-AUC | Events caught | False alarms per hour | Precision | "
        "Lead time, median (s) | Early enough to act | Brier score |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, m in models.items():
        caught = (
            f"{_f(m.get('event_recall'), 2)} of {m.get('events')}"
            if m.get("threshold") is not None else "no threshold within budget"
        )
        lines.append(
            f"| {MODEL_LABELS.get(name, name)} | {_f(m.get('pr_auc'))} | {caught} | "
            f"{_f(m.get('false_alarms_per_hour'), 1)} | {_f(m.get('event_precision'), 2)} | "
            f"{_f(m.get('lead_time_median_s'), 1)} | {_f(m.get('actionable_share'), 2)} | "
            f"{_f(m.get('brier'))} |"
        )
    return lines


def write_markdown(report: dict[str, Any]) -> None:
    passed = report["status"] == "PASSED_OFFLINE"
    s = report["splits"]
    lines = [
        "# Model 2: congestion warning, final offline result",
        "",
        f"Generated by `backend/ml/model2/final.py` on {report['generated_at']}. Do not edit by "
        "hand. Data: real laboratory runs (`LIVE`), an emulated broadband link, not a real "
        "Internet service provider connection.",
        "",
        f"**Result: {'passed' if passed else 'did not pass'} its offline acceptance tests "
        f"(`{report['status']}`).** "
        + (
            "The model is saved and the controller may load it for Mode 4. Whether Mode 4 "
            "helps is decided by the four-mode laboratory comparison in `docs/RESULTS.md`."
            if passed else
            "The controller refuses to load it, so Mode 4 stays unavailable."
        ),
        "",
        "## What it predicts",
        "",
        f"Whether a congestion event starts within the next {report['horizon_seconds']:.0f} s, "
        "from what the gateway itself can measure (its probe, counters, queues and capacity "
        "estimate). The horizon is the shortest candidate above the controller's measured "
        f"reaction time ({_f(report['min_actionable_lead_seconds'], 1)} s; "
        "`docs/proposals/CONTROLLER_TIMING.md`). An event is defined in `ml/model2/labels.py`: "
        "added delay over 30 ms with a busy link or a filling queue, for 3 seconds, counted "
        "once per episode.",
        "",
        "## Data",
        "",
        "| Split | Runs | Congestion onsets | Labelled windows | Share positive |",
        "|---|---:|---:|---:|---:|",
        *[
            f"| {name} | {v['runs']} | {v['onsets']} | {v['windows']} | "
            f"{_f(v['positive_share'], 3)} |"
            for name, v in s.items()
        ],
        "",
        "Splits are by collection batch, in time order, so no run or seed is in two splits. "
        "B0's settings were tuned on training runs; every alarm threshold and the calibration "
        "were chosen on validation runs; the test runs were scored once.",
        "",
        "## Test result",
        "",
        f"False-alarm budget: {report['false_alarm_budget_per_hour']:.0f} per hour. ",
        "",
        *_model_table(report["test"]),
        "",
        "## Acceptance tests (fixed before the test runs were scored)",
        "",
        "| Test | Result |",
        "|---|---|",
        f"| Catches more events than B0 within the false-alarm budget | "
        f"{'Pass' if report['acceptance']['more_events_than_B0_within_budget'] else 'Fail'} |",
        f"| Higher PR-AUC than B0 | "
        f"{'Pass' if report['acceptance']['higher_pr_auc_than_B0'] else 'Fail'} |",
        f"| Calibrated Brier score below the base rate's "
        f"({_f(report['base_rate_brier'])}) | "
        f"{'Pass' if report['acceptance']['brier_better_than_base_rate'] else 'Fail'} |",
        "",
    ]
    unseen = report.get("unseen")
    if unseen:
        lines += [
            "## Scenarios it never trained on",
            "",
            f"{unseen['runs']} runs of the three case-study scenarios ({unseen['onsets']} "
            "onsets), with every threshold frozen. Reported, not used for acceptance.",
            "",
            *_model_table(unseen["models"]),
            "",
        ]
    lines += [
        "## Limits",
        "",
        "- One laboratory, emulated links, one traffic generator. These are not results on "
        "real homes.",
        "- Model 2 is used only in Mode 4 and only on `LIVE` data: it was trained on the "
        "laboratory, and the simulator's physics differ.",
        "- An alarm can only make the controller consider protecting calls earlier; the "
        "Safety Guard checks the alarm is current and limits early switches to "
        "a fixed number per minute.",
        "",
    ]
    REPORT_MD.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, default=Path("ml/data/model2_manifest.json"))
    parser.add_argument("--unseen", type=Path, default=None)
    args = parser.parse_args()
    report = run(args.manifest, args.unseen)
    write_markdown(report)
    print(json.dumps({k: report[k] for k in ("status", "splits", "acceptance")}, indent=2))


if __name__ == "__main__":
    main()
