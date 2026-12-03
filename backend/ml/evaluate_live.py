"""Evaluate the checked-in Model 1 artifact on labelled LIVE laboratory windows.

The artifact is loaded exactly as the API loads it, through ``ModelRegistry``,
and scored beside the deterministic rules on the same real windows. The
result is added to ``ml/reports/model1_evaluation.json`` under ``live_eval``.

Run from ``backend/`` with::

    python -m ml.evaluate_live
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from app.config import _DEFAULT_TRAFFIC_CLASSIFIER_PATH, Settings
from app.models.registry import MODEL_1, ModelRegistry
from app.models.window_features import softmax_with_temperature
from ml.train_model1 import (
    CLASS_NAMES,
    REPORT_PATH,
    classification_metrics,
    load,
    model_metrics,
    rule_predictions,
)

LIVE_DATASET = Path("ml/data/model1_live_eval_v1.csv")


def class_feature_medians(path: Path, split: str, tick: float | None = None) -> dict[str, Any]:
    """Median of the behaviour-defining features per class, for diagnosis."""
    import csv
    import statistics

    rows = [
        r
        for r in csv.DictReader(path.open(encoding="utf-8"))
        if r["split"] == split and (tick is None or float(r["tick_seconds"]) == tick)
    ]
    out: dict[str, Any] = {}
    for label in CLASS_NAMES:
        rs = [r for r in rows if r["label"] == label]
        if not rs:
            continue

        def med(key: str, rs: list[dict[str, str]] = rs) -> float:
            return statistics.median(float(r[key]) for r in rs)

        out[label] = {
            "windows": len(rs),
            "mean_packet_bytes": round(med("mean_packet_bytes"), 1),
            "std_packet_bytes": round(med("std_packet_bytes"), 2),
            "mbps": round(med("bytes_per_second") * 8 / 1e6, 2),
            "active_time_ratio": round(med("active_time_ratio"), 3),
            "is_udp": med("is_udp"),
        }
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate Model 1 on LIVE windows.")
    parser.add_argument("--dataset", type=Path, default=LIVE_DATASET)
    parser.add_argument("--report", type=Path, default=REPORT_PATH)
    parser.add_argument(
        "--key",
        default="live_eval",
        help="Report key to store under, so evaluations on different "
        "laboratory generator versions are kept side by side.",
    )
    args = parser.parse_args()

    registry = ModelRegistry(Settings(traffic_classifier_path=_DEFAULT_TRAFFIC_CLASSIFIER_PATH))
    loaded = registry.traffic_classifier()
    if loaded is None:
        raise SystemExit(registry.status(MODEL_1).detail)

    d = load(args.dataset)["live_eval"]
    probs = softmax_with_temperature(
        loaded.booster.predict(d["X"], raw_score=True), loaded.temperature
    )
    rules = rule_predictions(d["X"])

    by_scenario: dict[str, Any] = {}
    scenarios = sorted({run.split("-")[1] for run in d["runs"]})
    run_scenario = np.asarray([run.split("-")[1] for run in d["runs"]])
    run_mode = np.asarray([run.rsplit("-", 2)[1] for run in d["runs"]])
    for scenario in scenarios:
        mask = run_scenario == scenario
        by_scenario[scenario] = {
            "windows": int(mask.sum()),
            "model_accuracy": round(float((probs[mask].argmax(axis=1) == d["y"][mask]).mean()), 4),
            "rules_accuracy": round(float((rules[mask] == d["y"][mask]).mean()), 4),
        }
    by_mode: dict[str, Any] = {}
    for mode in sorted(set(run_mode.tolist())):
        mask = run_mode == mode
        by_mode[mode] = {
            "windows": int(mask.sum()),
            "model_accuracy": round(float((probs[mask].argmax(axis=1) == d["y"][mask]).mean()), 4),
            "rules_accuracy": round(float((rules[mask] == d["y"][mask]).mean()), 4),
        }

    present = sorted({CLASS_NAMES[i] for i in d["y"].tolist()})
    live = {
        "dataset": {
            "path": str(args.dataset).replace("\\", "/"),
            "sha256": hashlib.sha256(args.dataset.read_bytes()).hexdigest(),
            "runs": len(set(d["runs"])),
            "windows": int(len(d["y"])),
            "classes_present": present,
            "used_for_training": False,
        },
        "model_version": registry.version(MODEL_1.key),
        "model": model_metrics(probs, d["y"]),
        "deterministic_rules": classification_metrics(d["y"], rules),
        "by_scenario": by_scenario,
        "by_controller_mode": by_mode,
        "feature_medians_by_class": {
            "live": class_feature_medians(args.dataset, "live_eval"),
            "simulated_train_1s_tick": class_feature_medians(
                Path("ml/data/model1_sim_v1.csv"), "train", 1.0
            ),
        },
    }

    report = json.loads(args.report.read_text(encoding="utf-8"))
    report[args.key] = live
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    m, r = live["model"]["top1"], live["deterministic_rules"]
    print(f"LIVE: {live['dataset']['windows']} windows from {live['dataset']['runs']} runs")
    print(f"  model  macro-F1 {m['macro_f1']:.4f}  accuracy {m['accuracy']:.4f}")
    print(
        f"  rules  macro-F1 {r['macro_f1']:.4f}  accuracy {r['accuracy']:.4f}"
        f"  unknown {r['unknown_rate']:.4f}"
    )
    for cls in CLASS_NAMES:
        mp, rp = m["per_class"][cls], r["per_class"][cls]
        print(
            f"  {cls:<15} support {mp['support']:>4}"
            f"  model P {mp['precision']:.3f} R {mp['recall']:.3f}"
            f" | rules P {rp['precision']:.3f} R {rp['recall']:.3f}"
        )
    print("  by scenario:", json.dumps(by_scenario))
    print("  by controller mode:", json.dumps(by_mode))
    print("  model confusion (rows true, cols predicted incl. UNKNOWN):")
    for name, row in zip(CLASS_NAMES, m["confusion_matrix"]["counts"], strict=True):
        print(f"    {name:<15} {row}")


if __name__ == "__main__":
    main()
