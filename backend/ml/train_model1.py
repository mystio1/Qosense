"""Train, calibrate and evaluate Model 1, and write its versioned artifact.

Pipeline
--------
1. Load the labelled windows written by ``ml.sim_dataset``. Splits are by run.
2. Select hyperparameters on the ``validation`` split by macro-F1, with early
   stopping on validation multiclass log loss. ``test`` and
   ``test_unseen_link`` are not touched until step 5.
3. Fit a single temperature on the ``calibration`` split by minimising the
   negative log likelihood. Temperature scaling changes confidence, never the
   ranking of classes.
4. Report calibration quality on ``validation``, which the temperature never
   saw, before and after scaling.
5. Evaluate on ``test`` (same link range as training, unseen runs) and on
   ``test_unseen_link`` (bottleneck rates and round-trip times entirely outside
   the training range). For each, run the deterministic rule baseline on the
   *same windows*, so the model and the Mode 2 rules are compared like for
   like.
6. Ablation: retrain without ``is_udp`` to measure what the protocol bit
   contributes, as ``docs/ML_SPEC.md`` requires before relying on it.
7. Write the LightGBM model as plain text (not a pickle, so loading it cannot
   execute code), ``meta.json`` and a full JSON evaluation report.

Run from ``backend/`` with::

    python -m ml.train_model1
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np
import sklearn
from scipy.optimize import minimize_scalar
from sklearn.metrics import confusion_matrix, f1_score, precision_recall_fscore_support

from app.control.classifier import MODEL_CONFIDENCE_THRESHOLD, classify_with_rules
from app.domain.enums import Direction, Protocol
from app.domain.metrics import FlowFeatures, FlowFeatureWindow
from app.models.window_features import (
    FEATURE_NAMES,
    MODEL_CLASSES,
    MODEL_FEATURES_VERSION,
    softmax_with_temperature,
)
from ml.sim_dataset import GENERATOR_VERSION

DATASET = Path("ml/data/model1_sim_v1.csv")
ARTIFACT_DIR = Path("app/models/artifacts/traffic_classifier_window")
REPORT_PATH = Path("ml/reports/model1_evaluation.json")

SEED = 7
CLASS_NAMES = [c.value for c in MODEL_CLASSES]
CLASS_INDEX = {name: i for i, name in enumerate(CLASS_NAMES)}

PARAM_GRID: list[dict[str, Any]] = [
    {"num_leaves": nl, "min_child_samples": mcs, "feature_fraction": ff}
    for nl in (15, 31, 63)
    for mcs in (20, 80)
    for ff in (0.8, 1.0)
]
BASE_PARAMS: dict[str, Any] = {
    "objective": "multiclass",
    "num_class": len(MODEL_CLASSES),
    "learning_rate": 0.05,
    "lambda_l2": 1.0,
    "bagging_fraction": 1.0,
    "verbosity": -1,
    "seed": SEED,
    "deterministic": True,
    "force_row_wise": True,
    "num_threads": 1,
}
MAX_ROUNDS = 1500
EARLY_STOPPING_ROUNDS = 50


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------


def load(path: Path) -> dict[str, dict[str, Any]]:
    """Rows grouped by split, as feature matrix, label vector and metadata."""
    grouped: dict[str, list[dict[str, str]]] = {}
    with path.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            grouped.setdefault(row["split"], []).append(row)

    out: dict[str, dict[str, Any]] = {}
    for split, rows in grouped.items():
        out[split] = {
            "X": np.asarray([[float(r[f]) for f in FEATURE_NAMES] for r in rows], dtype=np.float64),
            "y": np.asarray([CLASS_INDEX[r["label"]] for r in rows], dtype=np.int64),
            "runs": [r["run_id"] for r in rows],
            "tick": np.asarray([float(r["tick_seconds"]) for r in rows]),
            "shaped": np.asarray([r["shaping_active"] == "1" for r in rows]),
        }
    return out


def _window_from_row(x: np.ndarray) -> FlowFeatureWindow:
    """Rebuild a feature window so the rule baseline sees what it sees live.

    The rules read packet size, packet and byte rate, inter-arrival spread,
    activity ratio and protocol. The per-window totals and duration are not
    stored in the dataset and are not read by any rule; they are filled with
    zero here only to satisfy the schema.
    """
    v = dict(zip(FEATURE_NAMES, x.tolist(), strict=True))
    return FlowFeatureWindow(
        experiment_id="eval",
        flow_id="eval",
        device_id="eval",
        observed_at=datetime.now(UTC),
        window_ms=2000,
        direction=Direction.UPLOAD if v["is_upload"] >= 0.5 else Direction.DOWNLOAD,
        protocol=Protocol.UDP if v["is_udp"] >= 0.5 else Protocol.TCP,
        features=FlowFeatures(
            mean_packet_bytes=v["mean_packet_bytes"],
            std_packet_bytes=v["std_packet_bytes"],
            min_packet_bytes=v["min_packet_bytes"],
            max_packet_bytes=v["max_packet_bytes"],
            mean_interarrival_ms=v["mean_interarrival_ms"],
            std_interarrival_ms=v["std_interarrival_ms"],
            packets_per_second=v["packets_per_second"],
            bytes_per_second=v["bytes_per_second"],
            flow_duration_ms=0.0,
            up_bytes=0,
            down_bytes=0,
            up_packets=0,
            down_packets=0,
            burst_count=int(v["burst_count"]),
            active_time_ratio=min(1.0, max(0.0, v["active_time_ratio"])),
        ),
    )


def rule_predictions(X: np.ndarray) -> np.ndarray:
    """Rule baseline output as class indices; -1 where the rules say UNKNOWN."""
    preds = []
    for x in X:
        cls, _ = classify_with_rules(_window_from_row(x))
        preds.append(CLASS_INDEX.get(cls.value, -1))
    return np.asarray(preds, dtype=np.int64)


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def expected_calibration_error(probs: np.ndarray, y: np.ndarray, bins: int = 15) -> float:
    """Top-label ECE with equal-width confidence bins."""
    confidence = probs.max(axis=1)
    correct = (probs.argmax(axis=1) == y).astype(np.float64)
    edges = np.linspace(0.0, 1.0, bins + 1)
    ece = 0.0
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        mask = (confidence > lo) & (confidence <= hi)
        if mask.any():
            ece += mask.mean() * abs(correct[mask].mean() - confidence[mask].mean())
    return float(ece)


def nll(probs: np.ndarray, y: np.ndarray) -> float:
    return float(-np.mean(np.log(np.clip(probs[np.arange(len(y)), y], 1e-12, 1.0))))


def classification_metrics(y: np.ndarray, pred: np.ndarray) -> dict[str, Any]:
    """Metrics where a prediction of -1 (UNKNOWN) counts as wrong for every class."""
    labels = list(range(len(MODEL_CLASSES)))
    precision, recall, f1, support = precision_recall_fscore_support(
        y, pred, labels=labels, zero_division=0
    )
    cm_labels = [*labels, -1]
    cm = confusion_matrix(y, pred, labels=cm_labels)
    return {
        "windows": int(len(y)),
        "accuracy": round(float((pred == y).mean()), 4),
        "macro_f1": round(
            float(f1_score(y, pred, labels=labels, average="macro", zero_division=0)), 4
        ),
        "unknown_rate": round(float((pred == -1).mean()), 4),
        "per_class": {
            CLASS_NAMES[i]: {
                "precision": round(float(precision[i]), 4),
                "recall": round(float(recall[i]), 4),
                "f1": round(float(f1[i]), 4),
                "support": int(support[i]),
            }
            for i in labels
        },
        "confusion_matrix": {
            "rows_true": CLASS_NAMES,
            "columns_predicted": [*CLASS_NAMES, "UNKNOWN"],
            "counts": cm[: len(labels)].tolist(),
        },
    }


def model_metrics(probs: np.ndarray, y: np.ndarray) -> dict[str, Any]:
    top1 = probs.argmax(axis=1)
    confidence = probs.max(axis=1)
    accepted = confidence >= MODEL_CONFIDENCE_THRESHOLD
    thresholded = np.where(accepted, top1, -1)
    return {
        "top1": classification_metrics(y, top1),
        "with_confidence_threshold": {
            "threshold": MODEL_CONFIDENCE_THRESHOLD,
            **classification_metrics(y, thresholded),
            "accuracy_on_accepted": (
                round(float((top1[accepted] == y[accepted]).mean()), 4) if accepted.any() else None
            ),
        },
        "ece": round(expected_calibration_error(probs, y), 4),
        "nll": round(nll(probs, y), 4),
    }


# ---------------------------------------------------------------------------
# Training
# ---------------------------------------------------------------------------


def train_one(
    params: dict[str, Any], train: dict[str, Any], valid: dict[str, Any], features: list[int]
) -> lgb.Booster:
    dtrain = lgb.Dataset(train["X"][:, features], label=train["y"], free_raw_data=False)
    dvalid = lgb.Dataset(valid["X"][:, features], label=valid["y"], reference=dtrain)
    return lgb.train(
        {**BASE_PARAMS, **params},
        dtrain,
        num_boost_round=MAX_ROUNDS,
        valid_sets=[dvalid],
        callbacks=[lgb.early_stopping(EARLY_STOPPING_ROUNDS, verbose=False)],
    )


def raw_scores(booster: lgb.Booster, X: np.ndarray) -> np.ndarray:
    return np.asarray(booster.predict(X, raw_score=True, num_iteration=booster.best_iteration))


def select(
    train: dict[str, Any], valid: dict[str, Any], features: list[int]
) -> tuple[lgb.Booster, dict[str, Any], list[dict[str, Any]]]:
    search: list[dict[str, Any]] = []
    best: tuple[float, lgb.Booster, dict[str, Any]] | None = None
    for params in PARAM_GRID:
        booster = train_one(params, train, valid, features)
        pred = raw_scores(booster, valid["X"][:, features]).argmax(axis=1)
        score = float(f1_score(valid["y"], pred, average="macro"))
        search.append(
            {**params, "trees": booster.best_iteration, "validation_macro_f1": round(score, 4)}
        )
        if best is None or score > best[0]:
            best = (score, booster, params)
    assert best is not None
    return best[1], best[2], search


def fit_temperature(scores: np.ndarray, y: np.ndarray) -> float:
    result = minimize_scalar(
        lambda t: nll(softmax_with_temperature(scores, t), y),
        bounds=(0.05, 20.0),
        method="bounded",
    )
    return float(result.x)


def single_row_latency_us(
    booster: lgb.Booster, X: np.ndarray, temperature: float
) -> dict[str, float]:
    """Wall time for one window, the unit the controller classifies."""
    samples = []
    for i in range(1000):
        row = X[i % len(X)].reshape(1, -1)
        started = time.perf_counter()
        softmax_with_temperature(raw_scores(booster, row), temperature)
        samples.append((time.perf_counter() - started) * 1e6)
    samples.sort()
    return {
        "median_us": round(statistics.median(samples), 1),
        "p95_us": round(samples[int(0.95 * len(samples))], 1),
        "machine": platform.processor() or platform.machine(),
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description="Train and evaluate Model 1.")
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--artifact-dir", type=Path, default=ARTIFACT_DIR)
    parser.add_argument("--report", type=Path, default=REPORT_PATH)
    parser.add_argument(
        "--real-dataset",
        type=Path,
        default=None,
        help="Windows of real recorded traffic from ml.real_dataset, merged into the "
        "train, validation and calibration splits; its test_real split is held out.",
    )
    args = parser.parse_args()

    digest = hashlib.sha256(args.dataset.read_bytes())
    data = load(args.dataset)
    real_windows: dict[str, int] = {}
    if args.real_dataset is not None:
        digest.update(args.real_dataset.read_bytes())
        real = load(args.real_dataset)
        real_windows = {split: int(len(d["y"])) for split, d in real.items()}
        for split, d in real.items():
            if split not in data:
                data[split] = d
                continue
            base = data[split]
            data[split] = {
                "X": np.vstack([base["X"], d["X"]]),
                "y": np.concatenate([base["y"], d["y"]]),
                "runs": base["runs"] + d["runs"],
                "tick": np.concatenate([base["tick"], d["tick"]]),
                "shaped": np.concatenate([base["shaped"], d["shaped"]]),
            }
    dataset_sha = digest.hexdigest()

    # The model being replaced, scored on the held-out real recordings before
    # it is overwritten, so old and new are compared on the same windows.
    previous_on_real: dict[str, Any] | None = None
    previous_path = args.artifact_dir / "model.txt"
    if "test_real" in data and previous_path.is_file():
        previous_meta = json.loads((args.artifact_dir / "meta.json").read_text(encoding="utf-8"))
        previous = lgb.Booster(model_file=str(previous_path))
        t_prev = float(previous_meta.get("calibration", {}).get("temperature", 1.0))
        prev_probs = softmax_with_temperature(raw_scores(previous, data["test_real"]["X"]), t_prev)
        previous_on_real = {
            "model_version": previous_meta.get("model_version"),
            "model": model_metrics(prev_probs, data["test_real"]["y"]),
        }
    all_features = list(range(len(FEATURE_NAMES)))

    print("Selecting hyperparameters on the validation split...")
    booster, chosen, search = select(data["train"], data["validation"], all_features)
    print(f"  chosen {chosen}, {booster.best_iteration} trees")

    print("Fitting temperature on the calibration split...")
    temperature = fit_temperature(
        raw_scores(booster, data["calibration"]["X"]), data["calibration"]["y"]
    )
    print(f"  temperature {temperature:.4f}")

    # Keep the fitted temperature only if it improves held-out calibration. A
    # calibration step that makes held-out probabilities worse is not shipped.
    v_scores = raw_scores(booster, data["validation"]["X"])
    v_y = data["validation"]["y"]
    fitted = temperature
    before = {
        "ece": expected_calibration_error(softmax_with_temperature(v_scores, 1.0), v_y),
        "nll": nll(softmax_with_temperature(v_scores, 1.0), v_y),
    }
    after = {
        "ece": expected_calibration_error(softmax_with_temperature(v_scores, fitted), v_y),
        "nll": nll(softmax_with_temperature(v_scores, fitted), v_y),
    }
    improved = after["nll"] < before["nll"] and after["ece"] <= before["ece"]
    temperature = fitted if improved else 1.0
    calibration_report = {
        "method": "temperature" if improved else "none (identity retained)",
        "temperature": round(temperature, 6),
        "fitted_temperature": round(fitted, 6),
        "fitted_on": "calibration",
        "reported_on": "validation",
        "validation_ece_uncalibrated": round(before["ece"], 4),
        "validation_ece_with_fitted_temperature": round(after["ece"], 4),
        "validation_nll_uncalibrated": round(before["nll"], 4),
        "validation_nll_with_fitted_temperature": round(after["nll"], 4),
        "decision": (
            "Fitted temperature improved held-out calibration and is applied."
            if improved
            else "Fitted temperature did not improve held-out NLL and ECE together; "
            "the uncalibrated probabilities were already better calibrated, so T = 1.0 is used."
        ),
    }
    print(f"  {calibration_report['decision']}")

    evaluation: dict[str, Any] = {}
    for split in [s for s in ("test", "test_unseen_link", "test_real") if s in data]:
        d = data[split]
        probs = softmax_with_temperature(raw_scores(booster, d["X"]), temperature)
        breakdown = {}
        for label, mask in (
            ("tick_0.2s", d["tick"] == 0.2),
            ("tick_1.0s", d["tick"] == 1.0),
            ("unshaped", ~d["shaped"]),
            ("shaped", d["shaped"]),
        ):
            if mask.any():
                breakdown[label] = {
                    "windows": int(mask.sum()),
                    "model_accuracy": round(
                        float((probs[mask].argmax(axis=1) == d["y"][mask]).mean()), 4
                    ),
                    "rules_accuracy": round(
                        float((rule_predictions(d["X"][mask]) == d["y"][mask]).mean()), 4
                    ),
                }
        evaluation[split] = {
            "runs": len(set(d["runs"])),
            "model": model_metrics(probs, d["y"]),
            "deterministic_rules": classification_metrics(d["y"], rule_predictions(d["X"])),
            "breakdown": breakdown,
        }
        m = evaluation[split]["model"]["top1"]
        r = evaluation[split]["deterministic_rules"]
        print(
            f"  {split:<17} model macro-F1 {m['macro_f1']:.4f} acc {m['accuracy']:.4f}"
            f" | rules macro-F1 {r['macro_f1']:.4f} acc {r['accuracy']:.4f}"
            f" unknown {r['unknown_rate']:.4f}"
        )

    print("Ablation without is_udp...")
    no_proto = [i for i, n in enumerate(FEATURE_NAMES) if n != "is_udp"]
    ablated = train_one(chosen, data["train"], data["validation"], no_proto)
    ablation = {}
    for split in ("test", "test_unseen_link"):
        pred = raw_scores(ablated, data[split]["X"][:, no_proto]).argmax(axis=1)
        ablation[split] = {
            "macro_f1_without_is_udp": round(
                float(f1_score(data[split]["y"], pred, average="macro")), 4
            ),
            "macro_f1_with_is_udp": evaluation[split]["model"]["top1"]["macro_f1"],
        }
    print(f"  {ablation}")

    gain = booster.feature_importance(importance_type="gain")
    importance = {
        name: round(float(g) / float(gain.sum()), 4)
        for name, g in sorted(zip(FEATURE_NAMES, gain, strict=True), key=lambda kv: -kv[1])
    }
    latency = single_row_latency_us(booster, data["test"]["X"], temperature)
    print(f"  single-window inference {latency}")

    generation = "v2" if real_windows else "v1"
    model_version = f"model1-window-lgbm-{generation}-{dataset_sha[:8]}"
    libraries = {
        "python": platform.python_version(),
        "lightgbm": lgb.__version__,
        "numpy": np.__version__,
        "scikit-learn": sklearn.__version__,
    }
    meta = {
        "model_version": model_version,
        "model_name": "traffic_classifier",
        "algorithm": "LightGBM multiclass",
        "format": "lightgbm-text",
        "features_version": MODEL_FEATURES_VERSION,
        "features": FEATURE_NAMES,
        "classes": CLASS_NAMES,
        "unknown_policy": (
            f"UNKNOWN when calibrated top-class probability < {MODEL_CONFIDENCE_THRESHOLD}"
        ),
        "calibration": calibration_report,
        "dataset": {
            "path": str(args.dataset).replace("\\", "/"),
            "sha256": dataset_sha,
            "generator": GENERATOR_VERSION,
            "source": "SIMULATION + REAL_TRACE" if real_windows else "SIMULATION",
            "real_dataset": (
                {
                    "path": str(args.real_dataset).replace("\\", "/"),
                    "source": "Encrypted VPN dataset, Naas and Fesl 2023, "
                    "doi 10.1016/j.dib.2023.108945, CC BY 4.0 (ml/real_dataset.py)",
                    "windows": real_windows,
                }
                if real_windows
                else None
            ),
            "windows": {split: int(len(d["y"])) for split, d in data.items()},
            "runs": {split: len(set(d["runs"])) for split, d in data.items()},
        },
        "params": {**BASE_PARAMS, **chosen, "trees": booster.best_iteration},
        "headline": {
            split: {
                "model_macro_f1": evaluation[split]["model"]["top1"]["macro_f1"],
                "rules_macro_f1": evaluation[split]["deterministic_rules"]["macro_f1"],
            }
            for split in evaluation
        },
        "trained_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "libraries": libraries,
    }
    report = {
        "meta": meta,
        "search": search,
        "calibration": calibration_report,
        "evaluation": evaluation,
        "previous_model_on_test_real": previous_on_real,
        "ablation_is_udp": ablation,
        "feature_importance_gain_share": importance,
        "inference_latency": latency,
    }

    args.artifact_dir.mkdir(parents=True, exist_ok=True)
    booster.save_model(str(args.artifact_dir / "model.txt"), num_iteration=booster.best_iteration)
    (args.artifact_dir / "meta.json").write_text(
        json.dumps(meta, indent=2) + "\n", encoding="utf-8"
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.artifact_dir / 'model.txt'}, meta.json and {args.report}")
    print(f"model_version {model_version}")


if __name__ == "__main__":
    main()
