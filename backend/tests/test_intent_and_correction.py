"""User intent with a measurable effect, user corrections, and class hysteresis.

The case study requires "a temporary user intent such as prioritizing a work
call while retaining fairness" and that "classifiers must expose confidence
and allow correction of misclassification". Before 28 November 2026 an intent
changed nothing (identical runs with and without it) and no correction path
existed.
"""

from __future__ import annotations

from datetime import timedelta

from app.config import Settings
from app.control.policy_engine import INTENT_MAX_BUDGET_SHARE, PolicyEngine
from app.domain.enums import (
    ClassificationSource,
    DataMode,
    DeviceKind,
    Direction,
    ExperimentMode,
    IntentType,
    PolicyProfile,
    Protocol,
    TrafficClass,
)
from app.domain.experiment import ExperimentCreateRequest, FlowSpec, ScenarioDefinition
from app.runtime.experiment import CLASS_HOLD_WINDOWS, ExperimentRuntime
from app.state import AppState


def _squeeze() -> ScenarioDefinition:
    """A 3 Mbps link that cannot carry a 2.5 Mbps call and a 1.5 Mbps game."""
    flows = [
        FlowSpec(
            flow_id="call",
            device_id="laptop",
            direction=Direction.DOWNLOAD,
            protocol=Protocol.UDP,
            true_class=TrafficClass.INTERACTIVE,
            demand_model="CONSTANT_BITRATE",
            start_seconds=0,
            nominal_demand_mbps=2.5,
            mean_packet_bytes=760,
            packet_bytes_jitter=60,
        ),
        FlowSpec(
            flow_id="game",
            device_id="console",
            direction=Direction.DOWNLOAD,
            protocol=Protocol.UDP,
            true_class=TrafficClass.GAMING_LIKE,
            demand_model="CONSTANT_BITRATE",
            start_seconds=0,
            nominal_demand_mbps=1.5,
            mean_packet_bytes=200,
            packet_bytes_jitter=30,
        ),
        FlowSpec(
            flow_id="bulk",
            device_id="desktop",
            direction=Direction.DOWNLOAD,
            protocol=Protocol.TCP,
            true_class=TrafficClass.BULK,
            demand_model="GREEDY",
            start_seconds=5,
            nominal_demand_mbps=400,
            mean_packet_bytes=1460,
            packet_bytes_jitter=20,
        ),
    ]
    return ScenarioDefinition(
        scenario_id="squeeze",
        name="squeeze",
        summary="test",
        default_duration_seconds=90,
        default_download_mbps=3.0,
        default_upload_mbps=10.0,
        default_base_rtt_ms=20,
        queue_limit_packets=300,
        flows=flows,
        devices=[(f.device_id, f.device_id, DeviceKind.LAPTOP) for f in flows],
    )


def _run_squeeze(lease_target: str | None) -> dict[str, float]:
    settings = Settings(env="test", autorun_experiment_loop=False, traffic_classifier_path="")
    state = AppState.build(settings)
    runtime = ExperimentRuntime(
        ExperimentCreateRequest(
            scenario_id="squeeze",
            mode=ExperimentMode.TRADITIONAL_ADAPTIVE,
            data_mode=DataMode.SIMULATION,
            seed=3,
        ),
        settings,
        state.registry,
        state.bus,
        scenario=_squeeze(),
    )
    served = {"call": [0.0, 0.0], "game": [0.0, 0.0]}
    step = runtime.engine.step

    def observed():  # type: ignore[no-untyped-def]
        result = step()
        if result.elapsed_seconds >= 30:
            for f in result.flows:
                if f.flow_id in served and f.active:
                    served[f.flow_id][0] += f.served_bps
                    served[f.flow_id][1] += f.demand_bps
        return result

    runtime.engine.step = observed  # type: ignore[method-assign]
    runtime.start()
    while runtime.status.value == "RUNNING":
        runtime.tick()
        if (
            lease_target
            and runtime.engine.elapsed_seconds >= 10
            and not runtime.intents.all_leases()
        ):
            runtime.intents.create(
                experiment_id=runtime.experiment_id,
                target_type="DEVICE",
                target_id=lease_target,
                intent_type=IntentType.PRIORITIZE_INTERACTIVE,
                duration_seconds=600,
                reason="test",
                known_targets=runtime.known_targets(),
                now=runtime.engine._epoch + timedelta(seconds=runtime.engine.elapsed_seconds),
            )
    return {k: v[0] / v[1] for k, v in served.items()}


