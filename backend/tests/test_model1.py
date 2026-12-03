"""Model 1: feature contract, artifact loading, inference and safe fallbacks."""

from __future__ import annotations

import json
import math
import shutil
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from app.config import _DEFAULT_TRAFFIC_CLASSIFIER_PATH, Settings
from app.control.classifier import MODEL_CONFIDENCE_THRESHOLD, TrafficClassifier
from app.domain.enums import (
    CalibrationStatus,
    ClassificationDecision,
    ClassificationSource,
    DataMode,
    Direction,
    ExperimentMode,
    ModelState,
    Protocol,
    TrafficClass,
)
from app.domain.experiment import ExperimentCreateRequest
from app.domain.metrics import FlowFeatures, FlowFeatureWindow
from app.models.registry import MODEL_1, LoadedTrafficClassifier, ModelRegistry
from app.models.window_features import (
    FEATURE_NAMES,
    MODEL_CLASSES,
    MODEL_FEATURES_VERSION,
    FeatureError,
    feature_vector,
    softmax_with_temperature,
)
from app.state import AppState
from ml.sim_dataset import SEED_BASE, SPLITS, run_household

ARTIFACT = Path(_DEFAULT_TRAFFIC_CLASSIFIER_PATH)


def _window(
    *,
    mean_packet_bytes: float = 1460.0,
    bytes_per_second: float = 9_000_000.0,
    packets_per_second: float = 6_100.0,
    active_time_ratio: float = 1.0,
    protocol: Protocol = Protocol.TCP,
    direction: Direction = Direction.DOWNLOAD,
    schema: str | None = None,
) -> FlowFeatureWindow:
    extra = {"feature_schema_version": schema} if schema else {}
    return FlowFeatureWindow(
        experiment_id="exp-test",
        flow_id="flow-test",
        device_id="device-test",
        observed_at=datetime(2026, 1, 1, tzinfo=UTC),
        window_ms=2000,
        direction=direction,
        protocol=protocol,
        features=FlowFeatures(
            mean_packet_bytes=mean_packet_bytes,
            std_packet_bytes=10.0,
            min_packet_bytes=mean_packet_bytes - 10,
            max_packet_bytes=mean_packet_bytes + 10,
            mean_interarrival_ms=1000.0 / max(packets_per_second, 1e-6),
            std_interarrival_ms=0.5,
            packets_per_second=packets_per_second,
            bytes_per_second=bytes_per_second,
            flow_duration_ms=10_000.0,
            up_bytes=0,
            down_bytes=int(bytes_per_second * 2),
            up_packets=0,
            down_packets=int(packets_per_second * 2),
            burst_count=1,
            active_time_ratio=active_time_ratio,
        ),
        **extra,
    )


@pytest.fixture(scope="module")
def loaded_registry() -> ModelRegistry:
    registry = ModelRegistry(Settings(traffic_classifier_path=str(ARTIFACT)))
    assert registry.is_ready(MODEL_1.key), registry.status(MODEL_1).detail
    return registry


# ---------------------------------------------------------------------------
# Feature contract
# ---------------------------------------------------------------------------


class TestFeatureContract:
    def test_row_follows_the_declared_column_order(self) -> None:
        row = feature_vector(
            _window(protocol=Protocol.UDP, direction=Direction.UPLOAD, mean_packet_bytes=700)
        )
        assert len(row) == len(FEATURE_NAMES)
        named = dict(zip(FEATURE_NAMES, row, strict=True))
        assert named["mean_packet_bytes"] == 700
        assert named["is_udp"] == 1.0
        assert named["is_upload"] == 1.0

    def test_no_identity_timing_or_label_field_is_a_feature(self) -> None:
        forbidden = {"flow_duration_ms", "flow_id", "port", "src_port", "dst_port", "label"}
        assert forbidden.isdisjoint(FEATURE_NAMES)
        assert not any("class" in name for name in FEATURE_NAMES)

    def test_a_window_on_another_observer_schema_is_refused(self) -> None:
        with pytest.raises(FeatureError):
            feature_vector(_window(schema="flow-features-v0"))

    def test_a_non_finite_value_is_refused(self) -> None:
        window = _window()
        bad = window.model_copy(
            update={"features": window.features.model_copy(update={"bytes_per_second": math.inf})}
        )
        with pytest.raises(FeatureError):
            feature_vector(bad)

    def test_temperature_changes_confidence_but_never_the_ranking(self) -> None:
        scores = np.array([[2.0, 0.5, -1.0, 0.0, 1.0]])
        for t in (0.5, 1.0, 3.0):
            probs = softmax_with_temperature(scores, t)
            assert probs.sum() == pytest.approx(1.0)
            assert int(probs.argmax()) == 0
        assert (
            softmax_with_temperature(scores, 3.0).max()
            < softmax_with_temperature(scores, 0.5).max()
        )

    def test_a_non_positive_temperature_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            softmax_with_temperature(np.zeros((1, 5)), 0.0)


