"""Model 2 in the running controller: loading, when it predicts, and what it may do.

The artifacts here are tiny models trained on random numbers. They test the
plumbing and the rules, not prediction quality (``ml/model2/final.py``).
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from app.config import Settings
from app.control.congestion import CongestionPredictor
from app.control.policy_engine import PolicyEngine
from app.control.safety_guard import SafetyGuard
from app.domain.enums import (
    DataMode,
    ExperimentMode,
    ModelState,
    PolicyProfile,
    PredictionDecision,
    RiskBand,
)
from app.domain.metrics import CongestionPrediction
from app.models.registry import MODEL_2, ModelRegistry
from app.state import AppState
from ml.model2.dataset import observable_rows
from ml.model2.features import FEATURE_NAMES, build_features, feature_spec_key
from ml.model2.labels import LabelSpec
from tests.conftest import build_runtime
from tests.test_control_plane import NOW, _capacity, _inputs


def _artifact(tmp_path: Path, **meta_overrides) -> str:  # type: ignore[no-untyped-def]
    import lightgbm as lgb

    rng = np.random.default_rng(0)
    x = rng.normal(size=(300, len(FEATURE_NAMES)))
    y = (x[:, 0] > 0).astype(int)
    model = lgb.LGBMClassifier(n_estimators=5, verbose=-1).fit(x, y)
    path = tmp_path / "model.txt"
    model.booster_.save_model(str(path))
    meta = {
        "model_version": "m2-test",
        "status": "PASSED_OFFLINE",
        "format": "lightgbm-text",
        "features": FEATURE_NAMES,
        "feature_spec_key": feature_spec_key(),
        "label_spec": {"key": LabelSpec().key()},
        "horizon_seconds": 5.0,
        "calibration": {"method": "platt", "a": 1.0, "b": 0.0},
        "alarm_threshold": 0.5,
        "acceptance": {"higher_pr_auc_than_B0": True},
    }
    meta.update(meta_overrides)
    (tmp_path / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return str(path)


def _settings(path: str = "") -> Settings:
    return Settings(congestion_predictor_path=path)


class TestLoading:
    def test_a_model_that_passed_its_tests_loads(self, tmp_path: Path) -> None:
        registry = ModelRegistry(_settings(_artifact(tmp_path)))
        assert registry.state(MODEL_2.key) is ModelState.READY
        assert registry.version(MODEL_2.key) == "m2-test"

    @pytest.mark.parametrize(
        ("override", "reason"),
        [
            ({"status": "FAILED_OFFLINE"}, "did not pass"),
            ({"features": FEATURE_NAMES[:-1]}, "feature list"),
            ({"label_spec": {"key": "other"}}, "label specification"),
            ({"alarm_threshold": None}, "alarm threshold"),
            ({"calibration": {"method": "none"}}, "calibration"),
        ],
    )
    def test_anything_else_is_refused(self, tmp_path: Path, override, reason) -> None:  # type: ignore[no-untyped-def]
        registry = ModelRegistry(_settings(_artifact(tmp_path, **override)))
        assert registry.state(MODEL_2.key) is ModelState.FAILED
        assert reason in registry.status(MODEL_2).detail

    def test_no_artifact_is_not_configured(self) -> None:
        assert ModelRegistry(_settings("")).state(MODEL_2.key) is ModelState.NOT_CONFIGURED


def _snapshots(settings: Settings, seconds: float = 20.0):  # type: ignore[no-untyped-def]
    runtime = build_runtime(AppState.build(settings), ExperimentMode.CLASSIFIER_ONLY)
    runtime.start()
    out = []
    while runtime.status.value == "RUNNING" and runtime.engine.elapsed_seconds < seconds:
        runtime.tick()
        if runtime.latest_snapshot is not None:
            out.append(runtime.latest_snapshot)
    return out


class TestWhenItPredicts:
    @pytest.mark.parametrize(
        ("mode", "data_mode", "reason"),
        [
            (ExperimentMode.CLASSIFIER_ONLY, DataMode.LIVE, "NOT_USED_IN_THIS_MODE"),
            (ExperimentMode.TRADITIONAL_ADAPTIVE, DataMode.LIVE, "NOT_USED_IN_THIS_MODE"),
            (ExperimentMode.FULL_QOSENSE, DataMode.SIMULATION, "TRAINED_ON_LABORATORY_DATA_ONLY"),
        ],
    )
    def test_only_mode_4_on_live_data(self, tmp_path: Path, mode, data_mode, reason) -> None:  # type: ignore[no-untyped-def]
        settings = _settings(_artifact(tmp_path))
        predictor = CongestionPredictor(ModelRegistry(settings), mode, data_mode)
        for snapshot in _snapshots(settings, 3.0):
            prediction = predictor.observe("exp-1", snapshot)
        assert prediction.risk_band is RiskBand.UNAVAILABLE
        assert prediction.reason == reason
        assert prediction.congestion_probability is None

    def test_mode_4_on_live_data_predicts_a_calibrated_probability(self, tmp_path: Path) -> None:
        settings = _settings(_artifact(tmp_path))
        predictor = CongestionPredictor(
            ModelRegistry(settings), ExperimentMode.FULL_QOSENSE, DataMode.LIVE
        )
        snapshots = _snapshots(settings, 5.0)
        for snapshot in snapshots:
            prediction = predictor.observe("exp-1", snapshot)
        p = prediction.congestion_probability
        assert p is not None and 0.0 <= p <= 1.0
        assert prediction.prediction_horizon_seconds == 5.0
        assert prediction.window_end == snapshots[-1].timestamp
        assert (prediction.risk_band is RiskBand.HIGH) == (p >= 0.5)
        assert (prediction.decision is PredictionDecision.USED) == (p >= 0.5)

    def test_live_features_are_exactly_the_training_features(
        self, tmp_path: Path, monkeypatch
    ) -> None:  # type: ignore[no-untyped-def]
        settings = _settings(_artifact(tmp_path))
        registry = ModelRegistry(settings)
        predictor = CongestionPredictor(registry, ExperimentMode.FULL_QOSENSE, DataMode.LIVE)
        seen: list[list[float]] = []
        booster = registry.congestion_predictor().booster  # type: ignore[union-attr]
        original = booster.predict
        monkeypatch.setattr(booster, "predict", lambda v: (seen.append(v[0]), original(v))[1])

        snapshots = _snapshots(settings, 15.0)
        for snapshot in snapshots:
            predictor.observe("exp-1", snapshot)
        frames = [{"view": {"latest_snapshot": s.model_dump(mode="json")}} for s in snapshots]
        rows = observable_rows(frames)
        offline = build_features(rows, len(rows) - 1)
        expected = [offline[name] for name in FEATURE_NAMES]
        assert len(seen) == len(snapshots)
        for live, train in zip(seen[-1], expected, strict=True):
            assert (math.isnan(live) and math.isnan(train)) or live == pytest.approx(train)


def _alarm(probability: float = 0.9, at: datetime = NOW) -> CongestionPrediction:
    return CongestionPrediction(
        experiment_id="exp-test",
        model_version="m2-test",
        window_end=at,
        prediction_horizon_seconds=5.0,
        congestion_probability=probability,
        risk_band=RiskBand.HIGH,
        decision=PredictionDecision.USED,
        reason="ALARM",
    )


def _keep_risk(proposal) -> float:  # type: ignore[no-untyped-def]
    keep = next(c for c in proposal.candidates if c.profile is PolicyProfile.KEEP_CURRENT)
    return keep.interactive_delay_risk


def _installed(settings: Settings) -> dict:  # type: ignore[type-arg]
    """A profile already in force, so that keeping it is a real candidate."""
    first = PolicyEngine(settings).evaluate(_inputs(settings))
    return {"current_profile": first.profile, "current_allocations": first.class_allocations}


class TestWhatAnAlarmDoes:
    QUIET = dict(added_delay_ms=1.5, queue_occupancy_percent=2.0, packet_loss_percent=0.0)

    def test_in_mode_4_staying_put_is_scored_as_reaching_the_target(self) -> None:
        settings = Settings()
        quiet = PolicyEngine(settings).evaluate(
            _inputs(
                settings, mode=ExperimentMode.FULL_QOSENSE, **self.QUIET, **_installed(settings)
            )
        )
        alarmed = PolicyEngine(settings).evaluate(
            _inputs(
                settings, mode=ExperimentMode.FULL_QOSENSE, congestion_prediction=_alarm(),
                **self.QUIET, **_installed(settings),
            )
        )
        assert _keep_risk(quiet) == pytest.approx(1.5 / settings.added_delay_target_ms, abs=1e-3)
        assert _keep_risk(alarmed) == 1.0
        assert "CONGESTION_ALARM" in alarmed.reason_codes

    @pytest.mark.parametrize(
        "mode", [ExperimentMode.TRADITIONAL_ADAPTIVE, ExperimentMode.CLASSIFIER_ONLY]
    )
    def test_other_modes_ignore_a_prediction(self, mode) -> None:  # type: ignore[no-untyped-def]
        settings = Settings()
        plain = PolicyEngine(settings).evaluate(
            _inputs(settings, mode=mode, **self.QUIET, **_installed(settings))
        )
        alarmed = PolicyEngine(settings).evaluate(
            _inputs(
                settings, mode=mode, congestion_prediction=_alarm(), **self.QUIET,
                **_installed(settings),
            )
        )
        assert _keep_risk(alarmed) == _keep_risk(plain)
        assert alarmed.profile is plain.profile
        assert not alarmed.preemptive

    def test_a_switch_made_on_an_alarm_is_marked_preemptive(self) -> None:
        settings = Settings()
        proposal = PolicyEngine(settings).evaluate(
            _inputs(
                settings, mode=ExperimentMode.FULL_QOSENSE, congestion_prediction=_alarm(),
                current_profile=PolicyProfile.KEEP_CURRENT,
            )
        )
        if proposal.profile is not PolicyProfile.KEEP_CURRENT:
            assert proposal.preemptive
            assert "PREEMPTIVE_SWITCH" in proposal.reason_codes


class TestSafetyGuardOnEarlySwitches:
    def _preemptive(self, settings: Settings, profile: PolicyProfile):  # type: ignore[no-untyped-def]
        proposal = PolicyEngine(settings).evaluate(
            _inputs(settings, mode=ExperimentMode.FULL_QOSENSE, congestion_prediction=_alarm())
        )
        return proposal.model_copy(update={"preemptive": True, "profile": profile})

    def _evaluate(self, settings: Settings, proposal, **overrides):  # type: ignore[no-untyped-def]
        base = dict(
            capacity=_capacity(95.0), current_allocations=[], seconds_since_policy_change=1.0,
            measurement_age_seconds=0.2, bulk_demand_mbps=85.0, intent_valid=False,
            intent_present=False, rollback_available=True, is_policy_change=True, now=NOW,
            prediction=_alarm(), preemptive_switches_last_minute=0,
        )
        base.update(overrides)
        result = SafetyGuard(settings).evaluate(proposal, **base)
        return {c.name: c.passed for c in result.checks}

    def test_a_protective_early_switch_is_not_held_back(self) -> None:
        settings = Settings()
        checks = self._evaluate(
            settings, self._preemptive(settings, PolicyProfile.PROTECT_INTERACTIVE)
        )
        assert checks["minimum_hold_satisfied"]
        assert checks["prediction_valid"] and checks["preemptive_budget"]

    def test_any_other_early_switch_still_waits_for_the_hold(self) -> None:
        settings = Settings()
        proposal = self._preemptive(settings, PolicyProfile.REBALANCE_CLASSES)
        checks = self._evaluate(settings, proposal)
        assert not checks["minimum_hold_satisfied"]

    def test_a_stale_or_missing_alarm_is_refused(self) -> None:
        settings = Settings()
        proposal = self._preemptive(settings, PolicyProfile.PROTECT_INTERACTIVE)
        stale = _alarm(at=NOW - timedelta(seconds=settings.max_prediction_age_seconds + 1))
        assert not self._evaluate(settings, proposal, prediction=stale)["prediction_valid"]
        assert not self._evaluate(settings, proposal, prediction=None)["prediction_valid"]

    def test_the_early_switch_budget_is_enforced(self) -> None:
        settings = Settings()
        proposal = self._preemptive(settings, PolicyProfile.PROTECT_INTERACTIVE)
        limit = settings.max_preemptive_switches_per_minute
        assert self._evaluate(
            settings, proposal, preemptive_switches_last_minute=limit - 1
        )["preemptive_budget"]
        assert not self._evaluate(
            settings, proposal, preemptive_switches_last_minute=limit
        )["preemptive_budget"]

    def test_an_ordinary_proposal_is_unaffected(self) -> None:
        settings = Settings()
        proposal = PolicyEngine(settings).evaluate(_inputs(settings))
        checks = self._evaluate(
            settings, proposal, seconds_since_policy_change=30.0, prediction=None,
            preemptive_switches_last_minute=99,
        )
        assert checks["prediction_valid"] and checks["preemptive_budget"]


def test_now_is_timezone_aware() -> None:
    assert NOW.tzinfo is not None and NOW.utcoffset() == UTC.utcoffset(NOW)
