"""QoSense HTTP API, version 1.

Conventions, matching ``docs/API_CONTRACT.md``:

* base path ``/api/v1``;
* UTC timestamps throughout;
* every telemetry response carries ``data_mode``;
* enums rather than free-form strings;
* bounded, validated scenario parameters.

There is deliberately no endpoint that accepts a shell command, a queue
discipline string or an interface name. Privileged Linux operations live
behind the laboratory agent boundary described in ``docs/SAFETY_SECURITY.md``
and are not reachable from here.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from pydantic import Field

from app.config import Settings, get_settings
from app.control.intent import IntentRejected
from app.domain.enums import (
    DataMode,
    Direction,
    EventType,
    ExperimentMode,
    IntentType,
    TrafficClass,
)
from app.domain.events import EventPage
from app.domain.experiment import (
    ExperimentCreateRequest,
    ExperimentReport,
    ExperimentState,
    ModeAvailability,
    ScenarioDefinition,
)
from app.domain.metrics import (
    CapacityEstimate,
    ClassificationResult,
    FlowState,
    MetricsSnapshot,
    StrictModel,
)
from app.domain.policy import IntentLease, PolicyHistoryEntry, PolicyProposal
from app.domain.topology import Topology
from app.models.registry import ModelStatus
from app.runtime import retention
from app.runtime.experiment import (
    ExperimentManager,
    ExperimentRuntime,
    LiveModeUnavailable,
)
from app.simulation.scenarios import SCENARIOS
from app.simulation.traces import PACKET_TRACE_SOURCE, TRACE_SOURCE
from app.state import AppState, get_state
from evaluation.model2_verdict import model2_verdict
from evaluation.mos import run_mos
from evaluation.qoo import run_qoo
from evaluation.real_world_links import LINK_PROFILES

router = APIRouter(prefix="/api/v1")

SettingsDep = Annotated[Settings, Depends(get_settings)]
StateDep = Annotated[AppState, Depends(get_state)]


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class HealthResponse(StrictModel):
    status: str
    build_version: str
    environment: str
    server_time: datetime


class LabAgentStatus(StrictModel):
    configured: bool
    reachable: bool
    live_enforcement_enabled: bool
    detail: str


class SystemStatus(StrictModel):
    build_version: str
    data_mode: DataMode
    supported_data_modes: list[DataMode]
    controller_running: bool
    models: list[ModelStatus]
    lab_agent: LabAgentStatus
    modes: list[ModeAvailability]
    active_experiment_id: str | None
    experiment: ExperimentState | None
    watchdog_last_heartbeat: datetime | None
    watchdog_alerts: int
    subscriber_count: int
    server_time: datetime


class QoSControllerView(StrictModel):
    """Everything the QoS Controller page needs in one response."""

    experiment_id: str | None
    data_mode: DataMode
    download_capacity: CapacityEstimate | None
    upload_capacity: CapacityEstimate | None
    measured_congestion: str
    predicted_congestion: dict[str, Any]
    current_profile: str | None
    current_proposal: PolicyProposal | None
    installed_class_rates_mbps: dict[str, float]
    active_intents: list[IntentLease]
    history: list[PolicyHistoryEntry]


class IntentCreateRequest(StrictModel):
    target_type: str = Field(default="DEVICE", max_length=16)
    target_id: str = Field(max_length=64)
    intent_type: IntentType = IntentType.PRIORITIZE_INTERACTIVE
    duration_seconds: float = Field(gt=0, le=86_400)
    reason: str = Field(default="", max_length=200)
    experiment_id: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _resolve(state: AppState, experiment_id: str | None) -> ExperimentRuntime:
    manager: ExperimentManager = state.manager
    if experiment_id is None:
        runtime = manager.latest()
        if runtime is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No experiment exists yet. Create one first.",
            )
        return runtime
    try:
        return manager.get(experiment_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Unknown experiment '{experiment_id}'. The server keeps only its "
                f"{retention.KEEP_FINISHED} most recent finished runs in memory; recorded "
                "laboratory runs stay available as replays."
            ),
        ) from None


# ---------------------------------------------------------------------------
# System
# ---------------------------------------------------------------------------


@router.get("/health", response_model=HealthResponse, tags=["system"])
def health(settings: SettingsDep) -> HealthResponse:
    return HealthResponse(
        status="ok",
        build_version=settings.build_version,
        environment=settings.env,
        server_time=datetime.now(UTC),
    )


@router.get("/system/status", response_model=SystemStatus, tags=["system"])
def system_status(state: StateDep, settings: SettingsDep) -> SystemStatus:
    from app.runtime.experiment import _mode_availability

    runtime = state.manager.latest()
    lab_configured = bool(settings.lab_agent_url and settings.lab_agent_token)
    live_available, live_detail = state.manager.live_available()
    health = state.manager.lab_health()
    supported = [DataMode.SIMULATION]
    if live_available:
        supported.append(DataMode.LIVE)
    if state.manager.library.has_replayable():
        supported.append(DataMode.REPLAY)
    return SystemStatus(
        build_version=settings.build_version,
        data_mode=(
            runtime.data_mode if runtime is not None else DataMode.SIMULATION
        ),
        supported_data_modes=supported,
        controller_running=runtime is not None and runtime.status.value == "RUNNING",
        models=state.registry.all_statuses(),
        lab_agent=LabAgentStatus(
            configured=lab_configured,
            reachable=health.reachable,
            live_enforcement_enabled=settings.enable_live_enforcement,
            detail=live_detail if not live_available else (
                f"Laboratory agent {health.agent_version or 'connected'}; "
                f"testbed built: {health.laboratory_built}. Real Linux traffic control "
                f"is available and every applied policy is verified by reading the "
                f"kernel's own state back."
            ),
        ),
        modes=[_mode_availability(mode, state.registry) for mode in ExperimentMode],
        active_experiment_id=runtime.experiment_id if runtime else None,
        experiment=runtime.state() if runtime else None,
        watchdog_last_heartbeat=runtime.watchdog.last_heartbeat if runtime else None,
        watchdog_alerts=runtime.watchdog.alert_count if runtime else 0,
        subscriber_count=state.bus.subscriber_count,
        server_time=datetime.now(UTC),
    )


@router.get("/scenarios", response_model=list[ScenarioDefinition], tags=["system"])
def list_scenarios() -> list[ScenarioDefinition]:
    return list(SCENARIOS.values())


@router.get("/models/status", response_model=list[ModelStatus], tags=["models"])
def model_status(state: StateDep) -> list[ModelStatus]:
    return state.registry.all_statuses()


@router.get("/topology", response_model=Topology, tags=["telemetry"])
def topology(state: StateDep, experiment_id: str | None = None) -> Topology:
    return _resolve(state, experiment_id).topology


# ---------------------------------------------------------------------------
# Telemetry
# ---------------------------------------------------------------------------


@router.get("/metrics/current", response_model=MetricsSnapshot | None, tags=["telemetry"])
def current_metrics(state: StateDep, experiment_id: str | None = None) -> MetricsSnapshot | None:
    return _resolve(state, experiment_id).latest_snapshot


@router.get("/flows", response_model=list[FlowState], tags=["telemetry"])
def flows(state: StateDep, experiment_id: str | None = None) -> list[FlowState]:
    runtime = _resolve(state, experiment_id)
    return sorted(runtime.flow_states.values(), key=lambda f: f.flow_id)


@router.get(
    "/flows/classifications", response_model=dict[str, ClassificationResult], tags=["telemetry"]
)
def flow_classifications(
    state: StateDep, experiment_id: str | None = None
) -> dict[str, ClassificationResult]:
    return _resolve(state, experiment_id).classifications


@router.get("/events", response_model=EventPage, tags=["telemetry"])
def events(
    state: StateDep,
    experiment_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=2000),
    event_type: list[EventType] | None = Query(default=None),
) -> EventPage:
    selected = set(event_type) if event_type else None
    items = state.bus.recent(limit=limit, experiment_id=experiment_id, types=selected)
    return EventPage(events=items, total=state.bus.total_events)


# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------


@router.get("/policies/current", response_model=QoSControllerView, tags=["policy"])
def current_policy(state: StateDep, experiment_id: str | None = None) -> QoSControllerView:
    runtime = _resolve(state, experiment_id)
    prediction = runtime.congestion_predictor.predict_congestion(runtime.experiment_id)
    return QoSControllerView(
        experiment_id=runtime.experiment_id,
        data_mode=runtime.data_mode,
        download_capacity=runtime.capacity[Direction.DOWNLOAD].current(),
        upload_capacity=runtime.capacity[Direction.UPLOAD].current(),
        measured_congestion=(
            runtime.latest_snapshot.congestion_state.value
            if runtime.latest_snapshot
            else "UNKNOWN"
        ),
        predicted_congestion=prediction.model_dump(mode="json"),
        current_profile=runtime.current_profile.value if runtime.current_profile else None,
        current_proposal=runtime.current_proposal,
        installed_class_rates_mbps={
            a.traffic_class.value: a.ceiling_mbps
            for a in runtime.enforcer.installed_allocations
        },
        active_intents=runtime.intents.active(),
        history=runtime.policy_history[-40:],
    )


@router.get("/policies/history", response_model=list[PolicyHistoryEntry], tags=["policy"])
def policy_history(
    state: StateDep,
    experiment_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
) -> list[PolicyHistoryEntry]:
    return _resolve(state, experiment_id).policy_history[-limit:]


# ---------------------------------------------------------------------------
# Experiments
# ---------------------------------------------------------------------------


# The published LIVE comparison, read from the file the evaluation script wrote.
# Nothing here measures or computes a result; it serves the recorded numbers so
# the dashboard shows exactly what docs/RESULTS.md shows.
_LIVE_RESULTS = (
    Path(__file__).resolve().parents[2] / "evaluation" / "results" / "mode_comparison_live.json"
)
_CAKE_RESULTS = _LIVE_RESULTS.with_name("mode_comparison_live_cake.json")
_RESULT_METRICS = (
    "added_delay_median_ms",
    "added_delay_p95_ms",
    "jitter_median_ms",
    "delay_sensitive_loss_percent",
    "streaming_delivery",
    "stream_fairness_jain",
    "bulk_transferred_megabytes",
    "recovery_seconds_after_drop",
    "classification_accuracy",
    "bulk_share_percent",
    "capacity_error_median_percent",
    "policy_changes_per_minute",
    "safety_rejections",
    "rollbacks",
)


def _qoo_cell(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """RFC 10084 Quality of Outcome for calls and games: per run, then the median."""
    return _median_cell([q.score for r in runs if (q := run_qoo(r)) is not None])


def _mos_cell(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Estimated voice-call MOS (ITU-T G.107 E-model): per run, then the median."""
    return _median_cell([m.mos for r in runs if (m := run_mos(r)) is not None])