# ---------------------------------------------------------------------------
# Artifact loading
# ---------------------------------------------------------------------------


def _copy_artifact(tmp_path: Path, mutate) -> Path:  # type: ignore[no-untyped-def]
    target = tmp_path / "artifact"
    shutil.copytree(ARTIFACT.parent, target)
    meta_path = target / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    mutate(meta)
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    return target / "model.txt"


class TestArtifactLoading:
    def test_the_checked_in_artifact_loads_and_says_what_it_is(
        self, loaded_registry: ModelRegistry
    ) -> None:
        status = loaded_registry.status(MODEL_1)
        assert status.state is ModelState.READY
        assert status.version.startswith("model1-window-lgbm-v1-")
        assert status.feature_schema_version == MODEL_FEATURES_VERSION
        assert status.calibration_available is True
        assert "SIMULATION" in status.detail

    def test_a_reordered_feature_list_is_refused(self, tmp_path: Path) -> None:
        path = _copy_artifact(tmp_path, lambda m: m["features"].reverse())
        registry = ModelRegistry(Settings(traffic_classifier_path=str(path)))
        assert registry.state(MODEL_1.key) is ModelState.FAILED
        assert "feature list differs" in registry.status(MODEL_1).detail

    def test_a_changed_class_list_is_refused(self, tmp_path: Path) -> None:
        path = _copy_artifact(tmp_path, lambda m: m["classes"].reverse())
        registry = ModelRegistry(Settings(traffic_classifier_path=str(path)))
        assert registry.state(MODEL_1.key) is ModelState.FAILED

    def test_a_pickle_format_artifact_is_refused(self, tmp_path: Path) -> None:
        path = _copy_artifact(tmp_path, lambda m: m.update(format="joblib"))
        registry = ModelRegistry(Settings(traffic_classifier_path=str(path)))
        assert registry.state(MODEL_1.key) is ModelState.FAILED


# ---------------------------------------------------------------------------
# Inference
# ---------------------------------------------------------------------------


class _FixedBooster:
    """Returns the same raw scores for every row."""

    def __init__(self, scores: list[float]) -> None:
        self._scores = np.asarray([scores], dtype=np.float64)

    def predict(self, X: np.ndarray, raw_score: bool = False) -> np.ndarray:
        return np.repeat(self._scores, len(X), axis=0)


class _StubRegistry:
    def __init__(self, scores: list[float]) -> None:
        self._loaded = LoadedTrafficClassifier(
            booster=_FixedBooster(scores), meta={}, temperature=1.0
        )

    def traffic_classifier(self) -> LoadedTrafficClassifier:
        return self._loaded

    def version(self, key: str) -> str:
        return "stub-v0"


