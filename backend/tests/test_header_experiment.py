"""The offline packet-header experiment builds its features the way it says."""

from __future__ import annotations

import pytest

from ml.experiments import header_second_opinion as h


def _flow(records: list[tuple[str, int, int]], src: int = 51000, dst: int = 443) -> dict:
    return {
        "ip_proto": "udp",
        "port_src": src,
        "port_dst": dst,
        "x_packets": [
            {"bytes": str(b), "packets": str(n), "timestamp_start": t, "timestamp_end": t}
            for t, b, n in records
        ],
    }


def test_direction_follows_the_lower_port_and_the_sign() -> None:
    # port_src is the client (higher port): positive bytes were sent by it, so upload.
    packets = h.connection_packets(
        _flow([("2022-10-17 12:00:00.000000", 100, 1), ("2022-10-17 12:00:00.100000", -1400, 1)])
    )
    assert [(size, from_server) for _, size, from_server in packets] == [
        (100, False),
        (1400, True),
    ]


def test_a_merged_record_is_split_into_equal_packets() -> None:
    packets = h.connection_packets(_flow([("2022-10-17 12:00:00.000000", -3000, 2)]))
    assert [size for _, size, _ in packets] == [1500, 1500]


def test_counter_windows_match_the_live_observer() -> None:
    # Download: 10 packets of 1000 bytes in second 0, a burst of 50 of 500 in second 1.
    records = [(f"2022-10-17 12:00:00.{i * 90000:06d}", -1000, 1) for i in range(10)]
    records += [(f"2022-10-17 12:00:01.{i * 18000:06d}", -500, 1) for i in range(50)]
    packets = h.connection_packets(_flow(records))
    (window,) = h.counter_windows(packets, upload=False, is_udp=True)
    assert window["packets_per_second"] == pytest.approx(30.0)
    assert window["bytes_per_second"] == pytest.approx(35000 / 2)
    assert window["mean_packet_bytes"] == pytest.approx(750.0)
    assert window["min_packet_bytes"] == 500 and window["max_packet_bytes"] == 1000
    assert window["mean_interarrival_ms"] == pytest.approx(1000 / 30)
    assert window["active_time_ratio"] == 1.0
    # 200 kbit/s against a running mean of 140: above 1.2 times it, one burst.
    assert window["burst_count"] == 1
    assert window["is_upload"] == 0.0
    # Nothing went up, so there is no upload window.
    assert h.counter_windows(packets, upload=True, is_udp=True) == []


def test_header_features_sign_size_by_direction_and_pad() -> None:
    packets = [(0.0, 100, False), (0.02, 1200, True)]
    row = h.header_features(packets, is_udp=True, server_port=443)
    assert row["size_0"] == -100.0 and row["size_1"] == 1200.0
    assert row["gap_ms_1"] == pytest.approx(20.0)
    assert row["size_5"] == 0.0 and row["gap_ms_5"] == -1.0


def test_the_main_feature_sets_never_include_ports() -> None:
    assert "server_port" not in h.MODEL_1_FEATURES
    assert "server_port" not in h.HEADER_FEATURES
    assert h.MODEL_1_FEATURES == __import__(
        "app.models.window_features", fromlist=["FEATURE_NAMES"]
    ).FEATURE_NAMES
