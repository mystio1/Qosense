"""Replaying a recorded packet trace: scheduling, sizes, measurement, safety."""

from __future__ import annotations

import json

import pytest

from agent import replay
from agent.safety import ValidationError


@pytest.fixture
def trace_file(tmp_path, monkeypatch):
    data = {
        "duration_seconds": 2.0,
        "packets": [
            [0.0, 100, "D"],
            [0.5, 3000, "D"],
            [0.7, 60, "U"],
            [1.5, 1500, "D"],
        ],
    }
    (tmp_path / "sample.json").write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(replay, "TRACE_DIRECTORY", tmp_path)
    monkeypatch.setattr(replay, "PACKET_TRACES", {"sample": "sample.json"})
    return tmp_path


def test_only_listed_traces_can_be_replayed(trace_file):
    with pytest.raises(ValidationError):
        replay.load_trace("../../etc/passwd")
    with pytest.raises(ValidationError):
        replay.Replay(
            trace_id="other", port=5250, duration_seconds=5, direction="DOWNLOAD", pace_mbps=100
        )


def test_direction_and_port_are_validated(trace_file):
    with pytest.raises(ValidationError):
        replay.Replay(
            trace_id="sample", port=5250, duration_seconds=5, direction="BOTH", pace_mbps=100
        )
    with pytest.raises(ValidationError):
        replay.Replay(
            trace_id="sample", port=22, duration_seconds=5, direction="UPLOAD", pace_mbps=100
        )
    with pytest.raises(ValidationError):
        replay.Replay(
            trace_id="sample", port=5250, duration_seconds=5, direction="UPLOAD", pace_mbps=0
        )


def test_malformed_trace_is_refused(trace_file):
    (trace_file / "sample.json").write_text(
        json.dumps({"duration_seconds": 1, "packets": [[0.5, 100, "D"], [0.1, 100, "D"]]}),
        encoding="utf-8",
    )
    with pytest.raises(ValidationError):
        replay.load_trace("sample")


def test_schedule_keeps_one_direction_and_loops(trace_file):
    trace = replay.load_trace("sample")
    down = replay.schedule(trace, 4.0, "D")
    assert down == [(0.0, 100), (0.5, 3000), (1.5, 1500), (2.0, 100), (2.5, 3000), (3.5, 1500)]
    assert replay.schedule(trace, 4.0, "U") == [(0.7, 60), (2.7, 60)]
    # Never past the end of the run.
    assert replay.schedule(trace, 1.0, "D") == [(0.0, 100), (0.5, 3000)]


def test_bursts_are_stretched_to_the_line_rate_and_gaps_kept():
    # Ten 1250-byte packets recorded at the same instant: at 10 Mbps each takes 1 ms.
    plan = [(0.0, 1250)] * 10 + [(5.0, 1250)]
    out = replay.paced(plan, 10.0)
    assert [round(t, 6) for t, _ in out[:10]] == [round(i * 0.001, 6) for i in range(10)]
    # The recorded gap after the burst is kept.
    assert out[10] == (5.0, 1250)
    # Order and sizes never change; nothing is dropped.
    assert [s for _, s in out] == [s for _, s in plan]


def test_wire_sizes_are_kept_and_merged_captures_split():
    # 100 bytes on the wire over IPv4 is 72 bytes of datagram payload.
    assert replay.datagram_sizes(100, "IPv4") == [72]
    assert replay.datagram_sizes(100, "IPv6") == [52]
    # A 3000-byte capture record was two full packets merged by the card.
    assert replay.datagram_sizes(3000, "IPv4") == [1472, 1472]
    # Too small to carry the stamp: padded just enough to carry it.
    assert replay.datagram_sizes(30, "IPv4") == [replay.STAMP.size]


def test_receiver_reports_rate_loss_and_jitter_per_second():
    start = 1_000_000_000_000
    receiver = replay._Receiver(start)
    ms = 1_000_000
    # Second 0: sequence 0..9 sent, 3 and 7 lost, 1000-byte payloads, 5 ms transit.
    for seq in range(10):
        if seq in (3, 7):
            continue
        sent = start + seq * 100 * ms
        receiver.add(seq, sent, sent + 5 * ms, 1000)
    assert receiver.last is None  # the second has not closed yet
    receiver.add(10, start + 1000 * ms, start + 1005 * ms, 1000)
    report = receiver.last
    assert report["window_start_seconds"] == 0.0
    assert report["throughput_mbps"] == pytest.approx(8 * 8000 / 1e6)
    assert report["packets_per_second"] == 8
    assert report["lost_packets"] == 2
    assert report["total_packets"] == 10  # sequence 0..9
    assert report["jitter_ms"] == 0.0  # constant transit time
    assert report["one_way_delay_ms_p50"] == pytest.approx(5.0)


def test_reordering_is_not_counted_as_loss():
    receiver = replay._Receiver(0)
    ms = 1_000_000
    for seq in (5, 1, 2, 3, 4, 0):
        receiver.add(seq, 0, 900 * ms, 100)
    receiver.add(6, 0, 1100 * ms, 100)
    assert receiver.last["lost_packets"] == 0
    assert receiver.last["total_packets"] == 6


def test_late_packet_from_an_earlier_second_is_unknown_not_negative():
    receiver = replay._Receiver(0)
    ms = 1_000_000
    receiver.add(0, 0, 900 * ms, 100)
    receiver.add(2, 0, 950 * ms, 100)
    receiver.add(1, 0, 1100 * ms, 100)  # sequence 1 arrives in the next second
    receiver.add(3, 0, 2100 * ms, 100)
    # The second second received one packet but no new highest sequence.
    assert receiver.last["window_start_seconds"] == 1.0
    assert receiver.last["lost_packets"] is None


@pytest.mark.parametrize("trace_id", sorted(replay.PACKET_TRACES))
def test_shipped_traces_load_and_carry_their_attribution(trace_id):
    trace = replay.load_trace(trace_id)
    assert trace.duration_seconds >= 60
    assert {way for _, _, way in trace.packets} == {"D", "U"}
    data = json.loads(
        (replay.TRACE_DIRECTORY / replay.PACKET_TRACES[trace_id]).read_text(encoding="utf-8")
    )
    assert data["source"]["licence"] == "CC BY 4.0"
    assert data["source"]["doi"] == "10.1016/j.dib.2023.108945"


def test_real_app_traffic_scenario_replays_only_listed_traces():
    from agent.scenarios import get_scenario

    scenario = get_scenario("real_app_traffic")
    replayed = {f.name: f.trace_id for f in scenario.flows if f.trace_id}
    assert replayed == {
        "call-down": "meet_call",
        "call-up": "meet_call",
        "tv1-stream": "quic_stream",
        "web-phone": "web_browse",
    }
    assert all(f.protocol == "UDP" for f in scenario.flows if f.trace_id)
    # The greedy download is still a real TCP transfer.
    bulk = next(f for f in scenario.flows if f.name == "iso-download")
    assert bulk.protocol == "TCP" and bulk.trace_id is None


def test_replayed_flows_are_scored_against_their_recordings_average():
    from agent.scenarios import get_scenario

    for flow in get_scenario("real_app_traffic").flows:
        if not flow.trace_id:
            continue
        trace = replay.load_trace(flow.trace_id)
        way = "D" if flow.direction == "DOWNLOAD" else "U"
        mbps = sum(s for _, s, w in trace.packets if w == way) * 8 / trace.duration_seconds / 1e6
        assert flow.rate_mbps == pytest.approx(mbps, abs=0.006), flow.name
