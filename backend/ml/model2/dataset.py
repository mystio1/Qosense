"""Turn recorded LIVE runs into Model 2's per-tick table.

Two sources per run, kept apart as the recommendation requires:

* **Observable**: the controller's own per-tick snapshot, taken from the run's
  recording (``app/replay/recording.py``). Features come only from here.
* **Privileged**: what only the emulator knows, such as the provider's queues
  and the configured link rate. It defines labels and is never a feature.

A run whose two tables do not line up tick for tick is refused rather than
silently misaligned.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ml.model2.features import build_all
from ml.model2.labels import Episode, LabelSpec, TickEvidence, WindowLabel, label_run

USABLE_CAPACITY = ("GOOD", "LOW_CONFIDENCE")  # the controller's own rule


def _direction(snapshot: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    for entry in snapshot.get("per_direction") or []:
        if entry.get("direction") == name:
            return entry
    return {}


def observable_rows(frames: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One row per tick from recorded frames, using controller-visible values only."""
    rows: list[dict[str, Any]] = []
    for frame in frames:
        snapshot = (frame.get("view") or {}).get("latest_snapshot")
        if not snapshot:
            continue
        down, up = _direction(snapshot, "DOWNLOAD"), _direction(snapshot, "UPLOAD")
        rows.append({
            "elapsed_seconds": snapshot.get("elapsed_seconds"),
            "added_delay_ms": snapshot.get("added_delay_ms"),
            "jitter_ms": snapshot.get("jitter_ms"),
            "packet_loss_percent": snapshot.get("packet_loss_percent"),
            "active_flows": snapshot.get("active_flows"),
            "usable_capacity_mbps": snapshot.get("usable_capacity_mbps"),
            "capacity_usable": (
                snapshot.get("usable_capacity_mbps") is not None
                and snapshot.get("capacity_quality") in USABLE_CAPACITY
            ),
            "down_offered_mbps": down.get("offered_mbps"),
            "down_served_mbps": down.get("served_mbps"),
            "up_offered_mbps": up.get("offered_mbps"),
            "up_served_mbps": up.get("served_mbps"),
            "down_gateway_queue_percent": down.get("queue_occupancy_percent"),
            "up_gateway_queue_percent": up.get("queue_occupancy_percent"),
            "down_dropped_packets": down.get("dropped_packets"),
            "policy_id": snapshot.get("policy_id"),
            "shaping_installed": snapshot.get("policy_id") is not None,
        })
    return rows


def _percent(queue: Mapping[str, Any] | None, limit: float | None) -> float | None:
    if not queue or not limit:
        return None
    packets = queue.get("queue_packets")
    return None if packets is None else float(packets) / float(limit) * 100.0


def _ratio(served: float | None, configured: float | None) -> float | None:
    if served is None or not configured:
        return None
    return float(served) / float(configured)


def evidence_rows(
    observable: Sequence[Mapping[str, Any]],
    privileged: Sequence[Mapping[str, Any]],
    *,
    max_skew_seconds: float = 0.5,
) -> list[TickEvidence]:
    """Join the two tables tick by tick into what the labeller may use.

    ``privileged`` rows carry ``elapsed_seconds``, the provider's queues
    (``bottleneck_download``/``bottleneck_upload`` with ``queue_packets``),
    ``queue_limit_packets`` and the configured ``download_mbps``/``upload_mbps``
    in force at that tick.
    """
    if len(observable) != len(privileged):
        raise ValueError(
            f"Observable and privileged tables differ in length "
            f"({len(observable)} against {len(privileged)}); refusing to align them."
        )
    out: list[TickEvidence] = []
    for t, (seen, hidden) in enumerate(zip(observable, privileged, strict=True)):
        a, b = seen.get("elapsed_seconds"), hidden.get("elapsed_seconds")
        if a is None or b is None or abs(float(a) - float(b)) > max_skew_seconds:
            raise ValueError(f"Tick {t}: observable at {a} s, privileged at {b} s.")
        limit = hidden.get("queue_limit_packets")
        out.append(TickEvidence(
            added_delay_ms=seen.get("added_delay_ms"),
            down_utilisation=_ratio(seen.get("down_served_mbps"), hidden.get("download_mbps")),
            up_utilisation=_ratio(seen.get("up_served_mbps"), hidden.get("upload_mbps")),
            down_bottleneck_queue_percent=_percent(hidden.get("bottleneck_download"), limit),
            up_bottleneck_queue_percent=_percent(hidden.get("bottleneck_upload"), limit),
            down_gateway_queue_percent=seen.get("down_gateway_queue_percent"),
            up_gateway_queue_percent=seen.get("up_gateway_queue_percent"),
        ))
    return out


@dataclass
class RunTable:
    run_id: str
    features: list[dict[str, float]]
    episodes: list[Episode]
    labels: dict[int, list[WindowLabel]]
    label_spec_key: str


def build_run_table(
    run_id: str,
    frames: Sequence[Mapping[str, Any]],
    privileged: Sequence[Mapping[str, Any]],
    spec: LabelSpec,
) -> RunTable:
    observable = observable_rows(frames)
    _, episodes, labels = label_run(evidence_rows(observable, privileged), spec)
    return RunTable(run_id, build_all(observable), episodes, labels, spec.key())


def privileged_rows(sidecar: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Rows for :func:`evidence_rows` from a recording's privileged sidecar."""
    rows: list[dict[str, Any]] = []
    for record in sidecar:
        truth = record.get("emulator_truth") or {}
        queues = truth.get("queues") or {}
        link = truth.get("link") or {}
        rows.append({
            "elapsed_seconds": record.get("elapsed_seconds"),
            "queue_limit_packets": link.get("queue_limit_packets"),
            "download_mbps": link.get("download_mbps"),
            "upload_mbps": link.get("upload_mbps"),
            "bottleneck_download": queues.get("bottleneck_download"),
            "bottleneck_upload": queues.get("bottleneck_upload"),
        })
    return rows


def load_run(recordings_dir: Path, recording_name: str) -> tuple[list[dict[str, Any]],
                                                                    list[dict[str, Any]]]:
    """Frames and privileged sidecar records of one recorded run."""
    stem = recording_name.removesuffix(".jsonl.gz")
    with gzip.open(recordings_dir / f"{stem}.jsonl.gz", "rt", encoding="utf-8") as handle:
        frames = [r for r in (json.loads(line) for line in handle) if r["kind"] == "frame"]
    with gzip.open(recordings_dir / f"{stem}.privileged.jsonl.gz", "rt", encoding="utf-8") as h:
        sidecar = [json.loads(line) for line in h]
    return frames, sidecar
