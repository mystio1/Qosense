"""The LIVE adapter hands the controller only what a real gateway can measure.

The laboratory can read the emulated provider's queues. A real home gateway
cannot, so those readings must never reach the controller, the capacity
estimator, a model or the dashboard. They are kept aside as emulator truth,
for labels and validation only.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from app.domain.enums import CongestionState, Direction
from app.lab.source import LabDataSource
from app.simulation.engine import ADDED_DELAY_BUFFERBLOAT_MS


def _payload(
    *,
    bottleneck_packets: int = 0,
    gateway_download_packets: int = 0,
    directions: dict[str, Any] | None = None,
    rtt_ms: float = 20.0,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "elapsed_seconds": 1.0,
        "probe": {"rtt_ms": rtt_ms, "rtt_min_ms": 20.0, "jitter_ms": 1.0,
                  "packet_loss_percent": 0.0},
        "flows": {
            "iso-download": {"direction": "DOWNLOAD", "protocol": "TCP",
                             "throughput_mbps": 40.0, "running": True,
                             "mean_packet_bytes": 1448.0, "total_bytes": 1_000_000},
            "call-up": {"direction": "UPLOAD", "protocol": "UDP",
                        "throughput_mbps": 1.5, "running": True,
                        "mean_packet_bytes": 200.0, "total_bytes": 10_000},
        },
        "classes": {"download": {}, "upload": {}},
        "queues": {
            "gateway_download": {"queue_packets": gateway_download_packets,
                                 "queue_bytes": gateway_download_packets * 1500,
                                 "dropped_packets": 0},
            "gateway_upload": {"queue_packets": 0, "queue_bytes": 0, "dropped_packets": 0},
        },
        "emulator_truth": {
            "queues": {
                "bottleneck_download": {"queue_packets": bottleneck_packets,
                                        "queue_bytes": bottleneck_packets * 1500},
                "bottleneck_upload": {"queue_packets": 0, "queue_bytes": 0},
            }
        },
    }
    if directions is not None:
        payload["directions"] = directions
    return payload


class _FakeClient:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.calls = 0

    def get_metrics(self, window_seconds: float = 2.0) -> dict[str, Any]:
        self.calls += 1
        sample = copy.deepcopy(self.payload)
        sample["elapsed_seconds"] = float(self.calls)
        return sample


def _source(payload: dict[str, Any]) -> LabDataSource:
    return LabDataSource(
        _FakeClient(payload),  # type: ignore[arg-type]
        scenario_id="iso_during_call",
        experiment_id="exp-test",
        parameters={},
        duration_seconds=60.0,
        tick_seconds=1.0,
    )


def _controller_view(tick: Any) -> dict[str, Any]:
    """Every field of a tick the control loop can read."""
    return {
        "directions": {
            d: (s.offered_bps, s.served_bps, s.backlog_bits, s.queue_packets,
                s.queue_occupancy_percent, s.gateway_backlog_bits, s.dropped_packets)
            for d, s in tick.directions.items()
        },
        "added_delay_ms": tick.added_delay_ms,
        "congestion_state": tick.congestion_state,
        "flows": sorted((f.flow_id, f.served_bps) for f in tick.flows),
    }


class TestEmulatorTruthStaysOut:
    def test_controller_view_is_unchanged_when_only_the_provider_queue_changes(self) -> None:
        empty = _source(_payload(bottleneck_packets=0)).step()
        full = _source(_payload(bottleneck_packets=850)).step()
        assert _controller_view(empty) == _controller_view(full)

    def test_the_provider_queue_is_kept_aside_for_labels(self) -> None:
        source = _source(_payload(bottleneck_packets=850))
        source.step()
        assert source.last_emulator_truth is not None
        truth = source.last_emulator_truth["queues"]["bottleneck_download"]
        assert truth["queue_packets"] == 850

    def test_the_gateway_queue_is_what_the_controller_sees(self) -> None:
        tick = _source(_payload(gateway_download_packets=90, bottleneck_packets=850)).step()
        download = tick.directions[Direction.DOWNLOAD]
        assert download.queue_packets == 90
        assert download.queue_occupancy_percent == pytest.approx(10.0)

    def test_bufferbloat_is_judged_from_delay_not_from_the_hidden_queue(self) -> None:
        source = _source(_payload(rtt_ms=20.0 + ADDED_DELAY_BUFFERBLOAT_MS + 50.0))
        states = [source.step().congestion_state for _ in range(4)]
        assert states[-1] is CongestionState.BUFFERBLOAT


class TestDirectionalRates:
    def test_offered_and_served_come_from_different_counters(self) -> None:
        directions = {
            "download": {"offered_mbps": 52.0, "served_mbps": 45.0},
            "upload": {"offered_mbps": 2.0, "served_mbps": 1.9},
        }
        tick = _source(_payload(directions=directions)).step()
        down = tick.directions[Direction.DOWNLOAD]
        up = tick.directions[Direction.UPLOAD]
        assert down.offered_bps == pytest.approx(52e6)
        assert down.served_bps == pytest.approx(45e6)
        assert up.offered_bps == pytest.approx(2e6)
        assert up.served_bps == pytest.approx(1.9e6)

    def test_without_interface_rates_offered_never_exceeds_what_was_delivered(self) -> None:
        tick = _source(_payload(directions=None)).step()
        down = tick.directions[Direction.DOWNLOAD]
        assert down.served_bps == pytest.approx(40e6)
        assert down.offered_bps == down.served_bps

    def test_a_first_reading_without_a_rate_falls_back_to_flow_counters(self) -> None:
        directions = {
            "download": {"offered_mbps": None, "served_mbps": None},
            "upload": {"offered_mbps": None, "served_mbps": None},
        }
        tick = _source(_payload(directions=directions)).step()
        assert tick.directions[Direction.DOWNLOAD].served_bps == pytest.approx(40e6)
        assert tick.directions[Direction.UPLOAD].served_bps == pytest.approx(1.5e6)


class TestFlowsLandOnPlannedDevices:
    """The agent reports no device; the topology names devices by the scenario plan."""

    def test_a_planned_flow_takes_its_planned_device(self) -> None:
        source = _source(_payload())
        assert source._device_for("call-down", {}) == "laptop"
        assert source._device_for("iso-download", {}) == "desktop"

    def test_the_agent_s_own_device_wins(self) -> None:
        assert _source(_payload())._device_for("call-down", {"device": "phone"}) == "phone"

    def test_an_unplanned_flow_keeps_its_name_prefix(self) -> None:
        assert _source(_payload())._device_for("mystery-flow", {}) == "mystery"
