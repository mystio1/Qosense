"""Replay a real application's packet pattern through the laboratory.

A packet trace records, for one real connection, when each packet was seen,
how large it was and which way it went. Replaying one direction of it sends
datagrams of the same sizes at the same moments: the downstream packets from
the wide-area namespace to the home, or the upstream packets from the home to
the wide-area namespace. The gateway then sees the real application's rate,
packet sizes and burst pattern. The contents are never known: the source
dataset kept only sizes and timing. Each datagram carries a sequence number
and its send time, and the rest is zeros.

The recording was made on a faster link than the emulated one, so a burst can
arrive there faster than this link could carry it; the real application's own
congestion control would have spread it out. The replay therefore never sends
faster than ``pace_mbps``, the emulated link's rate: packets keep their order
and recorded gaps, and a burst is stretched to the line rate rather than
dumped into the provider's buffer at once.

The receiving end measures what arrived, once a second, the same way the
other generators report: throughput, packets, lost packets and jitter. All
namespaces share one kernel clock, so the send time in each datagram also
gives the one-way delay.

Only traces listed in :data:`PACKET_TRACES` can be replayed; a run cannot name
a file. Sockets are opened inside each namespace by a short-lived thread that
joins the namespace, so no extra program is started and nothing runs through
a shell.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import select
import socket
import statistics
import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .safety import (
    IP6_HOME,
    IP6_WAN,
    IP_HOME,
    IP_WAN,
    NS_HOME,
    NS_WAN,
    ValidationError,
    validate_family,
    validate_port,
)

logger = logging.getLogger(__name__)

TRACE_DIRECTORY = Path(__file__).resolve().parent / "packet_traces"
NETNS_DIRECTORY = Path("/run/netns")

HOME_ADDRESS = {"IPv4": IP_HOME, "IPv6": IP6_HOME}
WAN_ADDRESS = {"IPv4": IP_WAN, "IPv6": IP6_WAN}

# IP plus UDP headers. A recorded packet of N bytes is sent as a datagram whose
# packet on the wire is also N bytes.
HEADER_BYTES = {"IPv4": 28, "IPv6": 48}
LINK_MTU_BYTES = 1500
# Sequence number and send time, in nanoseconds, at the start of every datagram.
STAMP = struct.Struct("!IQ")
# Never fall further behind the (paced) schedule than this: a laptop that
# pauses must not afterwards fire a backlog of packets as one burst.
MAX_LAG_SECONDS = 0.25

# trace identifier -> file in TRACE_DIRECTORY. Nothing else can be replayed.
# Each file names its source connection; see packet_traces/README.md.
PACKET_TRACES: dict[str, str] = {
    "meet_call": "meet_call.json",
    "quic_stream": "quic_stream.json",
    "web_browse": "web_browse.json",
}


@dataclass(frozen=True)
class PacketTrace:
    trace_id: str
    duration_seconds: float
    # (seconds from the start, bytes on the wire, "D" downstream or "U" upstream)
    packets: tuple[tuple[float, int, str], ...]


def validate_trace_id(trace_id: str) -> str:
    if trace_id not in PACKET_TRACES:
        raise ValidationError(f"Unknown packet trace '{trace_id}'.")
    return trace_id


def load_trace(trace_id: str) -> PacketTrace:
    path = TRACE_DIRECTORY / PACKET_TRACES[validate_trace_id(trace_id)]
    data = json.loads(path.read_text(encoding="utf-8"))
    packets = tuple((float(t), int(size), str(way)) for t, size, way in data["packets"])
    if (
        not packets
        or any(way not in ("D", "U") or size <= 0 or t < 0 for t, size, way in packets)
        or any(b[0] < a[0] for a, b in zip(packets, packets[1:], strict=False))
    ):
        raise ValidationError(f"Packet trace '{trace_id}' is malformed.")
    return PacketTrace(
        trace_id=trace_id,
        duration_seconds=float(data["duration_seconds"]),
        packets=packets,
    )


def schedule(
    trace: PacketTrace, duration_seconds: float, way: str
) -> list[tuple[float, int]]:
    """When to send which size in one direction, looping a shorter trace."""
    out: list[tuple[float, int]] = []
    offset = 0.0
    loop = max(trace.duration_seconds, trace.packets[-1][0], 1.0)
    while offset < duration_seconds:
        for t, size, packet_way in trace.packets:
            at = offset + t
            if at >= duration_seconds:
                break
            if packet_way == way:
                out.append((at, size))
        offset += loop
    return out


def paced(
    plan: list[tuple[float, int]], pace_mbps: float
) -> list[tuple[float, int]]:
    """The same packets, each sent no earlier than the line rate allows."""
    out: list[tuple[float, int]] = []
    free_at = 0.0
    seconds_per_byte = 8.0 / (pace_mbps * 1e6)
    for at, size in plan:
        due = max(at, free_at)
        out.append((due, size))
        free_at = due + size * seconds_per_byte
    return out


def datagram_sizes(size: int, family: str) -> list[int]:
    """Payload sizes that put ``size`` bytes on the wire.

    A capture taken on a host often records several packets merged by the
    network card as one larger "packet"; that is split back into packets no
    larger than the link allows. Every datagram is at least large enough to
    carry its sequence number and send time.
    """
    header = HEADER_BYTES[family]
    sizes: list[int] = []
    remaining = size
    while remaining > 0:
        wire = min(remaining, LINK_MTU_BYTES)
        sizes.append(max(STAMP.size, wire - header))
        remaining -= wire
    return sizes


def _socket_in(namespace: str, family: str) -> socket.socket:
    """A UDP socket that belongs to ``namespace``, opened without a subprocess."""
    result: dict[str, Any] = {}

    def enter() -> None:
        try:
            with open(NETNS_DIRECTORY / namespace) as handle:
                os.setns(handle.fileno(), os.CLONE_NEWNET)
            kind = socket.AF_INET6 if family == "IPv6" else socket.AF_INET
            result["socket"] = socket.socket(kind, socket.SOCK_DGRAM)
        except Exception as exc:  # pragma: no cover - needs root and the lab
            result["error"] = exc

    # setns changes only the calling thread, which ends here; the socket keeps
    # the namespace it was created in.
    thread = threading.Thread(target=enter, daemon=True)
    thread.start()
    thread.join()
    if "error" in result:
        raise result["error"]
    return result["socket"]


@dataclass
class _Receiver:
    """What one end has received, reported once a second."""

    started_ns: int
    bucket: int = 0
    bytes: int = 0
    packets: int = 0
    delays_ms: list[float] = field(default_factory=list)
    highest_seq: int = -1
    highest_at_last_report: int = -1
    jitter_ms: float = 0.0
    previous_transit_ms: float | None = None
    last: dict[str, Any] | None = None

    def add(self, seq: int, sent_ns: int, received_ns: int, payload: int) -> None:
        bucket = int((received_ns - self.started_ns) // 1_000_000_000)
        if bucket != self.bucket:
            self._close(bucket)
        transit = (received_ns - sent_ns) / 1e6
        # Interarrival jitter as RFC 3550 defines it, which is also what iperf3
        # reports for its datagram flows.
        if self.previous_transit_ms is not None:
            self.jitter_ms += (abs(transit - self.previous_transit_ms) - self.jitter_ms) / 16
        self.previous_transit_ms = transit
        self.bytes += payload
        self.packets += 1
        self.delays_ms.append(transit)
        self.highest_seq = max(self.highest_seq, seq)

    def _close(self, next_bucket: int) -> None:
        expected = self.highest_seq - self.highest_at_last_report
        lost: int | None = expected - self.packets
        if lost is not None and lost < 0:
            lost = None  # reordered across the boundary: unknown, not negative
        self.last = {
            "window_start_seconds": float(self.bucket),
            "window_end_seconds": float(self.bucket + 1),
            "throughput_mbps": round(self.bytes * 8 / 1e6, 4),
            "packets_per_second": float(self.packets),
            "total_packets": max(expected, self.packets),
            "lost_packets": lost,
            "packet_loss_percent": (
                round(100.0 * lost / expected, 3) if lost is not None and expected > 0 else None
            ),
            "jitter_ms": round(self.jitter_ms, 3),
            "one_way_delay_ms_p50": (
                round(statistics.median(self.delays_ms), 3) if self.delays_ms else None
            ),
        }
        self.bucket = next_bucket
        self.bytes = 0
        self.packets = 0
        self.delays_ms = []
        self.highest_at_last_report = self.highest_seq


class Replay:
    """One direction of a replayed connection: a sender and a receiver."""

    def __init__(
        self,
        *,
        trace_id: str,
        port: int,
        duration_seconds: float,
        direction: str,
        pace_mbps: float,
        family: str = "IPv4",
    ) -> None:
        if direction not in ("DOWNLOAD", "UPLOAD"):
            raise ValidationError("Replay direction must be DOWNLOAD or UPLOAD.")
        if not 0.1 <= pace_mbps <= 10_000:
            raise ValidationError("Replay pace must be between 0.1 and 10000 Mbps.")
        self.pace_mbps = pace_mbps
        self.trace = load_trace(trace_id)
        self.port = validate_port(port)
        self.family = validate_family(family)
        self.duration_seconds = duration_seconds
        self.direction = direction
        self.way = "D" if direction == "DOWNLOAD" else "U"
        self.stop_event = threading.Event()
        self.sent_packets = 0
        self.skipped_packets = 0
        self.received = _Receiver(time.time_ns())
        self.thread = threading.Thread(target=self._run, name=f"replay-{trace_id}", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.thread.join(timeout=5)

    @property
    def running(self) -> bool:
        return self.thread.is_alive()

    def last_interval(self) -> dict[str, Any] | None:
        """The latest completed second received, like an iperf3 interval report."""
        return self.received.last

    def _run(self) -> None:
        sockets: list[socket.socket] = []
        try:
            # Downstream: the far end sends and the home receives. Upstream: the reverse.
            if self.way == "D":
                send_ns, receive_ns = NS_WAN, NS_HOME
                source, target = WAN_ADDRESS[self.family], HOME_ADDRESS[self.family]
            else:
                send_ns, receive_ns = NS_HOME, NS_WAN
                source, target = HOME_ADDRESS[self.family], WAN_ADDRESS[self.family]
            sender = _socket_in(send_ns, self.family)
            sockets.append(sender)
            # Both ends use the flow's port, as an iperf3 server and client do on
            # the far side: the gateway recognises a downstream flow by its
            # source port and an upstream flow by its destination port.
            sender.bind((source, self.port))
            sink = _socket_in(receive_ns, self.family)
            sockets.append(sink)
            sink.bind((target, self.port))
            receiver = threading.Thread(
                target=self._receive,
                args=(sink,),
                name=f"replay-receive-{self.port}",
                daemon=True,
            )
            receiver.start()
            self._send(sender, (target, self.port))
            # Let the last datagrams arrive before the receivers close.
            self.stop_event.wait(1.0)
            self.stop_event.set()
            receiver.join(timeout=2)
        except Exception:  # pragma: no cover - a replay failing is not fatal
            logger.exception("packet replay %s on port %d failed", self.trace.trace_id, self.port)
        finally:
            self.stop_event.set()
            for sock in sockets:
                sock.close()

    def _send(self, sender: socket.socket, target: tuple[str, int]) -> None:
        sequence = 0
        started = time.monotonic()
        plan = paced(schedule(self.trace, self.duration_seconds, self.way), self.pace_mbps)
        for at, size in plan:
            if self.stop_event.is_set():
                return
            lag = time.monotonic() - started - at
            if lag < 0:
                if self.stop_event.wait(-lag):
                    return
            elif lag > MAX_LAG_SECONDS:
                self.skipped_packets += 1
                continue  # skip what a pause made late, rather than burst it
            for payload in datagram_sizes(size, self.family):
                stamp = STAMP.pack(sequence & 0xFFFFFFFF, time.time_ns())
                sequence += 1
                # A full local buffer drops the datagram, as a real host would.
                with contextlib.suppress(OSError):
                    sender.sendto(stamp + bytes(payload - STAMP.size), target)
                self.sent_packets += 1

    def _receive(self, sink: socket.socket) -> None:
        while not self.stop_event.is_set():
            ready, _, _ = select.select([sink], [], [], 0.2)
            if not ready:
                continue
            data = sink.recv(65535)
            if len(data) >= STAMP.size:
                seq, sent_ns = STAMP.unpack_from(data)
                self.received.add(seq, sent_ns, time.time_ns(), len(data))
