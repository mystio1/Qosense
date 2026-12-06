"""REPLAY: a recorded LIVE run played back for review.

A replay re-publishes a recording's events in their original order and
timing, and serves the state the REST interface showed at each moment. It
computes nothing and applies nothing. Every event and every served value
carries the ``REPLAY`` data mode, including values that were ``LIVE`` when
recorded, so a replay can never be mistaken for a measurement being taken now.

A recorded ``APPLIED`` stays ``APPLIED``: it is the record of a real Linux
read-back taken at recording time. Its ``REPLAY`` data mode is what tells the
interface to present it as such.
"""

from __future__ import annotations

import itertools
import time
from datetime import UTC, datetime
from typing import Any

from app.domain.enums import (
    DataMode,
    Direction,
    EventSeverity,
    EventType,
    ExperimentStatus,
    PolicyProfile,
)
from app.domain.experiment import ExperimentReport, ExperimentState
from app.domain.metrics import (
    CapacityEstimate,
    ClassificationResult,
    CongestionPrediction,
    FlowState,
    MetricsSnapshot,
)
from app.domain.policy import ClassAllocation, IntentLease, PolicyHistoryEntry, PolicyProposal
from app.domain.topology import Topology
from app.replay.recording import HISTORY_UPSERTS, Recording
from app.runtime.event_bus import EventBus

_replay_counter = itertools.count(1)

REPLAY_TICK_SECONDS = 0.2
MAX_SPEED = 8.0


class ReplayReadOnly(RuntimeError):
    """A replay shows what happened; it cannot be changed."""