def _median_cell(values: list[float]) -> dict[str, Any] | None:
    scores = sorted(values)
    if not scores:
        return None
    mid = len(scores) // 2
    median = scores[mid] if len(scores) % 2 else (scores[mid - 1] + scores[mid]) / 2
    return {"runs": len(scores), "median": median, "min": scores[0], "max": scores[-1]}


@router.get("/results/live", tags=["experiments"])
def live_results(state: StateDep) -> dict[str, Any]:
    """Medians of the published LIVE laboratory comparison, plus a curated replay per cell."""
    if not _LIVE_RESULTS.is_file():
        return {"available": False, "reason": "No LIVE comparison has been published."}
    data = json.loads(_LIVE_RESULTS.read_text(encoding="utf-8"))
    runs = data.get("runs", [])
    curated = {
        (r.get("scenario_id"), r.get("mode")): r["recording_id"]
        for r in reversed(state.manager.library.list(curated_only=True))
        if r.get("curated") and r.get("complete")
    }
    scenarios = _result_scenarios(data, curated)
    return {
        "available": True,
        "data_mode": data.get("data_mode", "LIVE"),
        "generated_at": data.get("generated_at"),
        "repeats_per_cell": data.get("repeats_requested"),
        "total_runs": len(runs),
        "scenarios": scenarios,
        # The pre-agreed rule for keeping Model 2, applied to these same runs.
        "model_2_verdict": model2_verdict(data),
        # Run-to-run noise of the testbed, from A/A runs, when the batch has them.
        "aa_noise": data.get("aa_noise"),
        # The CAKE baselines, measured in the same batch as the main comparison.
        "cake": _cake_results(curated),
    }


