"""Machine-learning model registry.

Both QoSense models are Light Gradient Boosting Machine (LightGBM) artifacts.
This registry reports what is *actually* loaded. It never reports ``READY``
for a model it cannot run, and it never produces a probability when no
artifact exists.

Phase status at the time of writing:

* Model 1 (traffic classifier) - trained by ``ml/train_model1.py`` on the
  observer's own window schema (``app.models.window_features``), so it runs in
  both SIMULATION and LIVE. Stored as LightGBM plain text, which loading
  cannot turn into code execution the way unpickling can. Phase 4 / Round 1.
* Model 2 (congestion predictor) - trained by ``ml/model2/final.py`` on
  laboratory (LIVE) runs. Loaded only if its offline acceptance tests passed
  (``status: PASSED_OFFLINE`` in its metadata) and its feature and label
  specifications match the code. Phase 5 / Round 2.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import Settings
from app.domain.enums import ModelState
from app.domain.metrics import FEATURE_SCHEMA_VERSION, StrictModel

logger = logging.getLogger("qosense.models.registry")

NOT_TRAINED_VERSION = "not-trained"


@dataclass
class LoadedTrafficClassifier:
    """An actually-loaded Model 1 artifact: the booster plus its metadata.

    The recorded feature list, class list and format are checked against the
    code at load time. A model trained on a different column order would
    silently misread every row, so a mismatch refuses to load.
    """

    booster: Any
    meta: dict[str, Any]
    temperature: float


@dataclass
class LoadedCongestionPredictor:
    """An actually-loaded Model 2 artifact: the booster, its calibration and alarm level."""

    booster: Any
    meta: dict[str, Any]
    calibration_a: float
    calibration_b: float
    alarm_threshold: float
    horizon_seconds: float


@dataclass(frozen=True)
class ModelSlot:
    key: str
    model_name: str
    display_name: str
    purpose: str
    algorithm: str
    target: str
    implementation_phase: str
    round_allocation: str


MODEL_1 = ModelSlot(
    key="traffic_classifier",
    model_name="traffic_classifier",
    display_name="Model 1 - Traffic classifier",
    purpose="Predicts a broad traffic behaviour class for one flow feature window.",
    algorithm="LightGBM multiclass",
    target="INTERACTIVE, GAMING_LIKE, STREAMING_LIKE, BULK, WEB_VOICE, UNKNOWN",
    implementation_phase="Phase 4",
    round_allocation="Round 1",
)

MODEL_2 = ModelSlot(
    key="congestion_predictor",
    model_name="congestion_predictor",
    display_name="Model 2 - Congestion-risk predictor",
    purpose=(
        "Predicts whether a defined congestion event occurs within a future "
        "horizon after the observation window."
    ),
    algorithm="LightGBM binary",
    target="Congestion event in (t, t + horizon]",
    implementation_phase="Phase 5",
    round_allocation="Round 2",
)


class ModelStatus(StrictModel):
    """Public status of one model slot."""

    key: str
    model_name: str
    display_name: str
    purpose: str
    algorithm: str
    target: str
    state: ModelState
    version: str
    artifact_path: str | None
    feature_schema_version: str | None
    calibration_available: bool
    last_inference_at: str | None
    inference_count: int
    implementation_phase: str
    round_allocation: str
    detail: str


def _display_path(path: str | None) -> str | None:
    """The artifact path as shown to clients: relative to the backend, never absolute.

    An absolute path would publish the host's directory layout (and user name)
    through the public status API.
    """
    if not path:
        return None
    parts = Path(path).parts
    if "app" in parts:
        return "/".join(parts[parts.index("app"):])
    return Path(path).name


class ModelRegistry:
    """Reports the real state of both model slots.

    Loading is attempted only when a path is configured. There is no code path
    that fabricates a loaded model.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._paths = {
            MODEL_1.key: settings.traffic_classifier_path,
            MODEL_2.key: settings.congestion_predictor_path,
        }
        self._loaded: dict[str, object] = {}
        self._inference_counts: dict[str, int] = {MODEL_1.key: 0, MODEL_2.key: 0}
        self._last_inference: dict[str, str | None] = {MODEL_1.key: None, MODEL_2.key: None}
        self._load_errors: dict[str, str] = {}
        self._attempt_load()

    def _attempt_load(self) -> None:
        for key, path in self._paths.items():
            if not path:
                continue
            if not os.path.isfile(path):
                self._load_errors[key] = f"Configured artifact not found at '{path}'."
                continue
            if key == MODEL_1.key:
                self._attempt_load_traffic_classifier(path)
            else:
                self._attempt_load_congestion_predictor(path)

    def _attempt_load_congestion_predictor(self, path: str) -> None:
        from ml.model2.features import FEATURE_NAMES, feature_spec_key
        from ml.model2.labels import LabelSpec

        try:
            import lightgbm
        except ImportError as exc:  # pragma: no cover - dependency missing
            self._load_errors[MODEL_2.key] = f"lightgbm is not installed: {exc}"
            return
        meta_path = os.path.join(os.path.dirname(path), "meta.json")
        try:
            with open(meta_path, encoding="utf-8") as handle:
                meta = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            self._load_errors[MODEL_2.key] = f"Could not read artifact metadata: {exc}"
            return
        calibration = meta.get("calibration") or {}
        threshold = meta.get("alarm_threshold")
        problems = []
        if meta.get("status") != "PASSED_OFFLINE":
            problems.append(
                f"status is {meta.get('status')!r}: it did not pass its offline acceptance tests"
            )
        if meta.get("format") != "lightgbm-text":
            problems.append(f"format is {meta.get('format')!r}, expected 'lightgbm-text'")
        features_match = (
            meta.get("features") == FEATURE_NAMES
            and meta.get("feature_spec_key") == feature_spec_key()
        )
        if not features_match:
            problems.append("feature list differs from ml.model2.features")
        if (meta.get("label_spec") or {}).get("key") != LabelSpec().key():
            problems.append("label specification differs from ml.model2.labels.LabelSpec")
        if calibration.get("method") != "platt" or not all(
            isinstance(calibration.get(k), int | float) for k in ("a", "b")
        ):
            problems.append("Platt calibration parameters are missing")
        if not isinstance(threshold, int | float) or not 0.0 < threshold <= 1.0:
            problems.append("no alarm threshold within the false-alarm budget")
        if problems:
            self._load_errors[MODEL_2.key] = (
                "Refusing to load Model 2: " + "; ".join(problems) + "."
            )
            return
        try:
            booster = lightgbm.Booster(model_file=path)
        except Exception as exc:  # noqa: BLE001 - any load failure is reported, not raised
            self._load_errors[MODEL_2.key] = f"Could not load artifact: {exc}"
            return
        if booster.num_feature() != len(FEATURE_NAMES):
            self._load_errors[MODEL_2.key] = (
                f"Artifact expects {booster.num_feature()} features, the code builds "
                f"{len(FEATURE_NAMES)}; refusing to load it."
            )
            return
        self._loaded[MODEL_2.key] = LoadedCongestionPredictor(
            booster=booster,
            meta=meta,
            calibration_a=float(calibration["a"]),
            calibration_b=float(calibration["b"]),
            alarm_threshold=float(threshold),
            horizon_seconds=float(meta.get("horizon_seconds", 5.0)),
        )
        logger.info("Model 2 congestion predictor loaded: version=%s", meta.get("model_version"))

    def _attempt_load_traffic_classifier(self, path: str) -> None:
        from app.models import window_features

        try:
            import lightgbm
        except ImportError as exc:  # pragma: no cover - dependency missing
            self._load_errors[MODEL_1.key] = f"lightgbm is not installed: {exc}"
            return

        meta_path = os.path.join(os.path.dirname(path), "meta.json")
        if not os.path.isfile(meta_path):
            self._load_errors[MODEL_1.key] = f"Artifact metadata not found at '{meta_path}'."
            return
        try:
            with open(meta_path, encoding="utf-8") as handle:
                meta = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            self._load_errors[MODEL_1.key] = f"Could not read artifact metadata: {exc}"
            return

        expected_classes = [c.value for c in window_features.MODEL_CLASSES]
        problems = []
        if meta.get("format") != "lightgbm-text":
            problems.append(f"format is {meta.get('format')!r}, expected 'lightgbm-text'")
        if meta.get("features") != window_features.FEATURE_NAMES:
            problems.append("feature list differs from app.models.window_features.FEATURE_NAMES")
        if meta.get("classes") != expected_classes:
            problems.append("class list differs from app.models.window_features.MODEL_CLASSES")
        temperature = (meta.get("calibration") or {}).get("temperature")
        if not isinstance(temperature, int | float) or temperature <= 0:
            problems.append("calibration temperature is missing or not positive")
        if problems:
            self._load_errors[MODEL_1.key] = (
                "Refusing to load Model 1: " + "; ".join(problems) + "."
            )
            return

        try:
            booster = lightgbm.Booster(model_file=path)
        except Exception as exc:  # noqa: BLE001 - any load failure is reported, not raised
            self._load_errors[MODEL_1.key] = f"Could not load artifact: {exc}"
            return

        if booster.num_feature() != len(window_features.FEATURE_NAMES):
            self._load_errors[MODEL_1.key] = (
                f"Artifact expects {booster.num_feature()} features, the code builds "
                f"{len(window_features.FEATURE_NAMES)}; refusing to load it."
            )
            return

        self._loaded[MODEL_1.key] = LoadedTrafficClassifier(
            booster=booster, meta=meta, temperature=float(temperature),  # type: ignore[arg-type]  # validated above
        )
        logger.info(
            "Model 1 traffic classifier loaded: version=%s classes=%s",
            meta.get("model_version"),
            expected_classes,
        )

    def state(self, key: str) -> ModelState:
        if key in self._loaded:
            return ModelState.READY
        if key in self._load_errors:
            return ModelState.FAILED
        if not self._paths.get(key):
            return ModelState.NOT_CONFIGURED
        return ModelState.NOT_CONFIGURED

    def is_ready(self, key: str) -> bool:
        return self.state(key) is ModelState.READY

    def version(self, key: str) -> str:
        if not self.is_ready(key):
            return NOT_TRAINED_VERSION
        loaded = self._loaded.get(key)
        if isinstance(loaded, LoadedTrafficClassifier | LoadedCongestionPredictor):
            return str(loaded.meta.get("model_version", "unknown"))
        return "unknown"

    def congestion_predictor(self) -> LoadedCongestionPredictor | None:
        """The loaded Model 2 artifact, or ``None`` if it is not ready."""
        loaded = self._loaded.get(MODEL_2.key)
        return loaded if isinstance(loaded, LoadedCongestionPredictor) else None

    def traffic_classifier(self) -> LoadedTrafficClassifier | None:
        """The loaded Model 1 artifact, or ``None`` if it is not ready.

        Kept separate from the generic ``_loaded`` dict so callers get a
        typed object rather than reaching into registry internals.
        """
        loaded = self._loaded.get(MODEL_1.key)
        return loaded if isinstance(loaded, LoadedTrafficClassifier) else None

    def record_inference(self, key: str, timestamp: str) -> None:
        self._inference_counts[key] = self._inference_counts.get(key, 0) + 1
        self._last_inference[key] = timestamp

    def _ready_detail(self, slot: ModelSlot) -> str:
        if slot.key == MODEL_2.key and (predictor := self.congestion_predictor()):
            test = (predictor.meta.get("acceptance") or {})
            return (
                "Artifact loaded. Trained on laboratory (LIVE) runs; passed its offline "
                f"acceptance tests ({', '.join(k for k, v in test.items() if v)}). Predicts "
                f"congestion within {predictor.horizon_seconds:.0f} s, calibrated (Platt); "
                f"alarms at probability {predictor.alarm_threshold:.2f}. Used in Mode 4 on "
                "LIVE data only. See docs/MODEL_2_REPORT.md."
            )
        loaded = self.traffic_classifier() if slot.key == MODEL_1.key else None
        if loaded is None:
            return "Artifact loaded and able to run inference."
        meta = loaded.meta
        dataset = meta.get("dataset", {})
        calibration = meta.get("calibration", {})
        headline = meta.get("headline", {}).get("test", {})
        return (
            "Artifact loaded and running on the observer's window features, in both "
            f"SIMULATION and LIVE. Trained on {dataset.get('source', 'unknown')} data "
            f"({dataset.get('generator', 'unknown generator')}); held-out test macro-F1 "
            f"{headline.get('model_macro_f1', 'n/a')} against "
            f"{headline.get('rules_macro_f1', 'n/a')} for the deterministic rules on the "
            f"same windows. Calibration: {calibration.get('method', 'unknown')}, held-out "
            f"ECE {calibration.get('validation_ece_uncalibrated', 'n/a')}. "
            "See docs/MODEL_1_REPORT.md."
        )

    def status(self, slot: ModelSlot) -> ModelStatus:
        state = self.state(slot.key)
        detail = {
            ModelState.NOT_CONFIGURED: (
                "No trained model has passed its offline acceptance tests yet, so no "
                "artifact is loaded. Design and acceptance rules: docs/ML_SPEC.md. "
                "This model is not producing any prediction."
            ),
            ModelState.FAILED: self._load_errors.get(slot.key, "Artifact could not be loaded."),
            ModelState.READY: self._ready_detail(slot) if state is ModelState.READY else "",
            ModelState.TRAINING: "Training in progress.",
            ModelState.DISABLED: "Disabled by configuration.",
        }[state]

        loaded = self.traffic_classifier() if slot.key == MODEL_1.key else None
        return ModelStatus(
            key=slot.key,
            model_name=slot.model_name,
            display_name=slot.display_name,
            purpose=slot.purpose,
            algorithm=slot.algorithm,
            target=slot.target,
            state=state,
            version=self.version(slot.key),
            artifact_path=_display_path(self._paths.get(slot.key)),
            feature_schema_version=(
                str(loaded.meta.get("features_version"))
                if loaded is not None
                else (FEATURE_SCHEMA_VERSION if slot.key == MODEL_1.key else None)
            ),
            # Calibration was measured on held-out data that neither the model
            # nor the temperature fit saw. That measurement is what makes the
            # probabilities usable as confidence, whether or not scaling was
            # applied.
            calibration_available=loaded is not None,
            last_inference_at=self._last_inference.get(slot.key),
            inference_count=self._inference_counts.get(slot.key, 0),
            implementation_phase=slot.implementation_phase,
            round_allocation=slot.round_allocation,
            detail=detail,
        )

    def all_statuses(self) -> list[ModelStatus]:
        return [self.status(MODEL_1), self.status(MODEL_2)]
