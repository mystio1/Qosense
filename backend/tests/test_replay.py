"""REPLAY: a recorded LIVE run played back, labelled as such, and read-only.

A LIVE run is recorded against a fake laboratory agent, then replayed through
the public API. The checks are the ones that matter for honesty: nothing in a
replay may carry the LIVE label, a recorded "applied" is presented as recorded,
a replay cannot be changed, and a recording is only ever found by lookup.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.enums import DataMode, EnforcementStatus
from app.domain.policy import EnforcementResult
from app.main import create_app
from tests.test_watchdog_live import FakeAgent


class _Agent(FakeAgent):
    def health(self) -> Any:
        from app.lab.client import LabAgentHealth

        return LabAgentHealth(reachable=True, detail="fake", agent_version="test",
                              laboratory_built=True)

    def close(self) -> None:
        return None


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    agent = _Agent()
    factory = lambda *a, **k: agent  # noqa: E731
    monkeypatch.setattr("app.runtime.experiment.LabAgentClient", factory)
    monkeypatch.setattr("app.control.lab_enforcer.LabAgentClient", factory)
    clock = _Clock()
    monkeypatch.setattr("app.replay.runtime.time.monotonic", clock)
    settings = Settings(
        env="test", autorun_experiment_loop=False, traffic_classifier_path="",
        lab_agent_url="http://agent.invalid", lab_agent_token="t",
        enable_live_enforcement=True,
        recordings_dir=str(tmp_path / "recordings"),
        curated_replays_dir=str(tmp_path / "curated"),
    )
    with TestClient(create_app(settings)) as client:
        yield client, agent, clock, tmp_path


def _record_live_run(client: TestClient, agent: _Agent, ticks: int = 40) -> str:
    created = client.post("/api/v1/experiments", json={
        "scenario_id": "iso_during_call", "mode": "TRADITIONAL_ADAPTIVE",
        "data_mode": "LIVE", "seed": 1,
    })
    assert created.status_code == 201, created.text
    experiment_id = created.json()["config"]["experiment_id"]
    runtime = client.app.state.qosense.manager.get(experiment_id)
    runtime.start()
    for _ in range(ticks):
        runtime.tick()
    runtime.stop(completed=True)
    assert agent.applied, "the recorded run should include a real (fake-agent) apply"
    return experiment_id


def _replay(client: TestClient, recording_id: str) -> str:
    created = client.post("/api/v1/experiments", json={
        "scenario_id": "ignored", "mode": "NO_QOS", "data_mode": "REPLAY",
        "recording_id": recording_id, "replay_speed": 4.0,
    })
    assert created.status_code == 201, created.text
    return created.json()["config"]["experiment_id"]


def _play_to_end(client: TestClient, clock: _Clock, replay_id: str) -> None:
    runtime = client.app.state.qosense.manager.get(replay_id)
    runtime.start()
    for _ in range(500):
        clock.now += 0.2
        runtime.tick()
        if runtime.status.value == "COMPLETED":
            return
    pytest.fail("the replay never finished")


def _all_values(obj: Any, key: str) -> list[Any]:
    found: list[Any] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == key:
                found.append(v)
            found += _all_values(v, key)
    elif isinstance(obj, list):
        for item in obj:
            found += _all_values(item, key)
    return found


class TestRecording:
    def test_a_live_run_is_recorded_completely(self, setup) -> None:  # type: ignore[no-untyped-def]
        client, agent, _, tmp_path = setup
        source = _record_live_run(client, agent)
        listed = client.get("/api/v1/recordings").json()
        assert len(listed) == 1
        entry = listed[0]
        assert entry["complete"] is True
        assert entry["source_experiment_id"] == source
        assert entry["source_data_mode"] == "LIVE"
        assert entry["event_count"] > 0
        assert entry["curated"] is False

    def test_a_simulated_run_is_not_recorded(self, setup) -> None:  # type: ignore[no-untyped-def]
        client, _, _, _ = setup
        created = client.post("/api/v1/experiments", json={
            "scenario_id": "iso_during_call", "mode": "TRADITIONAL_ADAPTIVE",
        }).json()
        runtime = client.app.state.qosense.manager.get(created["config"]["experiment_id"])
        runtime.start()
        for _ in range(10):
            runtime.tick()
        runtime.stop()
        assert client.get("/api/v1/recordings").json() == []


class TestReplayIsLabelled:
    def test_every_replayed_event_is_replay_and_nothing_says_live(self, setup) -> None:  # type: ignore[no-untyped-def]
        client, agent, clock, _ = setup
        _record_live_run(client, agent)
        recording_id = client.get("/api/v1/recordings").json()[0]["recording_id"]
        replay_id = _replay(client, recording_id)
        _play_to_end(client, clock, replay_id)

        events = client.get(
            "/api/v1/events", params={"experiment_id": replay_id, "limit": 2000}
        ).json()["events"]
        assert len(events) > 10
        assert {e["data_mode"] for e in events} == {"REPLAY"}
        assert "LIVE" not in _all_values(events, "data_mode")
        replayed = [e for e in events if e["summary"].startswith("[Recorded]")]
        assert replayed, "recorded events should be marked as recorded"

    def test_a_recorded_apply_stays_applied_but_is_marked_replay(self, setup) -> None:  # type: ignore[no-untyped-def]
        client, agent, clock, _ = setup
        _record_live_run(client, agent)
        recording_id = client.get("/api/v1/recordings").json()[0]["recording_id"]
        replay_id = _replay(client, recording_id)
        _play_to_end(client, clock, replay_id)

        applied = client.get("/api/v1/events", params={
            "experiment_id": replay_id, "event_type": "policy.applied", "limit": 100,
        }).json()["events"]
        assert applied
        for event in applied:
            assert event["payload"]["status"] == "APPLIED"
            assert event["payload"]["data_mode"] == "REPLAY"

    def test_the_rest_views_serve_the_recorded_state_as_replay(self, setup) -> None:  # type: ignore[no-untyped-def]
        client, agent, clock, _ = setup
        _record_live_run(client, agent)
        recording_id = client.get("/api/v1/recordings").json()[0]["recording_id"]
        replay_id = _replay(client, recording_id)
        _play_to_end(client, clock, replay_id)
        q = {"experiment_id": replay_id}

        state = client.get(f"/api/v1/experiments/{replay_id}").json()
        assert state["config"]["data_mode"] == "REPLAY"
        assert state["notes"][0].startswith("Replay of LIVE experiment")
        snapshot = client.get("/api/v1/metrics/current", params=q).json()
        assert snapshot["data_mode"] == "REPLAY"
        assert snapshot["experiment_id"] == replay_id
        assert client.get("/api/v1/flows", params=q).json()
        policy = client.get("/api/v1/policies/current", params=q).json()
        assert policy["data_mode"] == "REPLAY"
        assert client.get("/api/v1/topology", params=q).status_code == 200
        report = client.get(f"/api/v1/experiments/{replay_id}/report").json()
        assert report["data_mode"] == "REPLAY"
        assert report["limitations"][0].startswith("Replay of LIVE experiment")

    def test_events_replay_in_the_recorded_order(self, setup) -> None:  # type: ignore[no-untyped-def]
        client, agent, clock, tmp_path = setup
        _record_live_run(client, agent)
        listed = client.get("/api/v1/recordings").json()[0]
        path = tmp_path / "recordings" / f"{listed['recording_id']}.jsonl.gz"
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            recorded = [
                json.loads(line)["event"]["type"]
                for line in handle
                if json.loads(line)["kind"] == "event"
            ]
        replay_id = _replay(client, listed["recording_id"])
        _play_to_end(client, clock, replay_id)
        events = client.get(
            "/api/v1/events", params={"experiment_id": replay_id, "limit": 2000}
        ).json()["events"]
        replayed = [e["type"] for e in events if e["summary"].startswith("[Recorded]")]
        assert replayed == recorded


class TestReplayIsReadOnly:
    def test_a_replay_cannot_be_given_a_lease_or_a_correction(self, setup) -> None:  # type: ignore[no-untyped-def]
        client, agent, clock, _ = setup
        _record_live_run(client, agent)
        recording_id = client.get("/api/v1/recordings").json()[0]["recording_id"]
        replay_id = _replay(client, recording_id)
        _play_to_end(client, clock, replay_id)

        lease = client.post("/api/v1/intents", json={
            "target_type": "DEVICE", "target_id": "laptop",
            "intent_type": "PRIORITIZE_INTERACTIVE",
            "duration_seconds": 60, "experiment_id": replay_id,
        })
        assert lease.status_code == 409, lease.text
        assert "replay" in lease.json()["detail"]
        correction = client.post(
            f"/api/v1/experiments/{replay_id}/flows/call-down/correction",
            json={"traffic_class": "BULK"},
        )
        assert correction.status_code == 409


class TestRecordingLookup:
    @pytest.mark.parametrize("bad", ["../secrets", "..", "a/b", "UPPER", "", "x" * 200])
    def test_a_recording_id_that_is_not_a_plain_name_is_refused(self, setup, bad: str) -> None:  # type: ignore[no-untyped-def]
        client, _, _, _ = setup
        response = client.post("/api/v1/experiments", json={
            "scenario_id": "x", "mode": "NO_QOS", "data_mode": "REPLAY", "recording_id": bad,
        })
        assert response.status_code == 422

    def test_an_unknown_recording_is_not_found(self, setup) -> None:  # type: ignore[no-untyped-def]
        client, _, _, _ = setup
        response = client.post("/api/v1/experiments", json={
            "scenario_id": "x", "mode": "NO_QOS", "data_mode": "REPLAY",
            "recording_id": "no-such-recording",
        })
        assert response.status_code == 404

    def test_replay_without_a_recording_is_refused(self, setup) -> None:  # type: ignore[no-untyped-def]
        client, _, _, _ = setup
        response = client.post("/api/v1/experiments", json={
            "scenario_id": "x", "mode": "NO_QOS", "data_mode": "REPLAY",
        })
        assert response.status_code == 422

    def test_an_interrupted_recording_is_listed_but_cannot_be_replayed(self, setup) -> None:  # type: ignore[no-untyped-def]
        client, agent, _, tmp_path = setup
        _record_live_run(client, agent)
        listed = client.get("/api/v1/recordings").json()[0]
        path = tmp_path / "recordings" / f"{listed['recording_id']}.jsonl.gz"
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            lines = handle.readlines()
        truncated = tmp_path / "recordings" / "interrupted-run.jsonl.gz"
        with gzip.open(truncated, "wt", encoding="utf-8") as handle:
            handle.writelines(lines[:-1])  # no footer

        entry = next(
            r for r in client.get("/api/v1/recordings").json()
            if r["recording_id"] == "interrupted-run"
        )
        assert entry["complete"] is False
        response = client.post("/api/v1/experiments", json={
            "scenario_id": "x", "mode": "NO_QOS", "data_mode": "REPLAY",
            "recording_id": "interrupted-run",
        })
        assert response.status_code == 422

    def test_replay_appears_as_a_supported_data_mode_once_a_recording_exists(self, setup) -> None:  # type: ignore[no-untyped-def]
        client, agent, _, _ = setup
        assert "REPLAY" not in client.get("/api/v1/system/status").json()["supported_data_modes"]
        _record_live_run(client, agent)
        assert "REPLAY" in client.get("/api/v1/system/status").json()["supported_data_modes"]


def test_applied_can_never_carry_the_simulation_label() -> None:
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    with pytest.raises(ValueError, match="reserved"):
        EnforcementResult(
            policy_id="p", transaction_id="t", status=EnforcementStatus.APPLIED,
            data_mode=DataMode.SIMULATION, requested_at=now, completed_at=now,
            apply_duration_ms=1.0,
        )


class TestRecordingSize:
    def test_policy_history_is_recorded_as_changes_not_rewritten(self, setup) -> None:  # type: ignore[no-untyped-def]
        client, agent, clock, tmp_path = setup
        _record_live_run(client, agent, ticks=60)
        listed = client.get("/api/v1/recordings").json()[0]
        path = tmp_path / "recordings" / f"{listed['recording_id']}.jsonl.gz"
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            records = [json.loads(line) for line in handle]
        frames = [r["view"] for r in records if r["kind"] == "frame"]
        assert not any("policy_history" in f for f in frames)
        upserts = [e for f in frames for e in f.get("policy_history_upserts", [])]
        assert upserts, "policy decisions should be recorded"
        # Each entry is written when it appears and again only when it changes.
        source = client.app.state.qosense.manager.get(listed["source_experiment_id"])
        assert len(upserts) < 3 * max(1, len(source.policy_history))

    def test_the_replayed_history_matches_the_recorded_run(self, setup) -> None:  # type: ignore[no-untyped-def]
        client, agent, clock, _ = setup
        source_id = _record_live_run(client, agent, ticks=60)
        source = client.app.state.qosense.manager.get(source_id)
        recording_id = client.get("/api/v1/recordings").json()[0]["recording_id"]
        replay_id = _replay(client, recording_id)
        _play_to_end(client, clock, replay_id)
        replay = client.app.state.qosense.manager.get(replay_id)
        expected = [e.proposal.policy_id for e in source.policy_history[-40:]]
        assert [e.proposal.policy_id for e in replay.policy_history] == expected


class TestPrivilegedSidecar:
    def test_emulator_truth_is_recorded_beside_the_run_and_never_offered(self, setup) -> None:  # type: ignore[no-untyped-def]
        client, agent, _, tmp_path = setup
        original = agent.get_metrics

        def with_truth(window_seconds: float = 2.0) -> dict:  # type: ignore[type-arg]
            payload = original(window_seconds)
            payload["emulator_truth"] = {
                "queues": {"bottleneck_download": {"queue_packets": 321}},
                "link": {"download_mbps": 100.0, "upload_mbps": 20.0},
            }
            return payload

        agent.get_metrics = with_truth  # type: ignore[method-assign]
        _record_live_run(client, agent, ticks=12)
        folder = tmp_path / "recordings"
        sidecars = list(folder.glob("*.privileged.jsonl.gz"))
        assert len(sidecars) == 1
        with gzip.open(sidecars[0], "rt", encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle]
        assert len(rows) == 12
        assert rows[-1]["emulator_truth"]["queues"]["bottleneck_download"]["queue_packets"] == 321
        # Never offered for replay, and absent from what replay serves.
        listed = client.get("/api/v1/recordings").json()
        assert len(listed) == 1 and "privileged" not in listed[0]["recording_id"]
        main = next(p for p in folder.glob("*.jsonl.gz") if "privileged" not in p.name)
        with gzip.open(main, "rt", encoding="utf-8") as handle:
            assert "\"queue_packets\":321" not in handle.read()
