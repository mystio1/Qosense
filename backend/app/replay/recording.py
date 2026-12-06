"""Recordings of LIVE experiments, for REPLAY.

A recording is everything the dashboard saw during one real laboratory run:
every event in order, and after each tick the state the REST interface would
have returned at that moment. Replaying it shows exactly what happened, with
nothing recomputed and nothing invented.

Format ``qosense-recording-v2``: gzip-compressed JSON lines.

* ``{"kind": "header", ...}``: what was recorded, when, and the topology.
* ``{"kind": "event", "t": s, "event": {...}}``: an event as published.
* ``{"kind": "frame", "t": s, "view": {...}}``: REST-visible state after a
  tick. Keys whose value has not changed since the previous frame are left
  out; a reader merges frames in order. The policy history is recorded as
  ``policy_history_upserts``: only entries that are new or changed, keyed by
  policy id, because rewriting the whole history on every change made it
  nearly nine-tenths of a recording.
* ``{"kind": "footer", "state": {...}, "report": {...}}``: the end of the run.

A recording without a footer was interrupted. It is listed but cannot be
replayed, because its report and its end are unknown.
"""

from __future__ import annotations

import contextlib
import gzip
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.domain.enums import Direction

logger = logging.getLogger("qosense.replay")

FORMAT = "qosense-recording-v2"
HISTORY = "policy_history"
HISTORY_UPSERTS = "policy_history_upserts"
SUFFIX = ".jsonl.gz"
RECORDING_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")


def recording_id_for(experiment_id: str, scenario_id: str, mode: str, at: datetime) -> str:
    return f"{at:%Y%m%dt%H%M%Sz}-{scenario_id}-{mode}-{experiment_id}".lower()


def runtime_view(runtime: Any) -> dict[str, Any]:
    """The state the REST interface serves for this run, as JSON values."""
    return {
        "state": runtime.state().model_dump(mode="json"),
        "latest_snapshot": (
            runtime.latest_snapshot.model_dump(mode="json") if runtime.latest_snapshot else None
        ),
        "flow_states": {k: v.model_dump(mode="json") for k, v in runtime.flow_states.items()},
        "classifications": {
            k: v.model_dump(mode="json") for k, v in runtime.classifications.items()
        },
        "capacity": {
            d.value: runtime.capacity[d].current().model_dump(mode="json") for d in Direction
        },
        "prediction": runtime.congestion_predictor.predict_congestion(
            runtime.experiment_id
        ).model_dump(mode="json"),
        "current_profile": runtime.current_profile.value if runtime.current_profile else None,
        "current_proposal": (
            runtime.current_proposal.model_dump(mode="json") if runtime.current_proposal else None
        ),
        "installed_allocations": [
            a.model_dump(mode="json") for a in runtime.enforcer.installed_allocations
        ],
        "installed_policy_id": runtime.enforcer.installed_policy_id,
        "intents": [lease.model_dump(mode="json") for lease in runtime.intents.all_leases()],
        "policy_history": [e.model_dump(mode="json") for e in runtime.policy_history[-40:]],
        "corrections": json.loads(json.dumps(runtime.corrections, default=str)),
        "watchdog": {
            "last_heartbeat": (
                runtime.watchdog.last_heartbeat.isoformat()
                if runtime.watchdog.last_heartbeat
                else None
            ),
            "alert_count": runtime.watchdog.alert_count,
        },
    }


PRIVILEGED_SUFFIX = ".privileged.jsonl.gz"


