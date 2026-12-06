"""Model 2 training harness, on synthetic runs (no real data exists yet).

The synthetic runs have a learnable warning sign (delay starts climbing a few
seconds before each onset) buried in noise. They test the harness, not the
model: no number here is a QoSense result.
"""

from __future__ import annotations

import math
import random

import pytest

from ml.model2.baseline import B0Params
from ml.model2.dataset import RunTable
from ml.model2.features import FEATURE_NAMES
from ml.model2.labels import LabelSpec, TickEvidence, label_run
from ml.model2.train import RunMeta, compare_models, split_runs, windows

SPEC = LabelSpec(persistence_ticks=3, refractory_ticks=5, horizon_ticks=(5,))
H = 5


def _synthetic_run(run_id: str, seed: int, n: int = 240) -> RunTable:
    rng = random.Random(seed)
    onsets = sorted(rng.sample(range(30, n - 30, 40), k=3))
    congested = set()
    for onset in onsets:
        congested.update(range(onset, onset + rng.randint(4, 9)))
    evidence = [
        TickEvidence(added_delay_ms=50.0, down_gateway_queue_percent=60.0)
        if t in congested
        else TickEvidence(added_delay_ms=rng.uniform(0, 5), down_gateway_queue_percent=0.0)
        for t in range(n)
    ]
    _, episodes, labels = label_run(evidence, SPEC)
    warning = {t for e in episodes for t in range(e.onset - 4, e.onset)}
    features = []
    for t in range(n):
        f = {name: rng.gauss(0, 1) for name in FEATURE_NAMES}
        f["delay_slope_5s"] = (4.0 if t in warning else 0.0) + rng.gauss(0, 0.6)
        f["down_utilisation_est"] = (0.95 if t in warning else 0.6) + rng.gauss(0, 0.05)
        f["flow_arrivals_5s"] = 0.0
        if rng.random() < 0.05:
            f["jitter_now"] = math.nan  # missing values must not break anything
        features.append(f)
    return RunTable(run_id, features, episodes, labels, SPEC.key())


class TestSplits:
    RUNS = [
        RunMeta("r1", batch=1, seed=1), RunMeta("r2", batch=2, seed=2),
        RunMeta("r3", batch=4, seed=3), RunMeta("r4", batch=5, seed=4),
        RunMeta("r5", batch=1, seed=5, unseen_condition=True),
    ]

    def test_runs_split_by_batch_and_unseen_conditions_stay_out_of_training(self) -> None:
        splits = split_runs(self.RUNS, train_batches={1, 2, 3}, validation_batches={4},
                            test_batches={5})
        assert splits == {"train": ["r1", "r2"], "validation": ["r3"], "test": ["r4"],
                          "unseen": ["r5"]}

    def test_a_seed_in_two_splits_is_refused(self) -> None:
        runs = [RunMeta("a", 1, seed=7), RunMeta("b", 4, seed=7)]
        with pytest.raises(ValueError, match="Seeds"):
            split_runs(runs, train_batches={1}, validation_batches={4}, test_batches={5})

    def test_a_batch_in_two_splits_is_refused(self) -> None:
        with pytest.raises(ValueError, match="one split"):
            split_runs([], train_batches={1, 4}, validation_batches={4}, test_batches={5})

    def test_a_repeated_run_is_refused(self) -> None:
        with pytest.raises(ValueError, match="twice"):
            split_runs([RunMeta("a", 1, 1), RunMeta("a", 1, 2)], train_batches={1},
                       validation_batches={4}, test_batches={5})


def test_excluded_windows_never_reach_the_feature_matrix() -> None:
    table = _synthetic_run("r", 3)
    x, y = windows([table], H)
    labelled = [w for w in table.labels[H] if w.y is not None]
    assert len(y) == len(labelled) < len(table.labels[H])
    assert x.shape == (len(labelled), len(FEATURE_NAMES))


def test_the_harness_scores_all_three_models_on_test_runs_only() -> None:
    train = [_synthetic_run(f"t{i}", i) for i in range(12)]
    validation = [_synthetic_run(f"v{i}", 100 + i) for i in range(4)]
    test = [_synthetic_run(f"x{i}", 200 + i) for i in range(4)]
    report = compare_models(
        train, validation, test, horizon=H, max_false_alarms_per_hour=60.0,
        b0=B0Params(), min_actionable_lead_seconds=2.0,
    )
    assert set(report) == {"B0_rules", "B1_logistic", "LightGBM"}
    lgbm = report["LightGBM"]
    # A learnable signal must be learnt: well above what random scoring gets.
    assert lgbm["pr_auc"] > 2 * lgbm["prevalence"]
    assert lgbm["threshold"] is not None
    assert lgbm["events"] == sum(len(t.episodes) for t in test)
    for name, row in report.items():
        assert 0.0 <= row["prevalence"] <= 1.0, name


def test_training_is_deterministic_for_a_seed() -> None:
    train = [_synthetic_run(f"t{i}", i) for i in range(8)]
    validation = [_synthetic_run(f"v{i}", 100 + i) for i in range(3)]
    test = [_synthetic_run(f"x{i}", 200 + i) for i in range(3)]
    a = compare_models(train, validation, test, horizon=H, max_false_alarms_per_hour=60.0,
                       b0=B0Params(), seed=3)
    b = compare_models(train, validation, test, horizon=H, max_false_alarms_per_hour=60.0,
                       b0=B0Params(), seed=3)
    assert a["LightGBM"]["pr_auc"] == b["LightGBM"]["pr_auc"]


def test_the_threshold_respects_the_false_alarm_budget_or_is_refused() -> None:
    from ml.model2.train import _pooled, choose_threshold

    tables = [_synthetic_run(f"v{i}", 300 + i) for i in range(4)]
    rng = random.Random(1)
    # Noisy scores: a low threshold alarms often, a high one rarely.
    scores = {t.run_id: [rng.random() for _ in t.features] for t in tables}
    budget = 30.0
    threshold = choose_threshold(tables, scores, H, budget)
    assert threshold is not None
    assert (_pooled(tables, scores, H, threshold).false_alarms_per_hour or 0.0) <= budget
    # A budget no threshold can meet returns nothing rather than a relaxed answer.
    constant = {t.run_id: [1.0] * len(t.features) for t in tables}
    assert choose_threshold(tables, constant, H, 0.0) is None