class TestIntentEffect:
    def test_a_device_lease_measurably_raises_that_device_s_share(self) -> None:
        without = _run_squeeze(None)
        with_lease = _run_squeeze("laptop")
        assert with_lease["call"] > without["call"] + 0.1

    def test_the_other_device_keeps_a_share_while_the_lease_is_active(self) -> None:
        with_lease = _run_squeeze("laptop")
        assert with_lease["game"] > 0.15

    def test_intent_ranks_first_but_is_capped_when_others_need_protection(self) -> None:
        engine = PolicyEngine(Settings())
        engine._intent_boost = (TrafficClass.INTERACTIVE,)
        demand = {TrafficClass.INTERACTIVE: 2.5, TrafficClass.GAMING_LIKE: 1.5}
        floors = engine._priority_floors(demand, 2.85)
        budget = 2.85 * 0.9
        assert floors[TrafficClass.INTERACTIVE] <= budget * INTENT_MAX_BUDGET_SHARE + 1e-6
        assert floors[TrafficClass.INTERACTIVE] > floors[TrafficClass.GAMING_LIKE]
        assert floors[TrafficClass.GAMING_LIKE] > 0

    def test_without_intent_the_protected_tier_is_shared(self) -> None:
        engine = PolicyEngine(Settings())
        floors = engine._priority_floors(
            {TrafficClass.INTERACTIVE: 2.5, TrafficClass.GAMING_LIKE: 1.5}, 2.85
        )
        ratio = floors[TrafficClass.INTERACTIVE] / floors[TrafficClass.GAMING_LIKE]
        assert abs(ratio - (2.5 * 1.25) / (1.5 * 1.25)) < 0.2

    def test_a_lease_lifts_only_the_classes_its_device_is_using(self) -> None:
        state = AppState.build(Settings(env="test", autorun_experiment_loop=False))
        runtime = state.manager.create(
            ExperimentCreateRequest(
                scenario_id="iso_during_call",
                mode=ExperimentMode.TRADITIONAL_ADAPTIVE,
                data_mode=DataMode.SIMULATION,
                seed=1,
                duration_seconds=30,
            )
        )
        runtime.start()
        for _ in range(60):
            runtime.tick()
        now = runtime.engine._epoch + timedelta(seconds=runtime.engine.elapsed_seconds)
        for target in ("laptop", "desktop"):
            runtime.intents.create(
                experiment_id=runtime.experiment_id,
                target_type="DEVICE",
                target_id=target,
                intent_type=IntentType.PRIORITIZE_INTERACTIVE,
                duration_seconds=60,
                reason="test",
                known_targets=runtime.known_targets(),
                now=now,
            )
        # The laptop carries the call; the desktop's bulk transfer is never lifted.
        assert runtime.intent_classes(now) == (TrafficClass.INTERACTIVE,)

    def test_rebalancing_honours_the_intent_too(self) -> None:
        engine = PolicyEngine(Settings())
        engine._intent_boost = (TrafficClass.GAMING_LIKE,)
        allocs = {
            a.traffic_class: a
            for a in engine._build_allocations(
                PolicyProfile.REBALANCE_CLASSES,
                {TrafficClass.INTERACTIVE: 2.5, TrafficClass.GAMING_LIKE: 1.5},
                2.85,
                [],
            )
            or []
        }
        assert (
            allocs[TrafficClass.GAMING_LIKE].guaranteed_floor_mbps
            >= allocs[TrafficClass.INTERACTIVE].guaranteed_floor_mbps * 0.5
        )