class PrivilegedRecorder:
    """Emulator truth per tick, beside a recording: Model 2 labels only.

    The provider's queues and the link configured at each tick, as the
    laboratory agent reports them. Kept in its own file so replay never serves
    it (its name is not a valid recording id) and nothing in the controller
    reads it. A write error stops this file only.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file: Any = gzip.open(self.path, "wt", encoding="utf-8")  # noqa: SIM115
        self.closed = False

    def tick(self, elapsed_seconds: float, truth: dict[str, Any] | None) -> None:
        if self.closed:
            return
        record = {"elapsed_seconds": round(elapsed_seconds, 3), "emulator_truth": truth}
        try:
            self._file.write(json.dumps(record, separators=(",", ":"), default=str) + chr(10))
        except Exception:  # noqa: BLE001 - never break the run
            logger.exception("privileged recording %s failed", self.path.name)
            self.close()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        with contextlib.suppress(Exception):
            self._file.close()


class RunRecorder:
    """Writes one recording as the run happens.

    Any write error disables the recorder and is logged; it never reaches the
    experiment. A run is worth more than its recording.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Held open for the whole run and closed in close(); a context
        # manager cannot span the run's ticks.
        self._file: Any = gzip.open(self.path, "wt", encoding="utf-8")  # noqa: SIM115
        self._last_view: dict[str, str] = {}
        self._last_history: dict[str, str] = {}
        self.closed = False

    def _write(self, record: dict[str, Any]) -> None:
        if self.closed:
            return
        try:
            self._file.write(json.dumps(record, separators=(",", ":"), default=str) + "\n")
        except Exception:  # noqa: BLE001 - never break the run
            logger.exception("recording %s failed; recording stopped", self.path.name)
            self._abandon()

    def header(self, **fields: Any) -> None:
        self._write({"kind": "header", "format": FORMAT, **fields})

    def event(self, t: float, event: dict[str, Any]) -> None:
        self._write({"kind": "event", "t": round(t, 3), "event": event})

    def frame(self, t: float, view: dict[str, Any]) -> None:
        view = dict(view)
        history = view.pop(HISTORY, None)
        changed: dict[str, Any] = {}
        if history:
            upserts = []
            for entry in history:
                policy_id = entry["proposal"]["policy_id"]
                encoded = json.dumps(entry, sort_keys=True, default=str)
                if self._last_history.get(policy_id) != encoded:
                    upserts.append(entry)
                    self._last_history[policy_id] = encoded
            if upserts:
                changed[HISTORY_UPSERTS] = upserts
        for key, value in view.items():
            encoded = json.dumps(value, sort_keys=True, default=str)
            if self._last_view.get(key) != encoded:
                changed[key] = value
                self._last_view[key] = encoded
        self._write({"kind": "frame", "t": round(t, 3), "view": changed})

    def close(self, **footer: Any) -> None:
        if self.closed:
            return
        self._write({"kind": "footer", **footer})
        try:
            self._file.close()
        except Exception:  # noqa: BLE001
            logger.exception("closing recording %s failed", self.path.name)
        self.closed = True

    def _abandon(self) -> None:
        self.closed = True
        with contextlib.suppress(Exception):
            self._file.close()


@dataclass
class Recording:
    """A recording read back from disk."""

    recording_id: str
    path: Path
    curated: bool
    header: dict[str, Any]
    records: list[dict[str, Any]] = field(default_factory=list)
    footer: dict[str, Any] | None = None

    @property
    def complete(self) -> bool:
        return self.footer is not None

    @property
    def duration_seconds(self) -> float:
        return max((r["t"] for r in self.records), default=0.0)

    def summary(self) -> dict[str, Any]:
        config = self.header.get("config") or {}
        return {
            "recording_id": self.recording_id,
            "curated": self.curated,
            "complete": self.complete,
            "source_experiment_id": self.header.get("experiment_id"),
            "source_data_mode": self.header.get("data_mode"),
            "recorded_at": self.header.get("recorded_at"),
            "scenario_id": config.get("scenario_id"),
            "scenario_name": config.get("scenario_name"),
            "mode": config.get("mode"),
            "duration_seconds": round(self.duration_seconds, 1),
            "event_count": sum(1 for r in self.records if r["kind"] == "event"),
        }


def load(path: Path, recording_id: str, curated: bool) -> Recording:
    """Read a recording. A truncated file yields what was written before the cut."""
    header: dict[str, Any] | None = None
    records: list[dict[str, Any]] = []
    footer: dict[str, Any] | None = None
    try:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                record = json.loads(line)
                kind = record.get("kind")
                if kind == "header":
                    header = record
                elif kind in ("event", "frame"):
                    records.append(record)
                elif kind == "footer":
                    footer = record
    except (EOFError, OSError, json.JSONDecodeError) as exc:
        logger.warning("recording %s is truncated or damaged: %s", path.name, exc)
    if header is None or header.get("format") != FORMAT:
        raise ValueError(f"{path.name} is not a {FORMAT} recording.")
    return Recording(recording_id, path, curated, header, records, footer)


# The recorder writes compact JSON, so a record's kind and time sit at the very
# start of its line and can be read without parsing the rest.
_TIMED_LINE = re.compile(r'^\{"kind":"(?:event|frame)","t":(-?[0-9.]+(?:[eE][-+]?[0-9]+)?)')
_EVENT_PREFIX = '{"kind":"event"'
_FOOTER_PREFIX = '{"kind":"footer"'
# Full recordings held at once: only those being replayed need their records.
_LOADED_LIMIT = 8