# Real-world conditions: our household and controller on links taken from
# public measurements. Each file names its own source; nothing here is ours
# except the laboratory runs themselves.
_REAL_WORLD_RESULTS = (
    ("real_4g", "real_world_4g.json"),
    ("india_median", "real_world_india_median.json"),
    ("india_lower_quartile", "real_world_india_lower_quartile.json"),
    ("us_dsl_fcc", "real_world_us_dsl_fcc.json"),
    ("real_apps", "real_world_apps.json"),
)

_REAL_WORLD_TRACE_SOURCES = {"real_4g": TRACE_SOURCE, "real_apps": PACKET_TRACE_SOURCE}


@router.get("/link-profiles", tags=["experiments"])
def link_profiles() -> list[dict[str, Any]]:
    """Predefined links taken from public measurements, for the Run page.

    Each profile is only a set of scenario parameters (link speeds, base
    delay, provider buffer). They are validated against the scenario's bounds
    like any other parameter when an experiment is created.
    """
    return [
        {
            "profile_id": profile_id,
            "label": profile["label"],
            "parameters": dict(profile["parameters"]),
            "dataset": profile["source"]["dataset"],
            "period": profile["source"]["period"],
            "licence": profile["source"]["licence"],
            "url": profile["source"]["url"],
            "adjustments": list(profile.get("adjustments", [])),
        }
        for profile_id, profile in LINK_PROFILES.items()
    ]


