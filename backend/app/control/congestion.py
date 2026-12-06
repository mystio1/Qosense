"""M3B - future congestion-risk prediction (Model 2).

Model 2 is a separately trained LightGBM binary classifier (``ml/model2``). It
answers one question each tick: will a congestion event start within the next
``horizon`` seconds? Without a loaded artifact that passed its offline tests,
every call returns ``risk_band = UNAVAILABLE`` and ``decision = IGNORED``.

Rules enforced here rather than stated only as comments:

* A prediction describes a future event in ``(t, t + horizon]``. The currently
  measured state lives in ``MetricsSnapshot.congestion_state`` and is computed
  from measurements alone. Nothing copies one into the other.
* A prediction is advisory. It reaches the policy engine as one input among
  several and cannot bypass the Safety Guard.
* Features are built by the same code that built the training data
  (``ml.model2.dataset.observable_rows`` and ``ml.model2.features``), from the
  same snapshot the recorder stores, so training and inference cannot drift.
* It runs only in Mode 4 and only on ``LIVE`` data: the model was trained on
  the laboratory, and the simulator's physics differ.
"""

from __future__ import annotations

import math
import time
from collections import deque
from datetime import datetime

from app.domain.enums import DataMode, ExperimentMode, PredictionDecision, RiskBand
from app.domain.metrics import CongestionPrediction, MetricsSnapshot
from app.models.registry import MODEL_2, ModelRegistry

# Feature windows reach back 10 s; "seconds since the policy changed" is
# capped at 120 s, so 125 s of history gives exactly the training features.
HISTORY_SECONDS = 125.0
# ELEVATED is shown in the interface only; only HIGH (an alarm) can act.
ELEVATED_FRACTION_OF_ALARM = 0.5


class CongestionPredictor:
    """Model 2 inference for one experiment, or an explicit unavailability record."""

    def __init__(
        self,
        registry: ModelRegistry,
        mode: ExperimentMode | None = None,
        data_mode: DataMode | None = None,
    ) -> None:
        self._registry = registry
        self._mode = mode
        self._data_mode = data_mode
        self._rows: deque[dict] = deque()
        self._latest: CongestionPrediction | None = None

    @property
    def is_available(self) -> bool:
        return self._registry.is_ready(MODEL_2.key)

    @property
    def active(self) -> bool:
        """Whether this run uses Model 2 at all."""
        return (
            self.is_available
            and self._mode is ExperimentMode.FULL_QOSENSE
            and self._data_mode is DataMode.LIVE
        )

    def _unavailable(self, experiment_id: str, reason: str) -> CongestionPrediction:
        return CongestionPrediction(
            experiment_id=experiment_id,
            model_version=self._registry.version(MODEL_2.key),
            prediction_horizon_seconds=None,
            congestion_probability=None,
            risk_band=RiskBand.UNAVAILABLE,
            decision=PredictionDecision.IGNORED,
            reason=reason,
            inference_ms=None,
        )

    def observe(self, experiment_id: str, snapshot: MetricsSnapshot) -> CongestionPrediction:
        """Add this tick's snapshot and predict from ticks up to and including it."""
        if not self.active:
            self._latest = None
            return self.predict_congestion(experiment_id)
        from ml.model2.dataset import observable_rows
        from ml.model2.features import FEATURE_NAMES, build_features

        started = time.perf_counter()
        row = observable_rows([{"view": {"latest_snapshot": snapshot.model_dump(mode="json")}}])
        if not row:
            return self.predict_congestion(experiment_id)
        self._rows.append(row[0])
        now = snapshot.elapsed_seconds
        while self._rows and now - float(self._rows[0]["elapsed_seconds"]) > HISTORY_SECONDS:
            self._rows.popleft()
        rows = list(self._rows)
        features = build_features(rows, len(rows) - 1)

        loaded = self._registry.congestion_predictor()
        assert loaded is not None  # active implies loaded
        vector = [[float(features.get(name, math.nan)) for name in FEATURE_NAMES]]
        raw = float(loaded.booster.predict(vector)[0])
        clipped = min(1 - 1e-6, max(1e-6, raw))
        logit = math.log(clipped / (1 - clipped))
        probability = 1.0 / (
            1.0 + math.exp(-(loaded.calibration_a * logit + loaded.calibration_b))
        )
        if probability >= loaded.alarm_threshold:
            band = RiskBand.HIGH
        elif probability >= loaded.alarm_threshold * ELEVATED_FRACTION_OF_ALARM:
            band = RiskBand.ELEVATED
        else:
            band = RiskBand.LOW
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        self._registry.record_inference(MODEL_2.key, snapshot.timestamp.isoformat())
        self._latest = CongestionPrediction(
            experiment_id=experiment_id,
            model_version=self._registry.version(MODEL_2.key),
            window_start=None,
            window_end=snapshot.timestamp,
            prediction_horizon_seconds=loaded.horizon_seconds,
            congestion_probability=round(probability, 4),
            risk_band=band,
            decision=(
                PredictionDecision.USED if band is RiskBand.HIGH else PredictionDecision.IGNORED
            ),
            reason=(
                "ALARM: congestion predicted within the horizon"
                if band is RiskBand.HIGH
                else "Below the alarm threshold"
            ),
            inference_ms=round(elapsed_ms, 3),
        )
        return self._latest

    def predict_congestion(
        self,
        experiment_id: str,
        window_start: datetime | None = None,
        window_end: datetime | None = None,
    ) -> CongestionPrediction:
        """The latest prediction, or an explicit unavailability record."""
        if not self.is_available:
            return self._unavailable(experiment_id, "MODEL_NOT_READY")
        if self._mode is not ExperimentMode.FULL_QOSENSE:
            return self._unavailable(experiment_id, "NOT_USED_IN_THIS_MODE")
        if self._data_mode is not DataMode.LIVE:
            return self._unavailable(experiment_id, "TRAINED_ON_LABORATORY_DATA_ONLY")
        if self._latest is None:
            return self._unavailable(experiment_id, "NO_MEASUREMENT_YET")
        return self._latest