def relabel(value: Any, old_id: str, new_id: str) -> Any:
    """Mark recorded values as replayed: LIVE → REPLAY, old run id → replay id."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key == "data_mode" and item == DataMode.LIVE.value:
                out[key] = DataMode.REPLAY.value
            elif key == "experiment_id" and item == old_id:
                out[key] = new_id
            else:
                out[key] = relabel(item, old_id, new_id)
        return out
    if isinstance(value, list):
        return [relabel(item, old_id, new_id) for item in value]
    return value


class _Watchdog:
    def __init__(self, view: dict[str, Any]) -> None:
        stamp = view.get("last_heartbeat")
        self.last_heartbeat = datetime.fromisoformat(stamp) if stamp else None
        self.alert_count = int(view.get("alert_count") or 0)


class _Capacity:
    def __init__(self, estimate: dict[str, Any] | None) -> None:
        self._estimate = estimate

    def current(self, now: datetime | None = None) -> CapacityEstimate | None:
        return CapacityEstimate.model_validate(self._estimate) if self._estimate else None


class _Predictor:
    def __init__(self, prediction: dict[str, Any] | None) -> None:
        self._prediction = prediction

    def predict_congestion(self, experiment_id: str, *args: Any, **kwargs: Any) -> Any:
        return CongestionPrediction.model_validate(self._prediction)


class _Enforcer:
    def __init__(self, allocations: list[dict[str, Any]], policy_id: str | None) -> None:
        self.installed_allocations = [ClassAllocation.model_validate(a) for a in allocations]
        self.installed_policy_id = policy_id


class _Intents:
    def __init__(self, leases: list[dict[str, Any]]) -> None:
        self._leases = [IntentLease.model_validate(lease) for lease in leases]

    def all_leases(self) -> list[IntentLease]:
        return list(self._leases)

    def active(self) -> list[IntentLease]:
        return [lease for lease in self._leases if lease.status.value == "ACTIVE"]

    def create(self, **kwargs: Any) -> IntentLease:
        raise ReplayReadOnly("A replay cannot be given a priority lease.")

    def cancel(self, intent_id: str) -> IntentLease:
        raise ReplayReadOnly("A replay cannot be changed.")


class ReplayRuntime:
    """Plays one recording. Driven by the experiment manager's tick loop."""

    data_mode = DataMode.REPLAY
    live = False

    def __init__(self, recording: Recording, bus: EventBus, speed: float = 1.0) -> None:
        if not recording.complete:
            raise ValueError(
                f"Recording '{recording.recording_id}' was interrupted and cannot be replayed."
            )
        self.recording = recording
        self.bus = bus
        self.speed = min(max(float(speed), 0.25), MAX_SPEED)
        self.experiment_id = f"replay-{next(_replay_counter):04d}"
        self.source_id = str(recording.header.get("experiment_id"))
        self.tick_seconds = REPLAY_TICK_SECONDS
        self.status = ExperimentStatus.CREATED

        self._index = 0
        self._position = 0.0  # seconds into the recording
        self._resumed_at: float | None = None  # monotonic time playback last (re)started
        self._played_before_resume = 0.0
        self._ticks = 0
        self._started_at: datetime | None = None
        self._stopped_at: datetime | None = None

        first_view = self._relabel(
            next((r["view"] for r in recording.records if r["kind"] == "frame"), {})
        )
        first_view.pop(HISTORY_UPSERTS, None)
        self._view: dict[str, Any] = dict(first_view)
        self._view["latest_snapshot"] = None  # nothing has been replayed yet
        # Policy history rebuilt from upserts, in the order proposals were made.
        self._history: dict[str, dict[str, Any]] = {}
        self.topology = Topology.model_validate(self._relabel(recording.header["topology"]))

    # -- helpers ---------------------------------------------------------

    def _relabel(self, value: Any) -> Any:
        return relabel(value, self.source_id, self.experiment_id)

    @property
    def notice(self) -> str:
        return (
            f"Replay of {self.recording.header.get('data_mode', 'LIVE')} experiment "
            f"{self.source_id}, recorded {self.recording.header.get('recorded_at', '')} on the "
            "Linux laboratory. Nothing is measured or applied now: every value and decision "
            "shown is the record, and 'applied' means applied and read back at recording time."
        )

    def _publish(
        self,
        event_type: EventType,
        payload: dict[str, Any],
        summary: str,
        severity: EventSeverity = EventSeverity.INFO,
    ) -> None:
        self.bus.publish(
            event_type=event_type,
            experiment_id=self.experiment_id,
            data_mode=DataMode.REPLAY,
            payload=payload,
            summary=summary,
            severity=severity,
        )

    # -- lifecycle -------------------------------------------------------

    def start(self) -> None:
        if self.status in (ExperimentStatus.RUNNING, ExperimentStatus.COMPLETED,
                           ExperimentStatus.STOPPED):
            return
        self.status = ExperimentStatus.RUNNING
        self._started_at = self._started_at or datetime.now(UTC)
        self._resumed_at = time.monotonic()
        self._publish(
            EventType.EXPERIMENT_STATUS,
            {"status": self.status.value, "state": self.state().model_dump(mode="json")},
            self.notice,
            EventSeverity.WARNING,
        )

    def pause(self) -> None:
        if self.status is not ExperimentStatus.RUNNING:
            return
        self._advance_clock()
        self._resumed_at = None
        self.status = ExperimentStatus.PAUSED
        self._publish(EventType.EXPERIMENT_STATUS, {"status": self.status.value},
                      "Replay paused.")

    def resume(self) -> None:
        if self.status is not ExperimentStatus.PAUSED:
            return
        self.status = ExperimentStatus.RUNNING
        self._resumed_at = time.monotonic()
        self._publish(EventType.EXPERIMENT_STATUS, {"status": self.status.value},
                      "Replay resumed.")

    def stop(self, completed: bool = False) -> None:
        if self.status in (ExperimentStatus.STOPPED, ExperimentStatus.COMPLETED):
            return
        self._advance_clock()
        self._resumed_at = None
        self.status = ExperimentStatus.COMPLETED if completed else ExperimentStatus.STOPPED
        self._stopped_at = datetime.now(UTC)
        if not completed:
            self._publish(EventType.EXPERIMENT_STATUS, {"status": self.status.value},
                          "Replay stopped.")

    def _advance_clock(self) -> None:
        if self._resumed_at is not None:
            now = time.monotonic()
            self._played_before_resume += (now - self._resumed_at) * self.speed
            self._resumed_at = now
        self._position = self._played_before_resume

    # -- playback --------------------------------------------------------

    def tick(self) -> None:
        if self.status is not ExperimentStatus.RUNNING:
            return
        self._ticks += 1
        self._advance_clock()
        records = self.recording.records
        while self._index < len(records) and records[self._index]["t"] <= self._position:
            self._play(records[self._index])
            self._index += 1
        if self._index >= len(records):
            self._position = self.recording.duration_seconds
            self.stop(completed=True)

    def _play(self, record: dict[str, Any]) -> None:
        if record["kind"] == "frame":
            view = self._relabel(record["view"])
            for entry in view.pop(HISTORY_UPSERTS, None) or []:
                self._history[entry["proposal"]["policy_id"]] = entry
            self._view.update(view)
            return
        event = record["event"]
        self._publish(
            EventType(event["type"]),
            self._relabel(event.get("payload") or {}),
            f"[Recorded] {event.get('summary', '')}",
            EventSeverity(event.get("severity", EventSeverity.INFO.value)),
        )

    # -- the REST-visible state ------------------------------------------

    def _footer(self) -> dict[str, Any]:
        footer = self.recording.footer
        if footer is None:
            raise ValueError(f"Recording {self.experiment_id!r} has no footer; it was interrupted.")
        return footer

    def state(self) -> ExperimentState:
        recorded = self._view.get("state") or self._relabel(self._footer()["state"])
        return ExperimentState.model_validate(
            {
                **recorded,
                "status": self.status.value,
                "started_at": self._started_at.isoformat() if self._started_at else None,
                "stopped_at": self._stopped_at.isoformat() if self._stopped_at else None,
                "elapsed_seconds": round(self._position, 3),
                "tick_count": self._ticks,
                "event_count": self._index,
                "last_sequence": self.bus.peek_sequence(self.experiment_id),
                "notes": [self.notice, *recorded.get("notes", [])],
            }
        )

    def report(self) -> ExperimentReport:
        report = self._relabel(self._footer()["report"])
        report["limitations"] = [self.notice, *report.get("limitations", [])]
        return ExperimentReport.model_validate(report)

    @property
    def config(self) -> Any:
        return self.state().config

    @property
    def latest_snapshot(self) -> MetricsSnapshot | None:
        snapshot = self._view.get("latest_snapshot")
        return MetricsSnapshot.model_validate(snapshot) if snapshot else None

    @property
    def flow_states(self) -> dict[str, FlowState]:
        return {
            k: FlowState.model_validate(v) for k, v in (self._view.get("flow_states") or {}).items()
        }

    @property
    def classifications(self) -> dict[str, ClassificationResult]:
        return {
            k: ClassificationResult.model_validate(v)
            for k, v in (self._view.get("classifications") or {}).items()
        }

    @property
    def capacity(self) -> dict[Direction, _Capacity]:
        estimates = self._view.get("capacity") or {}
        return {d: _Capacity(estimates.get(d.value)) for d in Direction}

    @property
    def congestion_predictor(self) -> _Predictor:
        return _Predictor(self._view.get("prediction"))

    @property
    def current_profile(self) -> PolicyProfile | None:
        value = self._view.get("current_profile")
        return PolicyProfile(value) if value else None

    @property
    def current_proposal(self) -> PolicyProposal | None:
        value = self._view.get("current_proposal")
        return PolicyProposal.model_validate(value) if value else None

    @property
    def enforcer(self) -> _Enforcer:
        return _Enforcer(
            self._view.get("installed_allocations") or [], self._view.get("installed_policy_id")
        )

    @property
    def intents(self) -> _Intents:
        return _Intents(self._view.get("intents") or [])

    @property
    def policy_history(self) -> list[PolicyHistoryEntry]:
        return [
            PolicyHistoryEntry.model_validate(e) for e in list(self._history.values())[-40:]
        ]

    @property
    def corrections(self) -> dict[str, dict[str, Any]]:
        return dict(self._view.get("corrections") or {})

    @property
    def watchdog(self) -> _Watchdog:
        return _Watchdog(self._view.get("watchdog") or {})

    def known_targets(self) -> set[str]:
        return set()

    def correct_flow(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise ReplayReadOnly("A replay cannot be corrected.")

    def cancel_correction(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise ReplayReadOnly("A replay cannot be corrected.")