@router.get("/results/real-world", tags=["experiments"])
def real_world_results(state: StateDep) -> dict[str, Any]:
    """LIVE runs on real-world link conditions, with the source of every link."""
    curated = {
        (r.get("scenario_id"), r.get("mode")): r["recording_id"]
        for r in reversed(state.manager.library.list(curated_only=True))
        if r.get("curated") and r.get("complete")
    }
    tests = []
    for test_id, name in _REAL_WORLD_RESULTS:
        path = _LIVE_RESULTS.with_name(name)
        if not path.is_file():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        scenarios = _result_scenarios(data, curated)
        if not scenarios:
            continue
        tests.append(
            {
                "test_id": test_id,
                "data_mode": data.get("data_mode", "LIVE"),
                "generated_at": data.get("generated_at"),
                "repeats_per_cell": data.get("repeats_requested"),
                "total_runs": len(data.get("runs", [])),
                "link_profile": data.get("link_profile"),
                "trace_source": _REAL_WORLD_TRACE_SOURCES.get(test_id),
                "scenarios": scenarios,
            }
        )
    if not tests:
        return {"available": False, "reason": "No real-world comparison has been published."}
    return {"available": True, "tests": tests}


def _cake_results(curated: dict[tuple[Any, Any], str]) -> dict[str, Any] | None:
    """The CAKE batch, served the same way, or None until it has been measured."""
    if not _CAKE_RESULTS.is_file():
        return None
    data = json.loads(_CAKE_RESULTS.read_text(encoding="utf-8"))
    if not any(
        r.get("mode") in ("FIXED_CAKE", "ADAPTIVE_CAKE") and r.get("status") == "COMPLETED"
        for r in data.get("runs", [])
    ):
        return None
    return {
        "generated_at": data.get("generated_at"),
        "repeats_per_cell": data.get("repeats_requested"),
        "scenarios": _result_scenarios(data, curated),
    }