def summarise(path: Path, recording_id: str, curated: bool) -> dict[str, Any]:
    """A recording's summary without keeping its records.

    Gives the same values as ``load(...).summary()``. Lines not in the
    recorder's compact form are parsed in full, so nothing is guessed.
    """
    header: dict[str, Any] | None = None
    duration = 0.0
    events = 0
    complete = False
    try:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                if header is None:
                    record = json.loads(line)
                    if record.get("kind") == "header":
                        header = record
                    continue
                timed = _TIMED_LINE.match(line)
                if timed:
                    duration = max(duration, float(timed.group(1)))
                    events += line.startswith(_EVENT_PREFIX)
                elif line.startswith(_FOOTER_PREFIX):
                    complete = True
                else:
                    record = json.loads(line)
                    kind = record.get("kind")
                    if kind in ("event", "frame"):
                        duration = max(duration, float(record["t"]))
                        events += kind == "event"
                    elif kind == "footer":
                        complete = True
    except (EOFError, OSError, json.JSONDecodeError) as exc:
        logger.warning("recording %s is truncated or damaged: %s", path.name, exc)
    if header is None or header.get("format") != FORMAT:
        raise ValueError(f"{path.name} is not a {FORMAT} recording.")
    config = header.get("config") or {}
    return {
        "recording_id": recording_id,
        "curated": curated,
        "complete": complete,
        "source_experiment_id": header.get("experiment_id"),
        "source_data_mode": header.get("data_mode"),
        "recorded_at": header.get("recorded_at"),
        "scenario_id": config.get("scenario_id"),
        "scenario_name": config.get("scenario_name"),
        "mode": config.get("mode"),
        "duration_seconds": round(duration, 1),
        "event_count": events,
    }


class RecordingLibrary:
    """Recordings available for replay, by identifier.

    Identifiers come only from scanning the configured directories, and a
    request is resolved by lookup, never by joining its text into a path.
    Curated recordings (checked in for demonstrations) are listed first.

    Listing keeps only summaries. A laboratory session leaves hundreds of
    recordings, and holding every one in memory to list them made the
    dashboard wait minutes; only a recording being replayed is loaded whole.
    """

    def __init__(self, curated_dir: Path | None, recordings_dir: Path | None) -> None:
        self._dirs = [(d, curated) for d, curated in ((curated_dir, True), (recordings_dir, False))
                      if d is not None]
        self._summaries: dict[Path, tuple[float, dict[str, Any]]] = {}
        self._loaded: dict[Path, tuple[float, Recording]] = {}

    def _paths(self, curated_only: bool = False) -> dict[str, tuple[Path, bool]]:
        found: dict[str, tuple[Path, bool]] = {}
        for directory, curated in self._dirs:
            if (curated_only and not curated) or not directory.is_dir():
                continue
            for path in sorted(directory.glob(f"*{SUFFIX}")):
                recording_id = path.name[: -len(SUFFIX)]
                if RECORDING_ID.match(recording_id) and recording_id not in found:
                    found[recording_id] = (path, curated)
        return found

    def _summary(self, recording_id: str, path: Path, curated: bool) -> dict[str, Any] | None:
        try:
            mtime = path.stat().st_mtime
            cached = self._summaries.get(path)
            if cached and cached[0] == mtime:
                return cached[1]
            summary = summarise(path, recording_id, curated)
        except (OSError, ValueError) as exc:
            logger.warning("skipping recording %s: %s", path.name, exc)
            return None
        self._summaries[path] = (mtime, summary)
        return summary

    def _load(self, recording_id: str, path: Path, curated: bool) -> Recording | None:
        try:
            mtime = path.stat().st_mtime
            cached = self._loaded.get(path)
            if cached and cached[0] == mtime:
                return cached[1]
            recording = load(path, recording_id, curated)
        except (OSError, ValueError) as exc:
            logger.warning("skipping recording %s: %s", path.name, exc)
            return None
        self._loaded.pop(path, None)
        self._loaded[path] = (mtime, recording)
        while len(self._loaded) > _LOADED_LIMIT:
            self._loaded.pop(next(iter(self._loaded)))
        return recording

    def list(self, curated_only: bool = False) -> list[dict[str, Any]]:
        summaries = [
            summary
            for recording_id, (path, curated) in self._paths(curated_only).items()
            if (summary := self._summary(recording_id, path, curated)) is not None
        ]
        return sorted(
            summaries,
            key=lambda s: (not s["curated"], s.get("scenario_id") or "", s.get("mode") or "",
                           s.get("recorded_at") or ""),
        )

    def get(self, recording_id: str) -> Recording:
        if not RECORDING_ID.match(recording_id):
            raise KeyError(recording_id)
        entry = self._paths().get(recording_id)
        if entry is None:
            raise KeyError(recording_id)
        recording = self._load(recording_id, *entry)
        if recording is None:
            raise KeyError(recording_id)
        return recording

    def has_replayable(self) -> bool:
        # Curated recordings come first, so this usually stops after one file.
        for recording_id, (path, curated) in self._paths().items():
            summary = self._summary(recording_id, path, curated)
            if summary is not None and summary["complete"]:
                return True
        return False


def now_iso() -> str:
    return datetime.now(UTC).isoformat()
