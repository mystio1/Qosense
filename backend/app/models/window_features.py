"""Feature vector for Model 1, built from the observer's feature windows.

This module is the single definition of what Model 1 sees. Training
(``ml/train_model1.py``) and inference (``app/control/classifier.py``) both
call :func:`feature_vector`, so the two can never silently disagree about
which number sits in which column.

Why these features
------------------
Every feature is computed by the M1 observer from quantities that both data
modes actually measure: per-tick byte and packet counts. In ``SIMULATION``
they come from the simulator; in ``LIVE`` from the kernel's own per-flow
counters. Nothing here needs per-packet capture, so the model runs in both
modes.

Deliberately excluded
---------------------
``flow_duration_ms``
    Time since the flow was first seen. In any scripted scenario that is
    mostly a function of *when the scenario started the flow*, not of how
    the flow behaves, so a model could learn scenario timing instead of
    traffic behaviour. Excluded to remove that shortcut.
``up_bytes``, ``down_bytes``, ``up_packets``, ``down_packets``
    Per-window totals. Over a fixed window they restate
    ``bytes_per_second`` and ``packets_per_second`` split by direction,
    which ``is_upload`` already carries. Excluded as redundant.
Ports, addresses, flow identifiers, scenario names, ground-truth labels
    Never features. The raw port in particular would let a model memorise
    the lab's port plan rather than learn behaviour.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from app.domain.enums import Direction, Protocol, TrafficClass
from app.domain.metrics import FEATURE_SCHEMA_VERSION, FlowFeatureWindow

MODEL_FEATURES_VERSION = "model1-window-features-v1"

# Column order is part of the artifact contract. The registry refuses to load
# an artifact whose recorded feature list differs from this one.
FEATURE_NAMES: list[str] = [
    "mean_packet_bytes",
    "std_packet_bytes",
    "min_packet_bytes",
    "max_packet_bytes",
    "mean_interarrival_ms",
    "std_interarrival_ms",
    "packets_per_second",
    "bytes_per_second",
    "burst_count",
    "active_time_ratio",
    "is_upload",
    "is_udp",
]

# The classes Model 1 is trained to output. UNKNOWN is not a trained class:
# no generator produces "unknown" traffic to learn from. It is produced after
# inference, when the calibrated top-class probability is below the
# acceptance threshold.
MODEL_CLASSES: list[TrafficClass] = [
    TrafficClass.INTERACTIVE,
    TrafficClass.GAMING_LIKE,
    TrafficClass.STREAMING_LIKE,
    TrafficClass.BULK,
    TrafficClass.WEB_VOICE,
]


class FeatureError(ValueError):
    """A window that cannot be turned into a valid feature row."""


def feature_vector(window: FlowFeatureWindow) -> list[float]:
    """One row, in ``FEATURE_NAMES`` order.

    Raises :class:`FeatureError` for a window on a different observer schema
    or with a non-finite value, rather than handing the model a row it was
    never trained on.
    """
    if window.feature_schema_version != FEATURE_SCHEMA_VERSION:
        raise FeatureError(
            f"Window uses observer schema '{window.feature_schema_version}'; "
            f"Model 1 expects '{FEATURE_SCHEMA_VERSION}'."
        )
    f = window.features
    row = [
        float(f.mean_packet_bytes),
        float(f.std_packet_bytes),
        float(f.min_packet_bytes),
        float(f.max_packet_bytes),
        float(f.mean_interarrival_ms),
        float(f.std_interarrival_ms),
        float(f.packets_per_second),
        float(f.bytes_per_second),
        float(f.burst_count),
        float(f.active_time_ratio),
        1.0 if window.direction is Direction.UPLOAD else 0.0,
        1.0 if window.protocol is Protocol.UDP else 0.0,
    ]
    if not all(math.isfinite(v) for v in row):
        raise FeatureError("Window contains a non-finite feature value.")
    return row


def feature_matrix(windows: Sequence[FlowFeatureWindow]) -> np.ndarray:
    return np.asarray([feature_vector(w) for w in windows], dtype=np.float64).reshape(
        -1, len(FEATURE_NAMES)
    )


def softmax_with_temperature(raw_scores: np.ndarray, temperature: float) -> np.ndarray:
    """Calibrated class probabilities from the model's raw multiclass scores.

    Temperature scaling divides every logit by one fitted constant. It changes
    how confident the probabilities are, never which class ranks first.
    """
    if temperature <= 0 or not math.isfinite(temperature):
        raise ValueError("Temperature must be a positive finite number.")
    scaled = np.asarray(raw_scores, dtype=np.float64) / temperature
    scaled = scaled - scaled.max(axis=-1, keepdims=True)
    exp = np.exp(scaled)
    return exp / exp.sum(axis=-1, keepdims=True)