def _result_scenarios(
    data: dict[str, Any], curated: dict[tuple[Any, Any], str]
) -> list[dict[str, Any]]:
    runs = data.get("runs", [])
    scenarios = []
    for scenario_id, by_mode in data.get("summary", {}).items():
        modes = {}
        for mode, metrics in by_mode.items():
            # A/A copies measure the testbed's noise; they are not extra runs.
            valid = [
                r
                for r in runs
                if r.get("scenario_id") == scenario_id
                and r.get("mode") == mode
                and r.get("status") == "COMPLETED"
                and not r.get("aa_replicate")
            ]
            cell_metrics = {
                name: metrics.get(name)
                for name in _RESULT_METRICS
                if metrics.get(name) is not None
            }
            if (qoo := _qoo_cell(valid)) is not None:
                cell_metrics["qoo_interactive"] = qoo
            if (mos := _mos_cell(valid)) is not None:
                cell_metrics["voice_mos"] = mos
            if not valid:
                continue
            modes[mode] = {
                "metrics": cell_metrics,
                "valid_runs": len(valid),
                "recording_id": curated.get((scenario_id, mode)),
            }
        if modes:
            scenarios.append({"scenario_id": scenario_id, "modes": modes})
    return scenarios


@router.get("/recordings", tags=["experiments"])
def list_recordings(state: StateDep) -> list[dict[str, Any]]:
    """Recorded LIVE runs that can be replayed (REPLAY data mode), curated first."""
    return state.manager.library.list()


def _writable(runtime: Any) -> None:
    if runtime.data_mode is DataMode.REPLAY:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This is a replay of a recorded run. It shows what happened and cannot "
            "be changed.",
        )


@router.post(
    "/experiments",
    response_model=ExperimentState,
    status_code=status.HTTP_201_CREATED,
    tags=["experiments"],
)
def create_experiment(state: StateDep, request: ExperimentCreateRequest) -> ExperimentState:
    try:
        runtime = state.manager.create(request)
    except KeyError as exc:
        detail = (
            f"No replayable recording '{request.recording_id}'."
            if request.data_mode is DataMode.REPLAY
            else str(exc)
        )
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail) from None
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from None
    except LiveModeUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from None
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from None
    return runtime.state()


@router.get("/experiments", response_model=list[ExperimentState], tags=["experiments"])
def list_experiments(state: StateDep) -> list[ExperimentState]:
    return [r.state() for r in state.manager.all()]


@router.get("/experiments/{experiment_id}", response_model=ExperimentState, tags=["experiments"])
def get_experiment(state: StateDep, experiment_id: str) -> ExperimentState:
    return _resolve(state, experiment_id).state()


@router.post(
    "/experiments/{experiment_id}/start", response_model=ExperimentState, tags=["experiments"]
)
def start_experiment(state: StateDep, experiment_id: str) -> ExperimentState:
    runtime = _resolve(state, experiment_id)
    if runtime.status.value in ("COMPLETED", "STOPPED"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This run has finished. Reset it or create a new one.",
        )
    runtime.start()
    state.manager.start_loop()
    return runtime.state()


@router.post(
    "/experiments/{experiment_id}/pause", response_model=ExperimentState, tags=["experiments"]
)
def pause_experiment(state: StateDep, experiment_id: str) -> ExperimentState:
    runtime = _resolve(state, experiment_id)
    runtime.pause()
    return runtime.state()


@router.post(
    "/experiments/{experiment_id}/resume", response_model=ExperimentState, tags=["experiments"]
)
def resume_experiment(state: StateDep, experiment_id: str) -> ExperimentState:
    runtime = _resolve(state, experiment_id)
    runtime.resume()
    state.manager.start_loop()
    return runtime.state()


@router.post(
    "/experiments/{experiment_id}/stop", response_model=ExperimentState, tags=["experiments"]
)
def stop_experiment(state: StateDep, experiment_id: str) -> ExperimentState:
    runtime = _resolve(state, experiment_id)
    runtime.stop()
    return runtime.state()


@router.post(
    "/experiments/{experiment_id}/reset", response_model=ExperimentState, tags=["experiments"]
)
def reset_experiment(state: StateDep, experiment_id: str) -> ExperimentState:
    try:
        return state.manager.reset(experiment_id).state()
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown experiment '{experiment_id}'.",
        ) from None


@router.get(
    "/experiments/{experiment_id}/report", response_model=ExperimentReport, tags=["experiments"]
)
def experiment_report(state: StateDep, experiment_id: str) -> ExperimentReport:
    return _resolve(state, experiment_id).report()


