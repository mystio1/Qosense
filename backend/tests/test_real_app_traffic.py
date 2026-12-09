"""The real application traffic scenario: replayed recordings, laboratory only."""

from __future__ import annotations

import json
import statistics
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.domain.enums import DataMode, Direction, ExperimentMode, Protocol
from app.domain.experiment import ExperimentCreateRequest
from app.simulation.scenarios import ISO_DURING_CALL, REAL_APP_TRAFFIC
from app.simulation.traces import PACKET_TRACE_SOURCE

PACKET_TRACES = Path(__file__).resolve().parents[2] / "lab" / "agent" / "packet_traces"
REPLAYED = {
    "call-down": ("meet_call", "D"),
    "call-up": ("meet_call", "U"),
    "tv1-stream": ("quic_stream", "D"),
    "web-phone": ("web_browse", "D"),
}


def _flows():
    return {f.flow_id: f for f in REAL_APP_TRAFFIC.flows}


def test_same_household_as_the_disc_image_scenario() -> None:
    assert [f.flow_id for f in REAL_APP_TRAFFIC.flows] == [
        f.flow_id for f in ISO_DURING_CALL.flows
    ]
    for original in ISO_DURING_CALL.flows:
        flow = _flows()[original.flow_id]
        assert flow.direction == original.direction
        assert flow.true_class == original.true_class
        assert flow.start_seconds == original.start_seconds
    assert REAL_APP_TRAFFIC.live_only


def test_replayed_flows_declare_the_recordings_own_averages() -> None:
    """The figures shown for each replayed flow are computed from its packet file."""
    for flow_id, (trace_id, way) in REPLAYED.items():
        data = json.loads((PACKET_TRACES / f"{trace_id}.json").read_text(encoding="utf-8"))
        sizes = [size for _, size, w in data["packets"] if w == way]
        mbps = sum(sizes) * 8 / data["duration_seconds"] / 1e6
        flow = _flows()[flow_id]
        assert flow.protocol == Protocol.UDP
        assert flow.nominal_demand_mbps == pytest.approx(mbps, abs=0.006)
        assert flow.mean_packet_bytes == statistics.median(sizes)
        assert data["source"]["licence"] == PACKET_TRACE_SOURCE["licence"] == "CC BY 4.0"


def test_the_download_and_game_are_not_replayed() -> None:
    flows = _flows()
    assert flows["iso-download"].protocol == Protocol.TCP
    assert flows["iso-download"].direction == Direction.DOWNLOAD
    assert flows["game-down"] == next(f for f in ISO_DURING_CALL.flows if f.flow_id == "game-down")


def test_refused_in_simulation() -> None:
    with pytest.raises(ValidationError):
        ExperimentCreateRequest(
            scenario_id="real_app_traffic",
            mode=ExperimentMode.CLASSIFIER_ONLY,
            data_mode=DataMode.SIMULATION,
        )


def test_results_endpoint_names_the_recordings(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from app.api import v1
    from app.main import create_app

    monkeypatch.setattr(v1, "_LIVE_RESULTS", tmp_path / "mode_comparison_live.json")
    (tmp_path / "real_world_apps.json").write_text(
        json.dumps(
            {
                "data_mode": "LIVE",
                "repeats_requested": 1,
                "runs": [
                    {
                        "scenario_id": "real_app_traffic",
                        "mode": "NO_QOS",
                        "status": "COMPLETED",
                        "added_delay_p95_ms": 120.0,
                    }
                ],
                "summary": {"real_app_traffic": {"NO_QOS": {"added_delay_p95_ms": 120.0}}},
            }
        ),
        encoding="utf-8",
    )
    with TestClient(create_app()) as client:
        body = client.get("/api/v1/results/real-world").json()
    (test,) = body["tests"]
    assert test["test_id"] == "real_apps"
    assert test["trace_source"]["doi"] == "10.5281/zenodo.7301756"
    assert test["link_profile"] is None
