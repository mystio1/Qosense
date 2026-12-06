"""Model 2 training and evaluation harness: B0, B1 and LightGBM, the same way.

The protocol follows the Round 2 Technical Recommendation (sections 6.4 and
7) and is enforced here rather than left to whoever runs it:

* **Split by run, chronologically by collection batch.** Every window of a
  run lands in one split; no run and no seed may appear in two splits.
  Runs reserved as *unseen conditions* never enter training or validation.
* **Everything is chosen on validation.** The alarm threshold maximises
  event recall within a false-alarm budget on validation runs; the test runs
  are scored once, with that threshold frozen.
* **One harness for all three models.** B0 (the rule baseline), B1 (logistic
  regression) and LightGBM are scored by the same event metrics, so a gain
  over B0 means something.

The final run, with the saved artifact, is ``ml.model2.final``.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from ml.model2.baseline import B0Params, b0_score
from ml.model2.dataset import RunTable
from ml.model2.features import FEATURE_NAMES
from ml.model2.metrics import (
    EventMetrics,
    average_precision,
    brier_score,
    event_metrics,
    prevalence,
)

Scorer = Callable[[Sequence[Mapping[str, float]]], list[float]]


@dataclass(frozen=True)
class RunMeta:
    run_id: str
    batch: int
    seed: int
    unseen_condition: bool = False


def split_runs(
    runs: Sequence[RunMeta],
    *,
    train_batches: set[int],
    validation_batches: set[int],
    test_batches: set[int],
) -> dict[str, list[str]]:
    """Runs per split. Refuses any overlap of batches, runs or seeds."""
    if (train_batches & validation_batches) or (train_batches & test_batches) or (
        validation_batches & test_batches
    ):
        raise ValueError("A collection batch may belong to one split only.")
    splits: dict[str, list[str]] = {"train": [], "validation": [], "test": [], "unseen": []}
    seeds: dict[str, set[int]] = {name: set() for name in splits}
    seen_runs: set[str] = set()
    for run in runs:
        if run.run_id in seen_runs:
            raise ValueError(f"Run {run.run_id} appears twice.")
        seen_runs.add(run.run_id)
        if run.unseen_condition:
            name = "unseen"
        elif run.batch in train_batches:
            name = "train"
        elif run.batch in validation_batches:
            name = "validation"
        elif run.batch in test_batches:
            name = "test"
        else:
            continue
        splits[name].append(run.run_id)
        seeds[name].add(run.seed)
    names = list(seeds)
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            if seeds[a] & seeds[b]:
                raise ValueError(f"Seeds {sorted(seeds[a] & seeds[b])} appear in {a} and {b}.")
    return splits


def _vector(features: Mapping[str, float]) -> list[float]:
    return [float(features.get(name, math.nan)) for name in FEATURE_NAMES]


def windows(tables: Sequence[RunTable], horizon: int) -> tuple[np.ndarray, np.ndarray]:
    """Feature matrix and labels of every window that is not excluded."""
    rows: list[list[float]] = []
    labels: list[int] = []
    for table in tables:
        for window in table.labels[horizon]:
            if window.y is None:
                continue
            rows.append(_vector(table.features[window.tick]))
            labels.append(window.y)
    return np.asarray(rows, dtype=float).reshape(-1, len(FEATURE_NAMES)), np.asarray(labels)


def fit_logistic(x: np.ndarray, y: np.ndarray, seed: int = 0) -> Scorer:
    """B1: is the problem roughly linear? Median imputation, standardised inputs."""
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    model = make_pipeline(
        SimpleImputer(strategy="median", keep_empty_features=True),
        StandardScaler(),
        LogisticRegression(class_weight="balanced", max_iter=2000, random_state=seed),
    )
    model.fit(x, y)

    def score(features: Sequence[Mapping[str, float]]) -> list[float]:
        matrix = np.asarray([_vector(f) for f in features], dtype=float)
        return model.predict_proba(matrix)[:, 1].tolist()

    return score


def fit_lightgbm(
    x: np.ndarray, y: np.ndarray, x_val: np.ndarray, y_val: np.ndarray, seed: int = 0
) -> Scorer:
    """The candidate model: class-weighted, early-stopped on validation PR-AUC."""
    model = train_lightgbm_model(x, y, x_val, y_val, seed)

    def score(features: Sequence[Mapping[str, float]]) -> list[float]:
        matrix = np.asarray([_vector(f) for f in features], dtype=float)
        return model.predict_proba(matrix)[:, 1].tolist()

    return score


def train_lightgbm_model(
    x: np.ndarray, y: np.ndarray, x_val: np.ndarray, y_val: np.ndarray, seed: int = 0
) -> Any:
    """The fitted ``LGBMClassifier`` itself, so it can be saved."""
    import lightgbm as lgb

    positives = max(1, int(y.sum()))
    model = lgb.LGBMClassifier(
        n_estimators=600,
        learning_rate=0.05,
        num_leaves=15,
        min_child_samples=20,
        subsample=0.8,
        subsample_freq=1,
        colsample_bytree=0.8,
        scale_pos_weight=(len(y) - positives) / positives,
        random_state=seed,
        deterministic=True,
        force_col_wise=True,
        verbose=-1,
    )
    model.fit(
        x, y,
        eval_X=(x_val,),
        eval_y=(y_val,),
        eval_metric="average_precision",
        callbacks=[lgb.early_stopping(50, verbose=False)],
    )
    return model


def b0_scorer(params: B0Params) -> Scorer:
    def score(features: Sequence[Mapping[str, float]]) -> list[float]:
        return [b0_score(f, params) for f in features]

    return score


def _pooled(
    tables: Sequence[RunTable], scores: Mapping[str, list[float]], horizon: int,
    threshold: float, min_actionable_lead_seconds: float | None = None,
) -> EventMetrics:
    pooled = EventMetrics(min_actionable_lead_seconds=min_actionable_lead_seconds)
    for table in tables:
        alarms = [
            not math.isnan(s) and s >= threshold for s in scores[table.run_id]
        ]
        pooled = pooled.merge(event_metrics(
            alarms, table.episodes, horizon,
            min_actionable_lead_seconds=min_actionable_lead_seconds,
        ))
    return pooled


def choose_threshold(
    tables: Sequence[RunTable], scores: Mapping[str, list[float]], horizon: int,
    max_false_alarms_per_hour: float,
) -> float | None:
    """Highest event recall within the false-alarm budget, on validation runs only."""
    values = sorted({s for run in scores.values() for s in run if not math.isnan(s)})
    if not values:
        return None
    candidates = sorted(set(np.quantile(values, np.linspace(0.5, 1.0, 51)).tolist()) | {
        max(values)
    })
    best: tuple[float, float, float] | None = None  # (recall, -rate, threshold)
    for threshold in candidates:
        metrics = _pooled(tables, scores, horizon, threshold)
        rate = metrics.false_alarms_per_hour
        if rate is None or rate > max_false_alarms_per_hour:
            continue
        key = (metrics.event_recall or 0.0, -rate, threshold)
        if best is None or key > best:
            best = key
    return None if best is None else best[2]


def evaluate(
    tables: Sequence[RunTable], scorer: Scorer, horizon: int, threshold: float | None,
    *, min_actionable_lead_seconds: float | None = None,
) -> dict[str, Any]:
    """Every reported number for one model on one split."""
    scores = {t.run_id: scorer(t.features) for t in tables}
    window_scores: list[float] = []
    window_labels: list[int] = []
    for table in tables:
        for window in table.labels[horizon]:
            if window.y is not None:
                window_scores.append(scores[table.run_id][window.tick])
                window_labels.append(window.y)
    out: dict[str, Any] = {
        "windows": len(window_labels),
        "prevalence": prevalence(window_labels),
        "pr_auc": average_precision(window_scores, window_labels),
        "brier": brier_score(
            [min(1.0, max(0.0, s)) for s in window_scores], window_labels
        ),
        "threshold": threshold,
    }
    if threshold is not None:
        metrics = _pooled(tables, scores, horizon, threshold, min_actionable_lead_seconds)
        out.update({
            "events": metrics.events,
            "event_recall": metrics.event_recall,
            "event_precision": metrics.event_precision,
            "false_alarms_per_hour": metrics.false_alarms_per_hour,
            "lead_time_median_s": metrics.lead_quantile(0.5),
            "lead_time_p10_s": metrics.lead_quantile(0.1),
            "lead_time_p90_s": metrics.lead_quantile(0.9),
            "actionable_share": metrics.actionable_share,
        })
    return out


def compare_models(
    train: Sequence[RunTable], validation: Sequence[RunTable], test: Sequence[RunTable],
    *, horizon: int, max_false_alarms_per_hour: float, b0: B0Params,
    min_actionable_lead_seconds: float | None = None, seed: int = 0,
) -> dict[str, dict[str, Any]]:
    """Fit B1 and LightGBM on train, choose every threshold on validation, test once."""
    x, y = windows(train, horizon)
    x_val, y_val = windows(validation, horizon)
    scorers: dict[str, Scorer] = {
        "B0_rules": b0_scorer(b0),
        "B1_logistic": fit_logistic(x, y, seed),
        "LightGBM": fit_lightgbm(x, y, x_val, y_val, seed),
    }
    report: dict[str, dict[str, Any]] = {}
    for name, scorer in scorers.items():
        validation_scores = {t.run_id: scorer(t.features) for t in validation}
        threshold = choose_threshold(
            validation, validation_scores, horizon, max_false_alarms_per_hour
        )
        report[name] = evaluate(
            test, scorer, horizon, threshold,
            min_actionable_lead_seconds=min_actionable_lead_seconds,
        )
    return report