# ---------------------------------------------------------------------------
# Intent
# ---------------------------------------------------------------------------


@router.post(
    "/intents",
    response_model=IntentLease,
    status_code=status.HTTP_201_CREATED,
    tags=["intent"],
)
def create_intent(
    state: StateDep, request: Annotated[IntentCreateRequest, Body()]
) -> IntentLease:
    runtime = _resolve(state, request.experiment_id)
    _writable(runtime)
    try:
        lease = runtime.intents.create(
            experiment_id=runtime.experiment_id,
            target_type=request.target_type,
            target_id=request.target_id,
            intent_type=request.intent_type,
            duration_seconds=request.duration_seconds,
            reason=request.reason,
            known_targets=runtime.known_targets(),
        )
    except IntentRejected as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from None
    state.bus.publish(
        event_type=EventType.INTENT_UPDATED,
        experiment_id=runtime.experiment_id,
        data_mode=runtime.data_mode,
        payload=lease.model_dump(mode="json"),
        summary=(
            f"Temporary priority lease created for {lease.target_id}, expiring in "
            f"{lease.remaining_seconds:.0f} s. Expiry is enforced by the server."
        ),
    )
    return lease


@router.get("/intents", response_model=list[IntentLease], tags=["intent"])
def list_intents(state: StateDep, experiment_id: str | None = None) -> list[IntentLease]:
    return _resolve(state, experiment_id).intents.all_leases()


@router.delete("/intents/{intent_id}", response_model=IntentLease, tags=["intent"])
def cancel_intent(
    state: StateDep, intent_id: str, experiment_id: str | None = None
) -> IntentLease:
    runtime = _resolve(state, experiment_id)
    _writable(runtime)
    try:
        lease = runtime.intents.cancel(intent_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Unknown lease '{intent_id}'."
        ) from None
    state.bus.publish(
        event_type=EventType.INTENT_UPDATED,
        experiment_id=runtime.experiment_id,
        data_mode=runtime.data_mode,
        payload=lease.model_dump(mode="json"),
        summary=f"Priority lease {intent_id} cancelled. The ordinary policy is re-evaluated.",
    )
    return lease


# ---------------------------------------------------------------------------
# Corrections
# ---------------------------------------------------------------------------


class FlowCorrectionRequest(StrictModel):
    """A person's correction of one flow's traffic class."""

    traffic_class: TrafficClass
    reason: str = Field(default="", max_length=200)


@router.post(
    "/experiments/{experiment_id}/flows/{flow_id}/correction",
    tags=["intent"],
    status_code=status.HTTP_201_CREATED,
)
def correct_flow(
    state: StateDep,
    experiment_id: str,
    flow_id: str,
    request: Annotated[FlowCorrectionRequest, Body()],
) -> dict[str, Any]:
    """Correct a misclassified flow. It takes effect at once and lasts until cancelled.

    The classifier keeps running and what it says is kept beside the
    correction as a review label for a later, separately evaluated retraining.
    A correction never changes the live model.
    """
    if request.traffic_class is TrafficClass.UNKNOWN:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A correction must name a class; cancel the correction instead.",
        )
    runtime = _resolve(state, experiment_id)
    _writable(runtime)
    try:
        return runtime.correct_flow(flow_id, request.traffic_class, request.reason)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Unknown flow '{flow_id}'."
        ) from None


@router.delete("/experiments/{experiment_id}/flows/{flow_id}/correction", tags=["intent"])
def cancel_correction(state: StateDep, experiment_id: str, flow_id: str) -> dict[str, Any]:
    runtime = _resolve(state, experiment_id)
    _writable(runtime)
    try:
        return runtime.cancel_correction(flow_id)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No correction is active for '{flow_id}'.",
        ) from None


@router.get("/experiments/{experiment_id}/corrections", tags=["intent"])
def list_corrections(state: StateDep, experiment_id: str) -> list[dict[str, Any]]:
    """Active corrections with the classifier's own views: the review labels."""
    return list(_resolve(state, experiment_id).corrections.values())