class TestCorrection:
    def _started(self, client):  # type: ignore[no-untyped-def]
        created = client.post(
            "/api/v1/experiments",
            json={
                "scenario_id": "iso_during_call",
                "mode": "TRADITIONAL_ADAPTIVE",
                "duration_seconds": 30,
            },
        )
        experiment_id = created.json()["config"]["experiment_id"]
        client.post(f"/api/v1/experiments/{experiment_id}/start")
        runtime = client.app.state.qosense.manager.get(experiment_id)
        for _ in range(30):
            runtime.tick()
        return experiment_id, runtime

    def test_a_correction_takes_effect_at_once_and_is_labelled(self, client) -> None:  # type: ignore[no-untyped-def]
        experiment_id, runtime = self._started(client)
        response = client.post(
            f"/api/v1/experiments/{experiment_id}/flows/tv1-stream/correction",
            json={"traffic_class": "BULK", "reason": "test correction"},
        )
        assert response.status_code == 201
        result = runtime.classifications["tv1-stream"]
        assert result.source is ClassificationSource.USER_CORRECTION
        assert result.predicted_class is TrafficClass.BULK
        assert result.calibrated_confidence is None
        events = client.get(f"/api/v1/events?experiment_id={experiment_id}&limit=500").json()[
            "events"
        ]
        assert any(e["type"] == "flow.corrected" for e in events)

    def test_the_classifier_keeps_running_and_its_view_is_kept_as_a_review_label(
        self, client
    ) -> None:  # type: ignore[no-untyped-def]
        experiment_id, runtime = self._started(client)
        client.post(
            f"/api/v1/experiments/{experiment_id}/flows/call-down/correction",
            json={"traffic_class": "GAMING_LIKE"},
        )
        for _ in range(30):
            runtime.tick()
        labels = client.get(f"/api/v1/experiments/{experiment_id}/corrections").json()
        assert labels[0]["corrected_class"] == "GAMING_LIKE"
        assert labels[0]["classifier_views"], "the classifier's own answers are recorded"
        assert runtime.classifications["call-down"].predicted_class is TrafficClass.GAMING_LIKE

    def test_cancelling_hands_the_decision_back_to_the_classifier(self, client) -> None:  # type: ignore[no-untyped-def]
        experiment_id, runtime = self._started(client)
        url = f"/api/v1/experiments/{experiment_id}/flows/call-down/correction"
        client.post(url, json={"traffic_class": "GAMING_LIKE"})
        assert client.delete(url).status_code == 200
        for _ in range(15):
            runtime.tick()
        assert (
            runtime.classifications["call-down"].source is not ClassificationSource.USER_CORRECTION
        )
        assert client.delete(url).status_code == 404

    def test_unknown_is_not_a_correction_and_unknown_flows_are_refused(self, client) -> None:  # type: ignore[no-untyped-def]
        experiment_id, _ = self._started(client)
        base = f"/api/v1/experiments/{experiment_id}/flows"
        assert (
            client.post(
                f"{base}/call-down/correction", json={"traffic_class": "UNKNOWN"}
            ).status_code
            == 422
        )
        assert (
            client.post(
                f"{base}/no-such-flow/correction", json={"traffic_class": "BULK"}
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"{base}/call-down/correction", json={"traffic_class": "rm -rf"}
            ).status_code
            == 422
        )


class TestHysteresis:
    def test_a_confident_class_is_held_through_a_few_unknown_windows(self) -> None:
        state = AppState.build(Settings(env="test", autorun_experiment_loop=False))
        runtime = state.manager.create(
            ExperimentCreateRequest(
                scenario_id="iso_during_call",
                mode=ExperimentMode.TRADITIONAL_ADAPTIVE,
                data_mode=DataMode.SIMULATION,
                seed=1,
                duration_seconds=30,
            )
        )
        runtime.start()
        for _ in range(30):
            runtime.tick()
        previous = runtime.classifications["call-down"]
        assert previous.predicted_class is TrafficClass.INTERACTIVE
        unknown = previous.model_copy(
            update={"predicted_class": TrafficClass.UNKNOWN, "reason": "RULE_NO_MATCH"}
        )
        for i in range(1, CLASS_HOLD_WINDOWS + 1):
            held = runtime._with_hysteresis("call-down", unknown)
            runtime.classifications["call-down"] = held
            assert held.predicted_class is TrafficClass.INTERACTIVE
            assert held.reason.startswith(f"HELD_AFTER_UNKNOWN_{i}_")
        demoted = runtime._with_hysteresis("call-down", unknown)
        assert demoted.predicted_class is TrafficClass.UNKNOWN


class TestClockAlignment:
    def test_a_lease_created_through_the_api_expires_on_time_after_a_late_start(
        self, client
    ) -> None:  # type: ignore[no-untyped-def]
        from datetime import UTC, datetime

        created = client.post(
            "/api/v1/experiments",
            json={"scenario_id": "iso_during_call", "mode": "TRADITIONAL_ADAPTIVE"},
        )
        experiment_id = created.json()["config"]["experiment_id"]
        runtime = client.app.state.qosense.manager.get(experiment_id)
        # Simulate pressing Start two minutes after creating the experiment.
        runtime.engine._epoch -= timedelta(seconds=120)
        client.post(f"/api/v1/experiments/{experiment_id}/start")
        for _ in range(10):
            runtime.tick()
        sim_now = runtime.engine._epoch + timedelta(seconds=runtime.engine.elapsed_seconds)
        assert abs((sim_now - datetime.now(UTC)).total_seconds()) < 5
        lease = client.post(
            "/api/v1/intents",
            json={"experiment_id": experiment_id, "target_id": "laptop", "duration_seconds": 60},
        ).json()
        assert 55 <= lease["remaining_seconds"] <= 60
