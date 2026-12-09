"""Experiment orchestration.

One :class:`ExperimentRuntime` owns everything about a single run: the
simulator, the observer, the classifier, both capacity estimators, the policy
engine, the Safety Guard, the enforcer, the verifier and the watchdog. The
manager owns the set of runs and the asynchronous loop that advances them.

Per tick, in this order:

1. advance the simulator;
2. feed the observer, and when a feature window closes, classify each flow;
3. update both capacity estimators from delivered rate and delay evidence;
4. publish the metrics snapshot and the flow updates;
5. on the policy cadence, evaluate candidates, run the Safety Guard and, if the
   selected profile differs from what is installed, enforce it transactionally;
6. finish any verification whose measurement window has elapsed, rolling back
   when the outcome is degraded;
7. stamp the watchdog heartbeat and expire due intent leases.

The loop drives the simulator by tick count, not by wall-clock drift, so a slow
frame or a slow client cannot change what the experiment measured.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import Settings
from app.control.capacity import CapacityEstimator
from app.control.classifier import TrafficClassifier
from app.control.congestion import CongestionPredictor
from app.control.enforcement import LabAgentEnforcer, SimulatedEnforcer
from app.control.intent import IntentManager
from app.control.observer import FlowObserver
from app.control.policy_engine import (
    DELAY_SENSITIVE_CLASSES,
    PolicyEngine,
    PolicyInputs,
    new_policy_id,
)
from app.control.safety_guard import SafetyGuard, apply_safety_result
from app.control.verification import MeasurementWindow, Verifier, Watchdog
from app.domain.enums import (
    CAKE_MODES,
    SINGLE_QUEUE_BASELINES,
    CalibrationStatus,
    ClassificationDecision,
    ClassificationSource,
    DataMode,
    Direction,
    EnforcementStatus,
    EventSeverity,
    EventType,
    ExperimentMode,
    ExperimentStatus,
    PolicyProfile,
    QueueDiscipline,
    RiskBand,
    TrafficClass,
    VerificationOutcome,
)
from app.domain.experiment import (
    ExperimentConfig,
    ExperimentCreateRequest,
    ExperimentReport,
    ExperimentState,
    MetricSummary,
    ModeAvailability,
    ScenarioDefinition,
)
from app.domain.metrics import (
    FEATURE_SCHEMA_VERSION,
    ClassificationResult,
    DirectionMetrics,
    FlowState,
    MetricsSnapshot,
)
from app.domain.policy import (
    AutorateRange,
    ClassAllocation,
    PolicyHistoryEntry,
    PolicyProposal,
    SafetyCheck,
    SafetyCheckResult,
)
from app.domain.topology import Topology
from app.lab.client import LabAgentClient, LabAgentError
from app.lab.source import LabDataSource
from app.models.registry import MODEL_1, MODEL_2, ModelRegistry
from app.replay.recording import (
    PRIVILEGED_SUFFIX,
    SUFFIX,
    PrivilegedRecorder,
    RecordingLibrary,
    RunRecorder,
    recording_id_for,
    runtime_view,
)
from app.replay.runtime import ReplayRuntime
from app.runtime.event_bus import EventBus
from app.simulation.engine import SimulationEngine, TickResult, jain_fairness_index
from app.simulation.scenarios import build_topology, clamp_parameters, get_scenario

logger = logging.getLogger("qosense.runtime")

_experiment_counter = itertools.count(1)

# How often the controller evaluates a policy, in seconds. Slower than the
# simulator's 0.2 s tick on purpose: the policy engine reacts to a trend, not
# to one sample. In the laboratory it is one evaluation per 1 s tick.
POLICY_EVALUATION_INTERVAL_SECONDS = 1.0
# A tick may arrive up to this fraction of a tick early and still count. In the
# laboratory, elapsed time comes from the agent's clock and ticks arrive a few
# milliseconds under 1 s apart. Without a tolerance every other tick missed
# the interval, so the controller decided about every 2 s (median gap 1.94 s,
# 67% of gaps over 1.5 s, 3 December 2026), slowing its reaction to a
# warning. Half a tick leaves the simulator's evaluations exactly where they
# were (every fifth 0.2 s tick).
POLICY_EVALUATION_TOLERANCE_TICKS = 0.5


def policy_evaluation_due(
    elapsed_seconds: float, last_evaluation_seconds: float, tick_seconds: float
) -> bool:
    """Whether a policy evaluation is due on a tick at ``elapsed_seconds``."""
    return (
        elapsed_seconds - last_evaluation_seconds
        >= POLICY_EVALUATION_INTERVAL_SECONDS - POLICY_EVALUATION_TOLERANCE_TICKS * tick_seconds
    )
# Consecutive UNKNOWN windows a confidently classified flow is held through.
CLASS_HOLD_WINDOWS = 5
# How often an unavailable-model congestion prediction record is republished,
# so the user interface keeps an accurate, current picture of Model 2's state.
CONGESTION_PREDICTION_INTERVAL_SECONDS = 2.0
# How long a laboratory agent health answer is reused before asking again.
LAB_HEALTH_CACHE_SECONDS = 5.0
# ADAPTIVE_CAKE: cake-autorate may move each rate between this share of the
# plan rate and the plan rate itself, starting from the fixed baseline's rate.
# The floor sits well below the laboratory's deepest drop (100 to 20 Mbps).
AUTORATE_MIN_FRACTION = 0.1


class LiveModeUnavailable(RuntimeError):
    """A LIVE run was requested without a usable laboratory agent."""


# A resize is material when the shaped total moves by more than this fraction,
# or a class ceiling or floor moves by more than this fraction of the usable
# rate (and at least the absolute amount below). Smaller moves are noise in the
# capacity estimate and re-applying them would only churn the shaper.
MATERIAL_TOTAL_FRACTION = 0.10
MATERIAL_CLASS_FRACTION = 0.10
MATERIAL_CLASS_MIN_MBPS = 0.5


def _materially_different(
    proposal: Any,
    installed: list[Any],
    installed_total_mbps: float | None,
    usable_mbps: float | None,
) -> bool:
    """Whether a same-profile proposal differs enough from what is installed."""
    total = proposal.based_on_capacity_mbps
    if (
        total
        and installed_total_mbps
        and abs(total - installed_total_mbps) > MATERIAL_TOTAL_FRACTION * installed_total_mbps
    ):
        return True
    before = {a.traffic_class: a for a in installed}
    after = {a.traffic_class: a for a in proposal.class_allocations}
    if set(before) != set(after):
        return True
    threshold = max(MATERIAL_CLASS_MIN_MBPS, MATERIAL_CLASS_FRACTION * (usable_mbps or 0.0))
    for cls, alloc in after.items():
        old = before[cls]
        if abs(alloc.ceiling_mbps - old.ceiling_mbps) > threshold:
            return True
        if abs(alloc.guaranteed_floor_mbps - old.guaranteed_floor_mbps) > threshold:
            return True
    return False


def _mode_availability(mode: ExperimentMode, registry: ModelRegistry) -> ModeAvailability:
    """Report honestly whether a mode can run with the components present."""
    if mode is ExperimentMode.NO_QOS:
        return ModeAvailability(
            mode=mode,
            available=True,
            degraded=False,
            requires=[],
            detail="Reference condition. The controller observes but never shapes.",
        )
    if mode is ExperimentMode.FIXED_SHAPING:
        return ModeAvailability(
            mode=mode,
            available=True,
            degraded=False,
            requires=["FQ-CoDel shaper"],
            detail=(
                "Baseline. Every flow shares one fair queue (FQ-CoDel) at a fixed share of "
                "the plan rate, set once and never changed. No classification, no capacity "
                "estimate, no adaptation."
            ),
        )
    if mode is ExperimentMode.FIXED_CAKE:
        return ModeAvailability(
            mode=mode,
            available=True,
            degraded=False,
            requires=["Ubuntu laboratory agent", "CAKE queue (sch_cake)"],
            detail=(
                "Baseline, laboratory only. Every flow shares one CAKE queue at a fixed share "
                "of the plan rate, set once and never changed. This is what a home router "
                "with smart queueing does. No classification, no capacity estimate."
            ),
        )
    if mode is ExperimentMode.ADAPTIVE_CAKE:
        return ModeAvailability(
            mode=mode,
            available=True,
            degraded=False,
            requires=["Ubuntu laboratory agent", "CAKE queue (sch_cake)", "cake-autorate"],
            detail=(
                "Baseline, laboratory only. One CAKE queue whose rate the open-source "
                "cake-autorate script moves up and down from its own delay pings. No "
                "classification; QoSense's estimator is not used."
            ),
        )
    if mode is ExperimentMode.TRADITIONAL_ADAPTIVE:
        return ModeAvailability(
            mode=mode,
            available=True,
            degraded=False,
            requires=["Deterministic rule classifier", "Capacity estimator", "Policy engine"],
            detail=(
                "Runs end to end. Traffic classes come from the versioned deterministic "
                "rule set, not from a trained model."
            ),
        )
    if mode is ExperimentMode.CLASSIFIER_ONLY:
        ready = registry.is_ready(MODEL_1.key)
        return ModeAvailability(
            mode=mode,
            available=True,
            degraded=not ready,
            requires=["Model 1 traffic classifier"],
            detail=(
                "Model 1 is loaded and classifying. It was trained on simulated "
                "households plus real recorded calls, video and browsing (public "
                "Encrypted VPN dataset); docs/MODEL_1_REPORT.md gives its measured "
                "accuracy, including on real recordings and LIVE windows it never saw."
                if ready
                else (
                    "Model 1 is not trained in this build, so every flow takes the safe "
                    "UNKNOWN fallback and the policy engine avoids class-specific actions. "
                    "This run must not be presented as a working Mode 3 result."
                )
            ),
        )
    ready_1 = registry.is_ready(MODEL_1.key)
    ready_2 = registry.is_ready(MODEL_2.key)
    return ModeAvailability(
        mode=mode,
        available=True,
        degraded=not (ready_1 and ready_2),
        requires=["Model 1 traffic classifier", "Model 2 congestion predictor"],
        detail=(
            "Both models are loaded. Model 2 was trained on laboratory runs, so it predicts "
            "only on LIVE data; in SIMULATION this mode behaves as Mode 3."
            if ready_1 and ready_2
            else (
                "Model 2 has not passed its offline tests in this build"
                + ("" if ready_1 else ", and Model 1 is not loaded")
                + ". No congestion prediction is produced, so this run must not be presented "
                "as a working Mode 4 result."
            )
        ),
    )


class ExperimentRuntime:
    """A single experiment run and everything it owns."""

    def __init__(
        self,
        request: ExperimentCreateRequest,
        settings: Settings,
        registry: ModelRegistry,
        bus: EventBus,
        *,
        scenario: ScenarioDefinition | None = None,
    ) -> None:
        # ``scenario`` lets offline evaluation tooling run a generated household
        # through the full controller. The public API never passes it: clients
        # can only name a predefined scenario. It is refused for LIVE, so a
        # generated definition can never reach real traffic control.
        if scenario is not None and request.data_mode is not DataMode.SIMULATION:
            raise ValueError("A supplied scenario definition can only run in SIMULATION.")
        scenario = scenario or get_scenario(request.scenario_id)
        parameters, notes = clamp_parameters(scenario, request.parameters)

        duration = request.duration_seconds or parameters.get(
            "duration_seconds", scenario.default_duration_seconds
        )
        duration = min(
            max(duration, settings.min_scenario_duration_seconds),
            settings.max_scenario_duration_seconds,
        )
        parameters["duration_seconds"] = duration

        self.settings = settings
        self.registry = registry
        self.bus = bus
        self.scenario = scenario

        experiment_id = f"exp-{next(_experiment_counter):04d}"
        self.config = ExperimentConfig(
            experiment_id=experiment_id,
            scenario_id=scenario.scenario_id,
            scenario_name=scenario.name,
            mode=request.mode,
            data_mode=request.data_mode,
            seed=request.seed,
            duration_seconds=duration,
            tick_seconds=settings.tick_seconds,
            parameters=parameters,
            repeat_label=request.repeat_label,
            created_at=datetime.now(UTC),
            weights_version="qosense-policy-weights-v1",
            feature_schema_version=FEATURE_SCHEMA_VERSION,
            model_versions={
                MODEL_1.key: registry.version(MODEL_1.key),
                MODEL_2.key: registry.version(MODEL_2.key),
            },
        )
        self.mode_availability = _mode_availability(request.mode, registry)
        self.status = ExperimentStatus.CREATED
        self.notes = list(notes)
        if self.mode_availability.degraded:
            self.notes.append(self.mode_availability.detail)

        # The control loop below consumes one TickResult per tick and does not
        # know where it came from. In SIMULATION that is the deterministic
        # engine; in LIVE it is the laboratory agent's measurements shaped the
        # same way. Keeping one control path means the behaviour demonstrated
        # in simulation is literally the behaviour running in the laboratory.
        self.live: bool = request.data_mode is DataMode.LIVE
        if self.live:
            # A live run samples a real link, so it ticks far slower than the
            # simulator: a probe window needs time to contain probes.
            self.tick_seconds = max(settings.tick_seconds, settings.live_tick_seconds)
            self.config = self.config.model_copy(
                update={"tick_seconds": self.tick_seconds}
            )
            self.engine: Any = LabDataSource(
                client=LabAgentClient(settings.lab_agent_url, settings.lab_agent_token),
                scenario_id=scenario.scenario_id,
                experiment_id=experiment_id,
                parameters=parameters,
                duration_seconds=duration,
                tick_seconds=self.tick_seconds,
                queue_limit_packets=int(
                    parameters.get("queue_limit_packets", scenario.queue_limit_packets)
                ),
            )
        else:
            self.tick_seconds = settings.tick_seconds
            self.engine = SimulationEngine(
                scenario=scenario,
                parameters=parameters,
                seed=request.seed,
                tick_seconds=settings.tick_seconds,
                duration_seconds=duration,
            )
        self.topology: Topology = build_topology(scenario, request.data_mode)
        self.observer = FlowObserver()
        self.classifier = TrafficClassifier(registry)
        self.congestion_predictor = CongestionPredictor(
            registry, request.mode, request.data_mode
        )
        # Elapsed times of applied early switches (Mode 4), for the budget.
        self._preemptive_applied: list[float] = []
        self._last_published_band: RiskBand | None = None
        self.capacity = {
            Direction.DOWNLOAD: CapacityEstimator(settings, Direction.DOWNLOAD),
            Direction.UPLOAD: CapacityEstimator(settings, Direction.UPLOAD),
        }
        self.policy_engine = PolicyEngine(settings)
        self.safety_guard = SafetyGuard(settings)
        self.enforcer: Any = (
            LabAgentEnforcer(settings) if self.live else SimulatedEnforcer(settings, self.engine)
        )
        self.verifier = Verifier(settings)
        self.watchdog = Watchdog()
        # Recoveries the agent's watchdog had already made before this run.
        self._agent_watchdog_recoveries: int | None = None
        # When the last tick with a usable delay measurement was taken. The
        # Safety Guard refuses changes once this is too old.
        self._last_valid_measurement_at: datetime | None = None
        # Every LIVE run is recorded for REPLAY. Never consulted by the
        # controller; a recording failure never reaches the run.
        self._recorder: RunRecorder | None = None
        self._privileged: PrivilegedRecorder | None = None
        self.intents = IntentManager(settings)

        self.flow_states: dict[str, FlowState] = {}
        # Surviving per-flow totals, kept after a flow ends so the report can
        # measure fairness over bytes actually delivered across the whole run
        # rather than over one instant, where a streaming player that happens
        # to be between buffer fills looks like it got nothing.
        self.flow_totals: dict[str, tuple[TrafficClass, Direction, int]] = {}
        self.classifications: dict[str, ClassificationResult] = {}
        self.latest_snapshot: MetricsSnapshot | None = None
        self.policy_history: list[PolicyHistoryEntry] = []
        self.current_proposal: PolicyProposal | None = None
        self.current_profile: PolicyProfile | None = None
        self.last_policy_change_elapsed = 0.0
        # The total rate the installed policy imposes, or None when
        # nothing is installed. The capacity estimator needs it to tell
        # our own limit apart from the link's.
        self.shaped_total_mbps: float | None = None
        self.safety_rejections = 0
        self.rollbacks = 0
        self.policy_changes = 0
        self.zero_progress_windows = 0
        self.corrections: dict[str, dict[str, Any]] = {}
        self._class_holds: dict[str, int] = {}
        self._installed_marks: dict[str, TrafficClass] = {}
        self._pending_marks: dict[str, TrafficClass] = {}

        self._started_at: datetime | None = None
        self._stopped_at: datetime | None = None
        self._lab_started = False
        self._last_policy_eval = -POLICY_EVALUATION_INTERVAL_SECONDS
        self._last_prediction_publish = -CONGESTION_PREDICTION_INTERVAL_SECONDS
        self._rolling_window = MeasurementWindow()
        self._pending_verification: (
            tuple[str, MeasurementWindow, MeasurementWindow, float, str | None] | None
        ) = None
        self._samples: dict[str, list[float]] = {}
        self._task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------
    # Public state
    # ------------------------------------------------------------------

    @property
    def experiment_id(self) -> str:
        return self.config.experiment_id

    @property
    def data_mode(self) -> DataMode:
        return self.config.data_mode

    def state(self) -> ExperimentState:
        return ExperimentState(
            config=self.config,
            status=self.status,
            mode_availability=self.mode_availability,
            started_at=self._started_at,
            stopped_at=self._stopped_at,
            elapsed_seconds=round(self.engine.elapsed_seconds, 3),
            tick_count=self.engine.tick_index,
            event_count=len(self.bus.recent(limit=10_000, experiment_id=self.experiment_id)),
            last_sequence=self.bus.peek_sequence(self.experiment_id),
            notes=self.notes,
        )

    def intent_classes(self, now: datetime) -> tuple[TrafficClass, ...]:
        """Delay-sensitive classes the targets of active leases are using.

        A device lease lifts the classes that device's flows are in now; a
        flow lease lifts that flow's class. Only delay-sensitive classes are
        lifted: boosting "bulk" because a call was misclassified as bulk would
        lift every bulk transfer, so a misclassified flow is fixed with a
        correction instead. Queues are per class, so lifting a class lifts
        every flow in it, not only the named device's.
        """
        classes: list[TrafficClass] = []
        for lease in self.intents.active(now):
            for flow_id, state in self.flow_states.items():
                targeted = (
                    state.device_id == lease.target_id
                    if lease.target_type == "DEVICE"
                    else flow_id == lease.target_id
                )
                cls = state.traffic_class
                if targeted and cls in DELAY_SENSITIVE_CLASSES and cls not in classes:
                    classes.append(cls)
        return tuple(classes)

    def correct_flow(
        self, flow_id: str, traffic_class: TrafficClass, reason: str
    ) -> dict[str, Any]:
        """Apply a person's correction of a flow's class, at once."""
        if flow_id not in self.flow_states:
            raise KeyError(flow_id)
        previous = self.classifications.get(flow_id)
        correction: dict[str, Any] = {
            "flow_id": flow_id,
            "corrected_class": traffic_class.value,
            "reason": reason,
            "corrected_at": datetime.now(UTC).isoformat(),
            "previous_class": previous.predicted_class.value if previous else None,
            "previous_source": previous.source.value if previous else None,
            "classifier_views": [],
        }
        self.corrections[flow_id] = correction
        self.classifications[flow_id] = self._corrected(flow_id, correction)
        self._publish(
            EventType.FLOW_CORRECTED,
            {k: v for k, v in correction.items() if k != "classifier_views"},
            f"{flow_id} corrected to {traffic_class.value} by a user. Recorded as a review "
            f"label; the model is not changed.",
        )
        return correction

    def cancel_correction(self, flow_id: str) -> dict[str, Any]:
        correction = self.corrections.pop(flow_id)
        self._publish(
            EventType.FLOW_CORRECTED,
            {"flow_id": flow_id, "corrected_class": None, "cancelled": True},
            f"Correction for {flow_id} cancelled; the classifier decides again.",
        )
        return correction

    def _with_hysteresis(
        self, flow_id: str, result: ClassificationResult
    ) -> ClassificationResult:
        """Hold a confident class through a few uncertain windows.

        Throttling a flow changes its rate, which can make a rule set or a
        model stop recognising it: a call squeezed to its guaranteed share no
        longer looks like a call, falls to UNKNOWN, loses its protected tier
        and is squeezed further. A flow therefore keeps its last accepted
        class through up to ``CLASS_HOLD_WINDOWS`` consecutive UNKNOWN
        results before it is demoted. The published event still carries the
        classifier's own answer; only the queue class is held.
        """
        previous = self.classifications.get(flow_id)
        if result.predicted_class is not TrafficClass.UNKNOWN:
            self._class_holds.pop(flow_id, None)
            return result
        if (
            previous is None
            or previous.predicted_class is TrafficClass.UNKNOWN
            or previous.source is ClassificationSource.USER_CORRECTION
        ):
            return result
        held = self._class_holds.get(flow_id, 0) + 1
        if held > CLASS_HOLD_WINDOWS:
            self._class_holds.pop(flow_id, None)
            return result
        self._class_holds[flow_id] = held
        return previous.model_copy(
            update={
                "reason": f"HELD_AFTER_UNKNOWN_{held}_OF_{CLASS_HOLD_WINDOWS}",
                "inference_ms": result.inference_ms,
            }
        )

    def _corrected(self, flow_id: str, correction: dict[str, Any]) -> ClassificationResult:
        return ClassificationResult(
            flow_id=flow_id,
            model_version="user-correction",
            source=ClassificationSource.USER_CORRECTION,
            predicted_class=TrafficClass(correction["corrected_class"]),
            probabilities={},
            calibrated_confidence=None,
            calibration_status=CalibrationStatus.UNAVAILABLE,
            decision=ClassificationDecision.ACCEPTED,
            reason="USER_CORRECTION",
            inference_ms=None,
        )

    def _current_marks(self) -> dict[str, TrafficClass]:
        return {flow_id: state.traffic_class for flow_id, state in self.flow_states.items()}

    def known_targets(self) -> set[str]:
        return {d.device_id for d in self.topology.devices} | set(self.flow_states)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def _publish(
        self,
        event_type: EventType,
        payload: dict,
        summary: str,
        severity: EventSeverity = EventSeverity.INFO,
    ) -> str:
        event = self.bus.publish(
            event_type=event_type,
            experiment_id=self.experiment_id,
            data_mode=self.data_mode,
            payload=payload,
            summary=summary,
            severity=severity,
        )
        if self._recorder is not None:
            self._recorder.event(self.engine.elapsed_seconds, event.model_dump(mode="json"))
        return event.event_id

    def _start_recording(self) -> None:
        if not (self.live and self.settings.record_live_runs) or self._recorder is not None:
            return
        now = datetime.now(UTC)
        recording_id = recording_id_for(
            self.experiment_id, self.config.scenario_id, self.config.mode.value, now
        )
        try:
            path = Path(self.settings.recordings_dir) / (recording_id + SUFFIX)
            self._recorder = RunRecorder(path)
            # Emulator truth goes to its own file: labels for Model 2, never
            # served by replay and never read by the controller.
            self._privileged = PrivilegedRecorder(
                Path(self.settings.recordings_dir) / (recording_id + PRIVILEGED_SUFFIX)
            )
            self._recorder.header(
                recording_id=recording_id,
                recorded_at=now.isoformat(),
                experiment_id=self.experiment_id,
                data_mode=self.data_mode.value,
                build_version=self.settings.build_version,
                config=self.config.model_dump(mode="json"),
                topology=self.topology.model_dump(mode="json"),
            )
        except OSError as exc:
            logger.warning("could not start recording %s: %s", recording_id, exc)
            self._recorder = None

    def _record_frame(self, elapsed_seconds: float) -> None:
        if self._recorder is None:
            return
        if self._privileged is not None:
            self._privileged.tick(
                elapsed_seconds, getattr(self.engine, "last_emulator_truth", None)
            )
        try:
            self._recorder.frame(elapsed_seconds, runtime_view(self))
        except Exception:  # noqa: BLE001 - a recording must never break the run
            logger.exception("recording frame failed; recording stopped")
            self._recorder.close()
            self._recorder = None

    def start(self) -> None:
        if self.status is ExperimentStatus.RUNNING:
            return
        if self.live and not self._lab_started:
            # Reset the laboratory and start its generators before the first
            # tick, so the controller never samples a half-built testbed.
            try:
                self.engine.start()
                self._lab_started = True
                self.notes.extend(self.engine.notes)
                self._start_recording()
            except LabAgentError as exc:
                self.status = ExperimentStatus.FAILED
                self._publish(
                    EventType.SYSTEM_ERROR,
                    {"error": str(exc)},
                    f"The laboratory agent could not start the scenario: {exc}",
                    EventSeverity.CRITICAL,
                )
                return
        self._started_at = self._started_at or datetime.now(UTC)
        if not self.live:
            self.engine.anchor_clock(datetime.now(UTC))
        self.status = ExperimentStatus.RUNNING
        self.watchdog.heartbeat()
        self._publish(
            EventType.EXPERIMENT_STATUS,
            {"status": self.status.value, "state": self.state().model_dump(mode="json")},
            f"Experiment {self.experiment_id} started in {self.config.mode.value} mode.",
            EventSeverity.SUCCESS,
        )

    def pause(self) -> None:
        if self.status is not ExperimentStatus.RUNNING:
            return
        self.status = ExperimentStatus.PAUSED
        self._publish(
            EventType.EXPERIMENT_STATUS,
            {"status": self.status.value},
            "Experiment paused. The simulator is frozen; no measurement is taken while paused.",
        )

    def resume(self) -> None:
        if self.status is not ExperimentStatus.PAUSED:
            return
        if not self.live:
            self.engine.anchor_clock(datetime.now(UTC))
        self.status = ExperimentStatus.RUNNING
        self.watchdog.heartbeat()
        self._publish(
            EventType.EXPERIMENT_STATUS, {"status": self.status.value}, "Experiment resumed."
        )

    def stop(self, completed: bool = False) -> None:
        if self.status in (ExperimentStatus.STOPPED, ExperimentStatus.COMPLETED):
            return
        # Return the data plane to its unshaped baseline before finishing.
        self.engine.set_shaping(None, None)
        self.shaped_total_mbps = None
        if self.live and self._lab_started:
            self.engine.stop()
            self._lab_started = False
        self.status = ExperimentStatus.COMPLETED if completed else ExperimentStatus.STOPPED
        self._stopped_at = datetime.now(UTC)
        self._publish(
            EventType.EXPERIMENT_COMPLETED if completed else EventType.EXPERIMENT_STATUS,
            {"status": self.status.value, "report": self.report().model_dump(mode="json")},
            (
                f"Experiment {self.experiment_id} completed after "
                f"{self.engine.elapsed_seconds:.1f} s."
                if completed
                else f"Experiment {self.experiment_id} stopped safely and shaping was removed."
            ),
            EventSeverity.SUCCESS,
        )
        if self._privileged is not None:
            self._privileged.close()
            self._privileged = None
        if self._recorder is not None:
            try:
                self._recorder.close(
                    state=self.state().model_dump(mode="json"),
                    report=self.report().model_dump(mode="json"),
                )
            finally:
                self._recorder = None

    # ------------------------------------------------------------------
    # Tick
    # ------------------------------------------------------------------

    def tick(self) -> None:
        """Advance the experiment one tick."""
        result = self.engine.step()
        now = result.timestamp
        self.watchdog.heartbeat(now)
        if self.live:
            self._notice_agent_watchdog(result)

        # 1. Observe, and classify when a feature window closes.
        self.observer.observe_tick(
            result.flows,
            observed_packet_bytes={
                s.flow_id: s.observed_mean_packet_bytes for s in result.flows
            },
            tick_seconds=self.engine.dt,
            elapsed_seconds=result.elapsed_seconds,
        )
        for sample in result.flows:
            self.observer.set_protocol(sample.flow_id, sample.protocol)

        if self.observer.window_is_due:
            for window in self.observer.drain_windows(
                self.experiment_id, now, result.elapsed_seconds
            ):
                classification = self.classifier.classify_flow(window, self.config.mode)
                correction = self.corrections.get(window.flow_id)
                if correction is not None:
                    # Keep what the classifier said, as a review label, then
                    # let the person's correction decide the queue class.
                    correction.setdefault("classifier_views", []).append(
                        {
                            "at": now.isoformat(),
                            "predicted_class": classification.predicted_class.value,
                            "source": classification.source.value,
                            "confidence": classification.calibrated_confidence,
                        }
                    )
                    classification = self._corrected(window.flow_id, correction)
                else:
                    classification = self._with_hysteresis(window.flow_id, classification)
                self.classifications[window.flow_id] = classification
                if classification.source is ClassificationSource.MODEL_1:
                    self.registry.record_inference(MODEL_1.key, now.isoformat())
                self._publish(
                    EventType.FLOW_CLASSIFIED,
                    {
                        "window": window.model_dump(mode="json"),
                        "classification": classification.model_dump(mode="json"),
                    },
                    (
                        f"{window.flow_id} classified as "
                        f"{classification.predicted_class.value} by "
                        f"{classification.source.value}."
                    ),
                )

        if result.measurement_valid:
            self._last_valid_measurement_at = now

        # 2. Capacity estimation from observed delivery and delay only. A tick
        # without a delay measurement says nothing about the link: its zero
        # delay would read as headroom and invite probing upward.
        for direction, sample in result.directions.items():
            if not result.measurement_valid:
                break
            self.capacity[direction].observe(
                served_mbps=sample.served_bps / 1_000_000.0,
                offered_mbps=sample.offered_bps / 1_000_000.0,
                queue_occupancy_percent=sample.queue_occupancy_percent,
                added_delay_ms=result.added_delay_ms,
                elapsed_seconds=result.elapsed_seconds,
                # Without this the estimator reads our own shaping as the
                # link's limit and ratchets itself downward run after run.
                shaped_total_mbps=self.shaped_total_mbps,
                # Download traffic counted at the gateway has already crossed
                # the provider's link, so the link carried at least that much.
                # Only measured in LIVE; the simulator's "offered" is demand.
                arrived_mbps=(
                    sample.offered_bps / 1_000_000.0
                    if self.live and direction is Direction.DOWNLOAD
                    else None
                ),
                now=now,
            )

        # 3. Flow state and metrics snapshot. The marks the shaper acts on are
        # the classes the controller assigned, and they take effect from the
        # next tick, as a connection mark would.
        self._update_flow_states(result, now)
        # The fixed-shaping baseline marks nothing: every flow shares one queue.
        self.engine.set_flow_marks(
            {}
            if self.config.mode in SINGLE_QUEUE_BASELINES
            else {flow_id: state.traffic_class for flow_id, state in self.flow_states.items()}
        )
        snapshot = self._build_snapshot(result, now)
        self.latest_snapshot = snapshot
        # Model 2 sees this tick's snapshot before any decision on it (Mode 4,
        # LIVE only; otherwise it records that it is unavailable).
        self.congestion_predictor.observe(self.experiment_id, snapshot)
        self._record_samples(snapshot, result)
        self._publish(
            EventType.METRICS_SNAPSHOT,
            snapshot.model_dump(mode="json"),
            "",
        )

        if result.impairment_note:
            self._publish(
                EventType.EXPERIMENT_STATUS,
                {"impairment": result.impairment_note, "elapsed_seconds": result.elapsed_seconds},
                result.impairment_note,
                EventSeverity.WARNING,
            )
        if result.loss_observed:
            self._publish(
                EventType.PACKET_LOSS_OBSERVED,
                {
                    "elapsed_seconds": result.elapsed_seconds,
                    "dropped_packets": {
                        d.direction.value: d.dropped_packets for d in result.directions.values()
                    },
                    "packet_loss_percent": round(result.packet_loss_percent, 4),
                },
                "Packet loss measured at the emulated bottleneck.",
                EventSeverity.WARNING,
            )

        # 4. Model 2 state, republished periodically so the interface stays current.
        latest_band = self.congestion_predictor.predict_congestion(self.experiment_id).risk_band
        if (
            result.elapsed_seconds - self._last_prediction_publish
            >= CONGESTION_PREDICTION_INTERVAL_SECONDS
            or latest_band is not self._last_published_band
        ):
            self._last_prediction_publish = result.elapsed_seconds
            self._last_published_band = latest_band
            prediction = self.congestion_predictor.predict_congestion(self.experiment_id)
            self._publish(
                EventType.CONGESTION_PREDICTED,
                prediction.model_dump(mode="json"),
                (
                    "Model 2 is not available, so no congestion-risk prediction was produced."
                    if prediction.risk_band is RiskBand.UNAVAILABLE
                    else f"Congestion risk {prediction.risk_band.value}."
                ),
            )

        # 5. Rolling measurement window, then policy evaluation on its cadence.
        # Placeholder zeros from a missing measurement stay out of both the
        # decision window and any before/after verification window.
        if result.measurement_valid:
            self._accumulate_window(self._rolling_window, result, snapshot)
            if self._pending_verification is not None:
                self._accumulate_window(self._pending_verification[2], result, snapshot)

        if self.config.mode in SINGLE_QUEUE_BASELINES:
            # Installed once, retried on the normal cadence only if it failed.
            if self.current_profile is None and policy_evaluation_due(
                result.elapsed_seconds, self._last_policy_eval, self.tick_seconds
            ):
                self._last_policy_eval = result.elapsed_seconds
                self._install_fixed_shaping(result, now)
        elif self.config.mode is not ExperimentMode.NO_QOS and policy_evaluation_due(
            result.elapsed_seconds, self._last_policy_eval, self.tick_seconds
        ):
            self._last_policy_eval = result.elapsed_seconds
            self._evaluate_policy(result, now)

        # 6. Finish any verification whose window has elapsed.
        self._maybe_complete_verification(result, now)

        # 7. Expire intent leases server-side.
        for lease in self.intents.expire_due(now):
            self._publish(
                EventType.INTENT_UPDATED,
                lease.model_dump(mode="json"),
                (
                    f"Priority lease {lease.intent_id} expired. The ordinary policy will be "
                    f"re-evaluated."
                ),
            )
            self._last_policy_eval = -POLICY_EVALUATION_INTERVAL_SECONDS

        # 8. Tell the agent's watchdog this tick completed. Only after the
        # whole tick, so a controller that hangs part-way stops the heartbeat.
        if self.live and self._lab_started:
            self.engine.heartbeat()

        self._record_frame(result.elapsed_seconds)

        if self.engine.is_finished:
            self.stop(completed=True)

    def _measurement_age_seconds(self, now: datetime) -> float:
        """Age of the newest usable measurement; infinite if there never was one."""
        if self._last_valid_measurement_at is None:
            return float("inf")
        return max(0.0, (now - self._last_valid_measurement_at).total_seconds())

    def _notice_agent_watchdog(self, result: TickResult) -> None:
        """Resynchronise if the agent's watchdog replaced our policy.

        The watchdog installs the known-safe profile on its own when our
        heartbeats stop. When the controller comes back it must not go on
        believing its earlier policy is installed: that would make its next
        decisions, and any claim of what is applied, wrong.
        """
        state = getattr(self.engine, "last_watchdog", None)
        if not state:
            return
        count = int(state.get("recovery_count") or 0)
        if self._agent_watchdog_recoveries is None:
            self._agent_watchdog_recoveries = count
            return
        if count <= self._agent_watchdog_recoveries:
            return
        self._agent_watchdog_recoveries = count
        recovery = state.get("last_recovery") or {}
        self.watchdog.record_external_recovery()
        self.enforcer.forget_installed()
        self.current_profile = None
        self._installed_marks = {}
        self._pending_verification = None
        # Re-evaluate at once rather than on the normal cadence.
        self._last_policy_eval = -POLICY_EVALUATION_INTERVAL_SECONDS
        self._publish(
            EventType.WATCHDOG_ALERT,
            {"agent_watchdog": state, "recovery": recovery},
            (
                "The laboratory agent's watchdog installed the known-safe profile after "
                f"{recovery.get('heartbeat_silence_seconds', '?')} s without a controller "
                f"heartbeat ({recovery.get('outcome', 'outcome unknown')}). "
                "The controller has resynchronised and will re-evaluate."
            ),
            EventSeverity.CRITICAL,
        )

    # ------------------------------------------------------------------

    def _update_flow_states(self, result: TickResult, now: datetime) -> None:
        seen: set[str] = set()
        for sample in result.flows:
            seen.add(sample.flow_id)
            classification = self.classifications.get(sample.flow_id)
            traffic_class = (
                classification.predicted_class if classification else TrafficClass.UNKNOWN
            )
            source = (
                classification.source if classification else ClassificationSource.SAFE_FALLBACK
            )
            device = next(
                (d for d in self.topology.devices if d.device_id == sample.device_id), None
            )
            existing = self.flow_states.get(sample.flow_id)

            state = FlowState(
                flow_id=sample.flow_id,
                device_id=sample.device_id,
                device_label=device.label if device else sample.device_id,
                direction=sample.direction,
                protocol=sample.protocol,
                traffic_class=traffic_class,
                classification_source=source,
                confidence=classification.calibrated_confidence if classification else None,
                started_at=existing.started_at if existing else now,
                last_update=now,
                bytes_per_second=round(sample.served_bps / 8.0, 2),
                packets_per_second=round(sample.packets_per_second, 2),
                demand_bytes_per_second=round(sample.demand_bps / 8.0, 2),
                served_fraction=round(sample.served_fraction, 4),
                flow_rtt_ms=round(sample.flow_rtt_ms, 2),
                queue_class=traffic_class.value,
                data_mode=self.data_mode,
                total_bytes=sample.total_bytes,
            )
            self.flow_states[sample.flow_id] = state
            self.flow_totals[sample.flow_id] = (
                traffic_class,
                sample.direction,
                sample.total_bytes,
            )

            if sample.just_started:
                self._publish(
                    EventType.FLOW_DETECTED,
                    state.model_dump(mode="json"),
                    f"New flow {sample.flow_id} detected on {state.device_label}.",
                )

        for flow_id in list(self.flow_states):
            if flow_id not in seen:
                self.flow_states.pop(flow_id)

    def _build_snapshot(self, result: TickResult, now: datetime) -> MetricsSnapshot:
        download = result.directions[Direction.DOWNLOAD]
        upload = result.directions[Direction.UPLOAD]
        capacity = self.capacity[Direction.DOWNLOAD].current(now)
        valid = result.measurement_valid

        per_direction = [
            DirectionMetrics(
                direction=d.direction,
                offered_mbps=round(d.offered_bps / 1_000_000.0, 4),
                served_mbps=round(d.served_bps / 1_000_000.0, 4),
                # The configured bottleneck is deliberately not exposed as a
                # measurement. It is the hidden quantity the estimator has to
                # discover, so publishing it would make the estimator untestable.
                link_rate_mbps=None,
                utilization_percent=None,
                # The gateway's own queue only. The simulator's physical
                # backlog includes the provider's buffer, which a real
                # gateway, and so this dashboard, cannot see.
                queue_bytes=round(d.gateway_backlog_bits / 8.0, 2),
                queue_packets=d.queue_packets,
                queue_occupancy_percent=round(d.queue_occupancy_percent, 3),
                queue_delay_ms=round(d.gateway_probe_delay_ms, 3),
                dropped_packets=d.dropped_packets,
            )
            for d in (download, upload)
        ]

        return MetricsSnapshot(
            experiment_id=self.experiment_id,
            timestamp=now,
            elapsed_seconds=round(result.elapsed_seconds, 3),
            data_mode=self.data_mode,
            download_mbps=round(download.served_bps / 1_000_000.0, 4),
            upload_mbps=round(upload.served_bps / 1_000_000.0, 4),
            usable_capacity_mbps=capacity.usable_capacity_mbps,
            capacity_quality=capacity.quality,
            # A tick without a usable probe reports nothing, not zero: the
            # dashboard shows a dash and a recording stores it as missing.
            rtt_ms=round(result.rtt_ms, 3) if valid else None,
            idle_baseline_rtt_ms=round(result.idle_baseline_rtt_ms, 3),
            added_delay_ms=round(result.added_delay_ms, 3) if valid else None,
            jitter_ms=round(result.jitter_ms, 3) if valid else None,
            packet_loss_percent=round(result.packet_loss_percent, 4) if valid else None,
            queue_packets=download.queue_packets,
            queue_occupancy_percent=round(download.queue_occupancy_percent, 3),
            active_flows=len([s for s in result.flows if s.active]),
            congestion_state=result.congestion_state,
            # Measured state and predicted risk are separate fields and never
            # derived from one another.
            congestion_prediction=RiskBand.UNAVAILABLE,
            policy_id=self.enforcer.installed_policy_id,
            policy_profile=self.current_profile.value if self.current_profile else None,
            per_direction=per_direction,
        )

    def _class_goodput(self, result: TickResult) -> dict[TrafficClass, float]:
        totals: dict[TrafficClass, float] = {}
        for sample in result.flows:
            state = self.flow_states.get(sample.flow_id)
            traffic_class = state.traffic_class if state else TrafficClass.UNKNOWN
            totals[traffic_class] = (
                totals.get(traffic_class, 0.0) + sample.served_bps / 1_000_000.0
            )
        return totals

    def _accumulate_window(
        self, window: MeasurementWindow, result: TickResult, snapshot: MetricsSnapshot
    ) -> None:
        window.add(
            added_delay_ms=result.added_delay_ms,
            jitter_ms=result.jitter_ms,
            packet_loss_percent=result.packet_loss_percent,
            queue_occupancy_percent=snapshot.queue_occupancy_percent or 0.0,
            class_goodput_mbps=self._class_goodput(result),
        )
        # Keep only the most recent verification window's worth of samples.
        limit = max(1, int(self.settings.verification_window_seconds / self.engine.dt))
        series_list = [
            window.added_delay_ms,
            window.jitter_ms,
            window.packet_loss_percent,
            window.queue_occupancy_percent,
            *window.class_goodput_mbps.values(),
        ]
        for series in series_list:
            if len(series) > limit:
                del series[:-limit]

    def _record_samples(self, snapshot: MetricsSnapshot, result: TickResult) -> None:
        def add(key: str, value: float | None) -> None:
            if value is not None:
                self._samples.setdefault(key, []).append(value)

        add("rtt_ms", snapshot.rtt_ms)
        add("added_delay_ms", snapshot.added_delay_ms)
        add("jitter_ms", snapshot.jitter_ms)
        add("packet_loss_percent", snapshot.packet_loss_percent)
        add("download_mbps", snapshot.download_mbps)
        add("upload_mbps", snapshot.upload_mbps)
        add("queue_occupancy_percent", snapshot.queue_occupancy_percent)
        add("queue_packets", float(snapshot.queue_packets or 0))
        add("usable_capacity_mbps", snapshot.usable_capacity_mbps)

        bulk = sum(
            s.served_bps / 1_000_000.0
            for s in result.flows
            if self.flow_states.get(s.flow_id)
            and self.flow_states[s.flow_id].traffic_class is TrafficClass.BULK
        )
        if any(
            self.flow_states.get(s.flow_id)
            and self.flow_states[s.flow_id].traffic_class is TrafficClass.BULK
            for s in result.flows
        ):
            self._samples.setdefault("bulk_goodput_mbps", []).append(bulk)
            if bulk <= 0.01:
                self.zero_progress_windows += 1

    # ------------------------------------------------------------------
    # Policy
    # ------------------------------------------------------------------

    def fixed_shaping_rates(self) -> tuple[float, float, float, float]:
        """Plan rates and the fixed shaped rates (download, upload, then shaped).

        The plan rate is the scenario's starting link speed: the number a
        person would type into a router's settings. It is read once, at the
        start; a later change in the link (a drop) is never seen, which is
        exactly what a fixed setting does.
        """
        params = self.config.parameters
        plan_down = float(
            params.get("bottleneck_download_mbps", self.scenario.default_download_mbps)
        )
        plan_up = float(params.get("bottleneck_upload_mbps", self.scenario.default_upload_mbps))
        fraction = self.settings.fixed_shaping_fraction
        return plan_down, plan_up, round(plan_down * fraction, 4), round(plan_up * fraction, 4)

    def _install_fixed_shaping(self, result: TickResult, now: datetime) -> None:
        """The fixed-shaping baseline: one FQ-CoDel queue at a fixed rate, once.

        It is the same single-class shape as the watchdog's known-safe profile,
        so the laboratory agent's own validation applies unchanged. The Safety
        Guard's adaptive checks (hold time, step size, capacity freshness) do
        not apply to a setting that never changes and reads no estimate.
        """
        plan_down, plan_up, down, up = self.fixed_shaping_rates()
        fraction = self.settings.fixed_shaping_fraction
        mode = self.config.mode
        queue = (
            QueueDiscipline.CAKE if mode in CAKE_MODES else QueueDiscipline.HTB_FQ_CODEL
        )
        autorate = (
            AutorateRange(
                min_download_mbps=round(plan_down * AUTORATE_MIN_FRACTION, 4),
                max_download_mbps=plan_down,
                min_upload_mbps=round(plan_up * AUTORATE_MIN_FRACTION, 4),
                max_upload_mbps=plan_up,
            )
            if mode is ExperimentMode.ADAPTIVE_CAKE
            else None
        )
        name, explanation = {
            ExperimentMode.FIXED_SHAPING: (
                "Fixed shaping",
                f"Fixed-shaping baseline: every flow shares one fair queue (FQ-CoDel) at "
                f"{fraction:.0%} of the plan rate ({down:g} of {plan_down:g} Mbps down). "
                "It is set once and never changed, and nothing is classified.",
            ),
            ExperimentMode.FIXED_CAKE: (
                "Fixed CAKE",
                f"Fixed CAKE baseline: every flow shares one CAKE queue at {fraction:.0%} "
                f"of the plan rate ({down:g} of {plan_down:g} Mbps down). It is set once "
                "and never changed, and nothing is classified.",
            ),
            ExperimentMode.ADAPTIVE_CAKE: (
                "Adaptive CAKE",
                f"Adaptive CAKE baseline: one CAKE queue starting at {down:g} Mbps down; "
                f"cake-autorate then moves it between {autorate.min_download_mbps:g} and "
                f"{plan_down:g} Mbps from its own delay pings. Nothing is classified and "
                "QoSense's capacity estimate is not used."
                if autorate is not None
                else "",
            ),
        }[mode]

        def one_queue(rate: float) -> list[ClassAllocation]:
            return [
                ClassAllocation(
                    traffic_class=TrafficClass.UNKNOWN,
                    ceiling_mbps=rate,
                    guaranteed_floor_mbps=0.0,
                    share_of_capacity_percent=100.0,
                )
            ]

        proposal = PolicyProposal(
            policy_id=new_policy_id(),
            experiment_id=self.experiment_id,
            profile=PolicyProfile.CONSERVATIVE_SAFE,
            created_at=now,
            data_mode=self.data_mode,
            reason_codes=[mode.value],
            explanation=explanation,
            class_allocations=one_queue(down),
            upload_class_allocations=one_queue(up),
            based_on_capacity_mbps=down,
            based_on_upload_capacity_mbps=up,
            queue=queue,
            autorate=autorate,
        )
        proposal = apply_safety_result(
            proposal,
            SafetyCheckResult(
                accepted=True,
                checks=[
                    SafetyCheck(
                        name="fixed_baseline_profile",
                        passed=True,
                        detail=(
                            "One class at a fixed rate, the same shape as the known-safe "
                            "profile. Validated again by the laboratory agent in LIVE."
                        ),
                    )
                ],
                evaluated_at=now,
            ),
        )
        self.current_proposal = proposal
        self._publish(
            EventType.POLICY_PROPOSED,
            proposal.model_dump(mode="json"),
            f"{name} baseline: one queue, nothing classified.",
        )
        if self.live:
            self.enforcer.set_flow_selectors([])
        enforcement = self.enforcer.apply_policy(proposal)
        self.policy_history.append(PolicyHistoryEntry(proposal=proposal, enforcement=enforcement))
        if enforcement.status not in (EnforcementStatus.SIMULATED, EnforcementStatus.APPLIED):
            self._publish(
                EventType.SYSTEM_ERROR,
                enforcement.model_dump(mode="json"),
                f"The {name.lower()} baseline could not be installed; it will be retried.",
                EventSeverity.CRITICAL,
            )
            return
        self.current_profile = proposal.profile
        self.last_policy_change_elapsed = result.elapsed_seconds
        self.policy_changes += 1
        self.shaped_total_mbps = down
        self._publish(
            EventType.POLICY_APPLIED,
            enforcement.model_dump(mode="json"),
            (
                f"{name} installed in {enforcement.apply_duration_ms:.2f} ms "
                + (
                    "and confirmed by reading real Linux traffic control state back."
                    if enforcement.status is EnforcementStatus.APPLIED
                    else "on the simulator. This is a simulated application, not live "
                    "Linux traffic control."
                )
            ),
            EventSeverity.SUCCESS,
        )
        self._publish(
            EventType.ENFORCEMENT_VERIFIED,
            (enforcement.read_back.model_dump(mode="json") if enforcement.read_back else {}),
            "Read-back matches the intended shaping state.",
        )

    def _evaluate_policy(self, result: TickResult, now: datetime) -> None:
        download_capacity = self.capacity[Direction.DOWNLOAD].current(now)
        upload_capacity = self.capacity[Direction.UPLOAD].current(now)

        class_demand: dict[TrafficClass, float] = {}
        upload_demand: dict[TrafficClass, float] = {}
        comparable: dict[TrafficClass, list[tuple[str, float]]] = {}
        for sample in result.flows:
            if not sample.active:
                continue
            state = self.flow_states.get(sample.flow_id)
            traffic_class = state.traffic_class if state else TrafficClass.UNKNOWN
            demand_mbps = sample.demand_bps / 1_000_000.0
            if sample.direction is Direction.DOWNLOAD:
                class_demand[traffic_class] = class_demand.get(traffic_class, 0.0) + demand_mbps
                comparable.setdefault(traffic_class, []).append((sample.flow_id, demand_mbps))
            else:
                upload_demand[traffic_class] = (
                    upload_demand.get(traffic_class, 0.0) + demand_mbps
                )

        evidence = any(
            c.decision.value == "ACCEPTED" for c in self.classifications.values()
        )
        prediction = self.congestion_predictor.predict_congestion(self.experiment_id)
        active_leases = self.intents.active(now)
        seconds_since_change = result.elapsed_seconds - self.last_policy_change_elapsed

        evaluating_event = self._publish(
            EventType.POLICY_EVALUATING,
            {
                "elapsed_seconds": result.elapsed_seconds,
                "class_demand_mbps": {k.value: round(v, 4) for k, v in class_demand.items()},
                "usable_capacity_mbps": download_capacity.usable_capacity_mbps,
                "capacity_quality": download_capacity.quality.value,
                "added_delay_ms": round(result.added_delay_ms, 3),
                "jitter_ms": round(result.jitter_ms, 3),
                "packet_loss_percent": round(result.packet_loss_percent, 4),
                "queue_occupancy_percent": round(
                    result.directions[Direction.DOWNLOAD].queue_occupancy_percent, 3
                ),
                "congestion_state": result.congestion_state.value,
                "congestion_prediction": prediction.model_dump(mode="json"),
                "classification_evidence": evidence,
                "active_intents": [lease.model_dump(mode="json") for lease in active_leases],
                "current_profile": self.current_profile.value if self.current_profile else None,
                "seconds_since_policy_change": round(seconds_since_change, 2),
            },
            "Evaluating candidate policies.",
        )

        inputs = PolicyInputs(
            experiment_id=self.experiment_id,
            mode=self.config.mode,
            data_mode=self.data_mode,
            now=now,
            elapsed_seconds=result.elapsed_seconds,
            class_demand_mbps=class_demand,
            comparable_flow_demand=comparable,
            download_capacity=download_capacity,
            upload_capacity=upload_capacity,
            upload_class_demand_mbps=upload_demand,
            added_delay_ms=result.added_delay_ms,
            jitter_ms=result.jitter_ms,
            packet_loss_percent=result.packet_loss_percent,
            queue_occupancy_percent=result.directions[
                Direction.DOWNLOAD
            ].queue_occupancy_percent,
            congestion_prediction=prediction,
            classification_evidence=evidence,
            current_profile=self.current_profile,
            current_allocations=self.enforcer.installed_allocations,
            seconds_since_policy_change=seconds_since_change,
            active_intent_classes=self.intent_classes(now),
            intent_valid=bool(active_leases),
            current_shaped_total_mbps=self.shaped_total_mbps or None,
            source_event_ids=[evaluating_event],
        )

        proposal = self.policy_engine.evaluate(inputs)
        profile_change = (
            proposal.profile is not PolicyProfile.KEEP_CURRENT
            and proposal.profile is not self.current_profile
        )
        # The same profile with materially different numbers is also a change.
        # Without this the controller could never resize a profile once it was
        # installed: in the laboratory a link that fell from 100 to 20 Mbps
        # stayed shaped at 53.6 Mbps because every later proposal kept the
        # same profile name. A resize waits for the normal minimum hold, and is
        # simply deferred until then rather than sent to the Safety Guard to be
        # rejected every second.
        tightening = (
            proposal.based_on_capacity_mbps is not None
            and self.shaped_total_mbps is not None
            and proposal.based_on_capacity_mbps
            < self.shaped_total_mbps * (1.0 - MATERIAL_TOTAL_FRACTION)
        )
        resize = (
            not profile_change
            and proposal.profile is not PolicyProfile.KEEP_CURRENT
            and self.current_profile is not None
            and (tightening or seconds_since_change >= self.settings.policy_min_hold_seconds)
            # A non-urgent resize waits until the previous change has been
            # verified; otherwise a refresh could land before the verifier's
            # window closes and the change would never be checked or rolled back.
            and (tightening or self._pending_verification is None)
            and self.capacity[Direction.DOWNLOAD].is_usable_for_policy(now)
            and _materially_different(
                proposal,
                self.enforcer.installed_allocations,
                self.shaped_total_mbps,
                download_capacity.usable_capacity_mbps,
            )
        )
        # In the laboratory a flow reaches its class through a port filter that
        # is installed only when a policy is applied. A flow that starts, or is
        # relabelled, after that stays in the default class: one television
        # received 0.6 of its 16 Mbps for a whole run that way. A changed
        # flow-to-class mapping is therefore a reason to re-apply, under the
        # same hold time as any other change.
        remark = (
            self.live
            and not profile_change
            and proposal.profile is not PolicyProfile.KEEP_CURRENT
            and self.current_profile is not None
            and seconds_since_change >= self.settings.policy_min_hold_seconds
            and self._pending_verification is None
            and self._current_marks() != self._installed_marks
        )
        resize = resize or remark
        is_change = profile_change or resize
        safety = self.safety_guard.evaluate(
            proposal,
            capacity=download_capacity,
            current_allocations=self.enforcer.installed_allocations,
            seconds_since_policy_change=seconds_since_change,
            measurement_age_seconds=self._measurement_age_seconds(now),
            bulk_demand_mbps=class_demand.get(TrafficClass.BULK, 0.0),
            intent_valid=bool(active_leases),
            intent_present=bool(active_leases),
            rollback_available=True,
            is_policy_change=is_change,
            now=now,
            tightening=resize and tightening,
            prediction=prediction,
            preemptive_switches_last_minute=sum(
                1 for at in self._preemptive_applied if result.elapsed_seconds - at < 60.0
            ),
            installed_total_mbps=self.shaped_total_mbps,
        )
        proposal = apply_safety_result(proposal, safety)
        self.current_proposal = proposal

        self._publish(
            EventType.POLICY_PROPOSED,
            proposal.model_dump(mode="json"),
            f"Policy engine selected {proposal.profile.value}.",
        )

        if not safety.accepted:
            self.safety_rejections += 1
            self.policy_history.append(PolicyHistoryEntry(proposal=proposal))
            self._publish(
                EventType.POLICY_REJECTED,
                proposal.model_dump(mode="json"),
                (
                    "Safety Guard rejected the proposal: "
                    + ", ".join(safety.rejection_reasons)
                    + ". The previous safe state is retained."
                ),
                EventSeverity.WARNING,
            )
            return

        if not is_change:
            self.policy_history.append(PolicyHistoryEntry(proposal=proposal))
            return

        # A change: snapshot the measurement window before enforcing so the
        # verifier has a genuine before picture.
        before_window = MeasurementWindow(
            added_delay_ms=list(self._rolling_window.added_delay_ms),
            jitter_ms=list(self._rolling_window.jitter_ms),
            packet_loss_percent=list(self._rolling_window.packet_loss_percent),
            queue_occupancy_percent=list(self._rolling_window.queue_occupancy_percent),
            class_goodput_mbps={
                k: list(v) for k, v in self._rolling_window.class_goodput_mbps.items()
            },
        )

        if self.live:
            # The data path recognises a flow by its generator port; the class
            # it is put in is the one the controller decided from behaviour.
            marks = self._current_marks()
            self.enforcer.set_flow_selectors(self.engine.flow_selectors(dict(marks)))
            self._pending_marks = marks
        enforcement = self.enforcer.apply_policy(proposal)
        entry = PolicyHistoryEntry(proposal=proposal, enforcement=enforcement)
        self.policy_history.append(entry)

        if enforcement.status in (EnforcementStatus.SIMULATED, EnforcementStatus.APPLIED):
            if self.live:
                self._installed_marks = self._pending_marks
            self.current_profile = proposal.profile
            self.last_policy_change_elapsed = result.elapsed_seconds
            self.policy_changes += 1
            if proposal.preemptive:
                self._preemptive_applied.append(result.elapsed_seconds)
            self.shaped_total_mbps = proposal.based_on_capacity_mbps or sum(
                a.ceiling_mbps for a in proposal.class_allocations
            )
            self._publish(
                EventType.POLICY_APPLIED,
                enforcement.model_dump(mode="json"),
                (
                    f"{proposal.profile.value} installed in "
                    f"{enforcement.apply_duration_ms:.2f} ms "
                    + (
                        "and confirmed by reading real Linux traffic control state back."
                        if enforcement.status is EnforcementStatus.APPLIED
                        else "on the simulator. This is a simulated application, not live "
                        "Linux traffic control."
                    )
                ),
                EventSeverity.SUCCESS,
            )
            self._publish(
                EventType.ENFORCEMENT_VERIFIED,
                (enforcement.read_back.model_dump(mode="json") if enforcement.read_back else {}),
                "Read-back matches the intended shaping state.",
            )
            self._pending_verification = (
                proposal.policy_id,
                before_window,
                MeasurementWindow(),
                result.elapsed_seconds,
                enforcement.snapshot_id,
            )
        else:
            self._publish(
                EventType.SYSTEM_ERROR,
                enforcement.model_dump(mode="json"),
                f"Enforcement failed: {enforcement.error}",
                EventSeverity.CRITICAL,
            )

    def _maybe_complete_verification(self, result: TickResult, now: datetime) -> None:
        if self._pending_verification is None:
            return
        policy_id, before, after, applied_at, snapshot_id = self._pending_verification
        if result.elapsed_seconds - applied_at < self.settings.verification_window_seconds:
            return

        verification = self.verifier.verify(policy_id, before, after, self.data_mode, now)
        self._pending_verification = None

        for entry in reversed(self.policy_history):
            if entry.proposal.policy_id == policy_id:
                entry.verification = verification
                break

        self._publish(
            EventType.VERIFICATION_COMPLETED,
            verification.model_dump(mode="json"),
            verification.explanation,
            (
                EventSeverity.SUCCESS
                if verification.outcome is VerificationOutcome.ACCEPTABLE
                else EventSeverity.WARNING
            ),
        )

        if verification.outcome is not VerificationOutcome.DEGRADED or snapshot_id is None:
            return

        self._publish(
            EventType.ROLLBACK_STARTED,
            {"policy_id": policy_id, "snapshot_id": snapshot_id},
            "Outcome degraded. Restoring the previous configuration.",
            EventSeverity.WARNING,
        )
        restore = self.enforcer.restore_snapshot(snapshot_id)
        self.rollbacks += 1
        restored_ok = restore.status in (
            EnforcementStatus.SIMULATED,
            EnforcementStatus.APPLIED,
        )
        if restored_ok:
            if not self.enforcer.installed_allocations:
                self.current_profile = None
                self.shaped_total_mbps = None
            self.last_policy_change_elapsed = result.elapsed_seconds
        self._publish(
            EventType.ROLLBACK_COMPLETED,
            restore.model_dump(mode="json"),
            (
                "Previous configuration restored and confirmed by read-back."
                if restored_ok
                else f"Rollback could not be confirmed: {restore.error}"
            ),
            EventSeverity.SUCCESS if restored_ok else EventSeverity.CRITICAL,
        )
        if not restored_ok:
            self._publish(
                EventType.WATCHDOG_ALERT,
                {"policy_id": policy_id, "snapshot_id": snapshot_id},
                "Restore could not be verified. Entering safe recovery.",
                EventSeverity.CRITICAL,
            )

    # ------------------------------------------------------------------
    # Report
    # ------------------------------------------------------------------

    @staticmethod
    def _summary(metric: str, unit: str, values: list[float]) -> MetricSummary:
        if not values:
            return MetricSummary(
                metric=metric, unit=unit, samples=0, median=None, p25=None,
                p75=None, minimum=None, maximum=None,
            )
        ordered = sorted(values)

        def percentile(fraction: float) -> float:
            if len(ordered) == 1:
                return ordered[0]
            position = fraction * (len(ordered) - 1)
            low = int(position)
            high = min(low + 1, len(ordered) - 1)
            weight = position - low
            return ordered[low] * (1 - weight) + ordered[high] * weight

        return MetricSummary(
            metric=metric,
            unit=unit,
            samples=len(values),
            median=round(statistics.median(ordered), 4),
            p25=round(percentile(0.25), 4),
            p75=round(percentile(0.75), 4),
            minimum=round(ordered[0], 4),
            maximum=round(ordered[-1], 4),
        )

    def report(self) -> ExperimentReport:
        units = {
            "rtt_ms": "ms",
            "added_delay_ms": "ms",
            "jitter_ms": "ms",
            "packet_loss_percent": "percent",
            "download_mbps": "Mbps",
            "upload_mbps": "Mbps",
            "queue_occupancy_percent": "percent",
            "queue_packets": "packets",
            "usable_capacity_mbps": "Mbps",
            "bulk_goodput_mbps": "Mbps",
        }
        summaries = [
            self._summary(metric, units.get(metric, ""), values)
            for metric, values in sorted(self._samples.items())
        ]

        # Fairness across comparable flows only: same class, same entitlement,
        # two or more flows. Computed over bytes delivered across the whole
        # run, not over one sampling interval.
        fairness: float | None = None
        basis = "Not computed: no class had two or more comparable flows."
        by_class: dict[TrafficClass, list[float]] = {}
        for traffic_class, direction, total_bytes in self.flow_totals.values():
            if direction is not Direction.DOWNLOAD:
                continue
            by_class.setdefault(traffic_class, []).append(float(total_bytes))
        for traffic_class, totals in by_class.items():
            if len(totals) < 2:
                continue
            index = jain_fairness_index(totals)
            if index is not None:
                fairness = index if fairness is None else min(fairness, index)
                basis = (
                    f"Jain's fairness index across {len(totals)} comparable "
                    f"{traffic_class.value} flows, over bytes delivered during the run."
                )

        bulk_bytes = sum(
            self.engine.total_bytes(flow_id)
            for flow_id, runtime in self.engine.flows.items()
            if runtime.spec.true_class is TrafficClass.BULK
        )

        # The limitations must describe the run that actually happened. A
        # live run that reported simulator caveats would understate what it
        # achieved exactly as badly as a simulated run overstating it.
        if self.live:
            limitations = [
                "Values are measurements taken in an isolated Linux laboratory on emulated "
                "network namespaces. They are not measurements of a real Internet service "
                "provider connection.",
                "Policy was applied with real Linux traffic control and each application was "
                "confirmed by reading the kernel's own queue discipline state back.",
                "The emulated bottleneck is configured by the laboratory and is never read by "
                "the capacity estimator, which has to discover the rate from delivered "
                "throughput and delay.",
                "Shaping below the measured rate can ratchet the capacity estimate downward, "
                "because the estimator then only ever observes the shaped rate. Compare the "
                "estimate against the configured laboratory rate when interpreting a run.",
            ]
        else:
            limitations = [
                "All values come from the deterministic simulator and are labelled SIMULATION. "
                "They are not measurements of a real network.",
                "No Linux traffic control was applied. Enforcement is simulated and reported as "
                "SIMULATED, never APPLIED.",
            ]
        limitations.append(
            f"Model 1 is {self.registry.status(MODEL_1).state.value}; "
            f"Model 2 is {self.registry.status(MODEL_2).state.value}."
        )
        if self.mode_availability.degraded:
            limitations.append(self.mode_availability.detail)
        if self.config.mode is ExperimentMode.TRADITIONAL_ADAPTIVE:
            limitations.append(
                "Traffic classes came from the deterministic rule set, which is the Mode 2 "
                "baseline, not a trained model."
            )

        return ExperimentReport(
            experiment_id=self.experiment_id,
            config=self.config,
            status=self.status,
            data_mode=self.data_mode,
            generated_at=datetime.now(UTC),
            duration_observed_seconds=round(self.engine.elapsed_seconds, 3),
            sample_count=len(self._samples.get("rtt_ms", [])),
            summaries=summaries,
            jain_fairness_index=round(fairness, 4) if fairness is not None else None,
            fairness_basis=basis,
            policy_changes=self.policy_changes,
            safety_rejections=self.safety_rejections,
            rollbacks=self.rollbacks,
            zero_progress_windows=self.zero_progress_windows,
            bulk_transferred_megabytes=round(bulk_bytes / 1_000_000.0, 3) if bulk_bytes else None,
            limitations=limitations,
        )


class ExperimentManager:
    """Owns every experiment and the single asynchronous loop that drives them."""

    def __init__(self, settings: Settings, registry: ModelRegistry, bus: EventBus) -> None:
        self.settings = settings
        self.registry = registry
        self.bus = bus
        self._runs: dict[str, Any] = {}  # ExperimentRuntime or ReplayRuntime
        self._next_tick: dict[str, float] = {}
        self.library = RecordingLibrary(
            Path(settings.curated_replays_dir) if settings.curated_replays_dir else None,
            Path(settings.recordings_dir) if settings.recordings_dir else None,
        )
        self._lab_health: Any = None
        self._lab_health_at = 0.0
        self._loop_task: asyncio.Task[None] | None = None
        self._stopping = False

    # -- registry -------------------------------------------------------

    def lab_health(self) -> Any:
        """Ask the laboratory agent whether it is there, cached briefly.

        A health check per request would add a network round trip to every
        page load, and the answer does not change that fast.
        """
        from app.lab.client import LabAgentHealth

        if not self.settings.lab_agent_url:
            return LabAgentHealth(
                reachable=False,
                detail=(
                    "No Ubuntu laboratory agent is configured, so LIVE data mode and real "
                    "Linux traffic control are unavailable."
                ),
            )
        now = time.monotonic()
        if self._lab_health is not None and now - self._lab_health_at < LAB_HEALTH_CACHE_SECONDS:
            return self._lab_health
        client = LabAgentClient(self.settings.lab_agent_url, self.settings.lab_agent_token)
        try:
            self._lab_health = client.health()
        finally:
            client.close()
        self._lab_health_at = now
        return self._lab_health

    def live_available(self) -> tuple[bool, str]:
        """Whether a LIVE run can be created, and why not when it cannot."""
        if not self.settings.enable_live_enforcement:
            return False, (
                "Live enforcement is disabled by configuration. Set "
                "QOSENSE_ENABLE_LIVE_ENFORCEMENT=true once a laboratory agent is running."
            )
        if not self.settings.lab_agent_url or not self.settings.lab_agent_token:
            return False, (
                "The laboratory agent's address and token must both be configured before "
                "LIVE mode can be used."
            )
        health = self.lab_health()
        if not health.reachable:
            return False, health.detail
        return True, "A laboratory agent is connected."

    def create(self, request: ExperimentCreateRequest) -> Any:
        if request.data_mode is DataMode.REPLAY:
            # A recording id is only ever resolved by lookup in the library.
            recording = self.library.get(request.recording_id or "")
            self._check_capacity()
            replay = ReplayRuntime(recording, self.bus, speed=request.replay_speed)
            self._runs[replay.experiment_id] = replay
            return replay
        if request.data_mode is DataMode.LIVE:
            # LIVE is only offered when an agent is genuinely there. The
            # interface must never present a live badge it cannot back up.
            available, reason = self.live_available()
            if not available:
                raise LiveModeUnavailable(reason)

        self._check_capacity()
        runtime = ExperimentRuntime(request, self.settings, self.registry, self.bus)
        self._runs[runtime.experiment_id] = runtime
        return runtime

    def _check_capacity(self) -> None:
        active = [
            r
            for r in self._runs.values()
            if r.status in (ExperimentStatus.RUNNING, ExperimentStatus.PAUSED)
        ]
        if len(active) >= self.settings.max_concurrent_experiments:
            raise RuntimeError(
                f"At most {self.settings.max_concurrent_experiments} experiments may be "
                f"active at once. Stop one before creating another."
            )

    def get(self, experiment_id: str) -> Any:
        return self._runs[experiment_id]

    def all(self) -> list[ExperimentRuntime]:
        return list(self._runs.values())

    def latest(self) -> ExperimentRuntime | None:
        running = [r for r in self._runs.values() if r.status is ExperimentStatus.RUNNING]
        if running:
            return running[-1]
        return list(self._runs.values())[-1] if self._runs else None

    def reset(self, experiment_id: str) -> ExperimentRuntime | ReplayRuntime:
        """Return the laboratory to a known baseline and rebuild the run."""
        existing = self._runs[experiment_id]
        existing.stop()
        self.bus.clear(experiment_id)
        if isinstance(existing, ReplayRuntime):
            replay = ReplayRuntime(existing.recording, self.bus, speed=existing.speed)
            self._runs[replay.experiment_id] = replay
            return replay
        request = ExperimentCreateRequest(
            scenario_id=existing.config.scenario_id,
            mode=existing.config.mode,
            data_mode=existing.config.data_mode,
            seed=existing.config.seed,
            duration_seconds=existing.config.duration_seconds,
            parameters=existing.config.parameters,
            repeat_label=existing.config.repeat_label,
        )
        replacement = ExperimentRuntime(request, self.settings, self.registry, self.bus)
        self._runs[replacement.experiment_id] = replacement
        return replacement

    # -- loop -----------------------------------------------------------

    async def _run_loop(self) -> None:
        # The shortest tick any run needs. A live run ticks slower than a
        # simulated one, so each run is advanced only when its own interval
        # has elapsed.
        while not self._stopping:
            started = asyncio.get_running_loop().time()
            interval = min(
                [self.settings.tick_seconds]
                + [r.tick_seconds for r in self._runs.values()]
            )
            now = asyncio.get_running_loop().time()
            for runtime in list(self._runs.values()):
                if runtime.status is not ExperimentStatus.RUNNING:
                    continue
                due = self._next_tick.get(runtime.experiment_id, 0.0)
                if now < due:
                    continue
                self._next_tick[runtime.experiment_id] = now + runtime.tick_seconds
                try:
                    runtime.tick()
                except Exception as exc:  # pragma: no cover - defensive
                    runtime.status = ExperimentStatus.FAILED
                    self.bus.publish(
                        event_type=EventType.SYSTEM_ERROR,
                        experiment_id=runtime.experiment_id,
                        data_mode=runtime.data_mode,
                        payload={"error": str(exc), "error_type": type(exc).__name__},
                        summary=f"Experiment failed: {exc}",
                        severity=EventSeverity.CRITICAL,
                    )
            # Sleep by the remaining slice so a slow tick does not accumulate
            # drift into the next one.
            elapsed = asyncio.get_running_loop().time() - started
            await asyncio.sleep(max(0.0, interval - elapsed))

    def start_loop(self) -> None:
        """Start the tick loop if it is not already running.

        Safe to call from a synchronous request handler, which runs in a
        worker thread with no event loop of its own. In that case the loop
        started at application startup is already doing the work.
        """
        if not self.settings.autorun_experiment_loop:
            return
        if self._loop_task is not None and not self._loop_task.done():
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        self._stopping = False
        self._loop_task = asyncio.create_task(self._run_loop())

    async def shutdown(self) -> None:
        self._stopping = True
        if self._loop_task is not None:
            self._loop_task.cancel()
            # CancelledError derives from BaseException, not Exception, so it
            # has to be named explicitly or it escapes and turns an ordinary
            # shutdown into a failed one.
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._loop_task
            self._loop_task = None
        for runtime in self._runs.values():
            if runtime.status is ExperimentStatus.RUNNING:
                runtime.stop()
