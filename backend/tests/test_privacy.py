"""Privacy: QoSense never reads or stores what is inside a packet.

The classifier works on packet sizes, timing and byte counts; the predictor on
link-level delay, rate and queue measurements. These tests pin that:

* the flow features a model may see are an explicit, reviewed list of size,
  timing and count metadata;
* both trained models' input lists are inside that boundary;
* no QoSense code imports or runs a packet-capture tool;
* recorded runs contain no field that could carry content or an address.

A failing test here means a change crossed the privacy boundary and needs a
deliberate review, not a quick fix to the list.
"""

from __future__ import annotations

import gzip
import json
import re
from pathlib import Path
from typing import Any

import pytest

from app.domain.metrics import FlowFeatures

BACKEND = Path(__file__).resolve().parents[1]
REPOSITORY = BACKEND.parent

# Size, timing and count metadata only. Reviewed 5 December 2026.
ALLOWED_FLOW_FEATURES = {
    "mean_packet_bytes",
    "std_packet_bytes",
    "min_packet_bytes",
    "max_packet_bytes",
    "mean_interarrival_ms",
    "std_interarrival_ms",
    "packets_per_second",
    "bytes_per_second",
    "flow_duration_ms",
    "up_bytes",
    "down_bytes",
    "up_packets",
    "down_packets",
    "burst_count",
    "active_time_ratio",
}
# Direction and transport protocol, from the flow's own record.
ALLOWED_MODEL_1_EXTRAS = {"is_upload", "is_udp"}

# Words that would mean content, names or addresses reached a model or a record.
FORBIDDEN = re.compile(
    r"payload|content|body|plaintext|decrypt|sni|hostname|url|dns_query|"
    r"src_ip|dst_ip|ip_address|mac_address|user_agent|cookie",
    re.IGNORECASE,
)
# Packet-capture libraries and tools. QoSense uses none of them.
CAPTURE_TOOLS = re.compile(
    r"\b(scapy|pyshark|dpkt|pcapy|libpcap|tcpdump|tshark|AF_PACKET|SOCK_RAW)\b"
)
SOURCE_ROOTS = [BACKEND / "app", BACKEND / "ml", REPOSITORY / "lab" / "agent"]
# Every dashboard event carries its data under the key "payload" (the event
# envelope, ``app/domain/events.py``). That is our own message field, not
# packet content; the keys inside it are still checked.
EVENT_ENVELOPE_KEYS = {"payload"}


def _meta(name: str) -> dict[str, Any]:
    path = BACKEND / "app" / "models" / "artifacts" / name / "meta.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_flow_features_are_only_size_timing_and_counts() -> None:
    assert set(FlowFeatures.model_fields) == ALLOWED_FLOW_FEATURES


def test_model_1_sees_only_reviewed_flow_metadata() -> None:
    features = set(_meta("traffic_classifier_window")["features"])
    assert features <= ALLOWED_FLOW_FEATURES | ALLOWED_MODEL_1_EXTRAS
    # Ports could act as a shortcut and identify services; they are not inputs.
    assert not any("port" in f for f in features)


def test_model_2_sees_only_link_measurements() -> None:
    for feature in _meta("congestion_predictor")["features"]:
        assert not FORBIDDEN.search(feature), feature
        assert "port" not in feature


def _code_lines(path: Path) -> list[str]:
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        code = line.split("#", 1)[0]
        if code.strip():
            lines.append(code)
    return lines


def test_no_code_captures_packets() -> None:
    offenders = []
    for root in SOURCE_ROOTS:
        for path in sorted(root.rglob("*.py")):
            for line in _code_lines(path):
                if CAPTURE_TOOLS.search(line):
                    offenders.append(f"{path.relative_to(REPOSITORY)}: {line.strip()}")
    assert not offenders, offenders


def _keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        out = set(value)
        for item in value.values():
            out |= _keys(item)
        return out
    if isinstance(value, list):
        out: set[str] = set()
        for item in value:
            out |= _keys(item)
        return out
    return set()


@pytest.mark.parametrize(
    "recording",
    sorted((BACKEND / "replays").glob("*.jsonl.gz"))[:4],
    ids=lambda p: p.name,
)
def test_recorded_runs_hold_no_content_fields(recording: Path) -> None:
    keys: set[str] = set()
    with gzip.open(recording, "rt", encoding="utf-8") as handle:
        for line in handle:
            keys |= _keys(json.loads(line))
    leaked = sorted(k for k in keys - EVENT_ENVELOPE_KEYS if FORBIDDEN.search(k))
    assert not leaked, leaked