class TestInference:
    def test_model_modes_use_model_1_and_report_real_probabilities(
        self, loaded_registry: ModelRegistry
    ) -> None:
        classifier = TrafficClassifier(loaded_registry)
        for mode in (ExperimentMode.CLASSIFIER_ONLY, ExperimentMode.FULL_QOSENSE):
            result = classifier.classify_flow(_window(), mode)
            assert result.source is ClassificationSource.MODEL_1
            assert set(result.probabilities) == set(MODEL_CLASSES)
            assert sum(result.probabilities.values()) == pytest.approx(1.0, abs=1e-3)
            assert result.calibrated_confidence == pytest.approx(
                max(result.probabilities.values()), abs=1e-3
            )
            assert result.calibration_status is CalibrationStatus.CALIBRATED
            assert result.inference_ms is not None

    def test_a_clear_bulk_window_is_accepted_as_bulk(self, loaded_registry: ModelRegistry) -> None:
        result = TrafficClassifier(loaded_registry).classify_flow(
            _window(), ExperimentMode.CLASSIFIER_ONLY
        )
        assert result.predicted_class is TrafficClass.BULK
        assert result.decision is ClassificationDecision.ACCEPTED

    def test_the_rule_mode_never_uses_the_model_even_when_it_is_loaded(
        self, loaded_registry: ModelRegistry
    ) -> None:
        result = TrafficClassifier(loaded_registry).classify_flow(
            _window(), ExperimentMode.TRADITIONAL_ADAPTIVE
        )
        assert result.source is ClassificationSource.DETERMINISTIC_RULES
        assert result.probabilities == {}

    def test_low_confidence_becomes_unknown_but_keeps_its_probabilities(self) -> None:
        # Equal scores give 0.2 for every class, below the threshold.
        classifier = TrafficClassifier(_StubRegistry([0.0] * len(MODEL_CLASSES)))  # type: ignore[arg-type]
        result = classifier.classify_flow(_window(), ExperimentMode.CLASSIFIER_ONLY)
        assert MODEL_CONFIDENCE_THRESHOLD > 0.2
        assert result.source is ClassificationSource.MODEL_1
        assert result.predicted_class is TrafficClass.UNKNOWN
        assert result.decision is ClassificationDecision.SAFE_FALLBACK
        assert result.reason.startswith("LOW_CONFIDENCE_")
        assert result.calibrated_confidence == pytest.approx(0.2)
        assert len(result.probabilities) == len(MODEL_CLASSES)

    def test_an_invalid_window_falls_back_instead_of_guessing(
        self, loaded_registry: ModelRegistry
    ) -> None:
        result = TrafficClassifier(loaded_registry).classify_flow(
            _window(schema="flow-features-v0"), ExperimentMode.CLASSIFIER_ONLY
        )
        assert result.source is ClassificationSource.SAFE_FALLBACK
        assert result.predicted_class is TrafficClass.UNKNOWN
        assert result.reason == "INVALID_FEATURES"
        assert result.probabilities == {}

    def test_a_mode_3_run_classifies_with_the_model_and_counts_each_inference_once(
        self,
    ) -> None:
        state = AppState.build(
            Settings(
                env="test",
                autorun_experiment_loop=False,
                traffic_classifier_path=str(ARTIFACT),
                congestion_predictor_path="",
            )
        )
        runtime = state.manager.create(
            ExperimentCreateRequest(
                scenario_id="iso_during_call",
                mode=ExperimentMode.CLASSIFIER_ONLY,
                data_mode=DataMode.SIMULATION,
                seed=42,
                duration_seconds=30,
            )
        )
        calls = []
        original = runtime.classifier.classify_flow

        def counting(window, mode):  # type: ignore[no-untyped-def]
            result = original(window, mode)
            calls.append(result)
            return result

        runtime.classifier.classify_flow = counting  # type: ignore[method-assign]
        runtime.start()
        while runtime.status.value == "RUNNING":
            runtime.tick()

        assert calls
        assert all(r.source is ClassificationSource.MODEL_1 for r in calls)
        assert state.registry.status(MODEL_1).inference_count == len(calls)


# ---------------------------------------------------------------------------
# Training data
# ---------------------------------------------------------------------------


class TestTrainingData:
    def test_a_household_is_reproducible_from_its_seed(self) -> None:
        assert run_household(123, "probe", False) == run_household(123, "probe", False)

    def test_splits_draw_from_disjoint_seed_ranges(self) -> None:
        ranges = sorted((SEED_BASE[s], SEED_BASE[s] + SPLITS[s]) for s in SPLITS)
        for (_, end), (start, _) in zip(ranges, ranges[1:], strict=False):
            assert end <= start

    def test_labels_come_from_the_generator_and_are_not_features(self) -> None:
        rows = run_household(124, "probe", False)
        assert rows
        assert {r["label"] for r in rows} <= {c.value for c in MODEL_CLASSES}
        assert "label" not in FEATURE_NAMES


class TestSuppliedScenarioBoundary:
    """A generated scenario definition is for offline SIMULATION tooling only."""

    def _household(self):  # type: ignore[no-untyped-def]
        from ml.sim_dataset import build_household

        return build_household(600_000, unseen_link=False)[0]

    def test_a_supplied_scenario_runs_in_simulation(
        self, state: AppState, settings: Settings
    ) -> None:
        from app.runtime.experiment import ExperimentRuntime

        household = self._household()
        runtime = ExperimentRuntime(
            ExperimentCreateRequest(
                scenario_id=household.scenario_id,
                mode=ExperimentMode.TRADITIONAL_ADAPTIVE,
                data_mode=DataMode.SIMULATION,
                seed=1,
            ),
            settings,
            state.registry,
            state.bus,
            scenario=household,
        )
        assert runtime.scenario.scenario_id == household.scenario_id

    def test_a_supplied_scenario_is_refused_for_live(
        self, state: AppState, settings: Settings
    ) -> None:
        from app.runtime.experiment import ExperimentRuntime

        household = self._household()
        with pytest.raises(ValueError, match="only run in SIMULATION"):
            ExperimentRuntime(
                ExperimentCreateRequest(
                    scenario_id=household.scenario_id,
                    mode=ExperimentMode.TRADITIONAL_ADAPTIVE,
                    data_mode=DataMode.LIVE,
                    seed=1,
                ),
                settings,
                state.registry,
                state.bus,
                scenario=household,
            )

    def test_the_public_api_cannot_name_a_generated_scenario(self, client) -> None:  # type: ignore[no-untyped-def]
        response = client.post(
            "/api/v1/experiments",
            json={"scenario_id": "household-600000", "mode": "TRADITIONAL_ADAPTIVE"},
        )
        assert response.status_code in (404, 422)
