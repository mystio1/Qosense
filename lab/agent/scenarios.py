"""Predefined laboratory scenarios.

A caller names a scenario by identifier and may adjust only the bounded
parameters declared here. Generator commands, ports and schedules are owned by
the agent, so a request cannot introduce traffic the laboratory was not
designed to carry.

These mirror the simulator's scenarios in ``backend/app/simulation/scenarios.py``
so a simulated run and a laboratory run of the same identifier are describing
the same experiment. The generators differ because one is a model and the
other is ``iperf3`` moving real packets.

Ports are fixed per flow and sit inside the range the safety layer permits.
The port is only how the data path recognises a flow once the classifier has
decided its class from behaviour; it is never a classification input.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from .safety import ValidationError
from .traces import TRACE_STEP_SECONDS, UCC_4G_STEADY_MBPS, UCC_4G_VARIABLE_MBPS

# Port assignments. Each generated flow gets its own, inside the permitted
# laboratory range.
PORT_CALL_DOWN = 5201
PORT_CALL_UP = 5202
PORT_GAME_DOWN = 5203
PORT_GAME_UP = 5204
PORT_STREAM_1 = 5205
PORT_STREAM_2 = 5206
PORT_STREAM_3 = 5207
PORT_WEB = 5208
PORT_BULK = 5209
PORT_BULK_2 = 5210


# Real behaviour, not a constant rate. An adaptive video player fetches one
# segment at whatever rate the path allows and then waits for the next; a web
# page is short transfers of smaller segments with idle gaps. Continuous iperf3
# at a fixed rate made both indistinguishable from a bulk transfer, so no
# classifier could tell them apart on this testbed. Planned rates are kept as
# the average over a period, so delivered/planned still means the same thing.
STREAM_SEGMENT_SECONDS = 4.0
WEB_BURST_SECONDS = 6.0
WEB_WRITE_BYTES = 700


@dataclass(frozen=True)
class FlowPlan:
    """One generated flow and when it runs."""

    name: str
    device: str
    port: int
    protocol: str
    direction: str
    traffic_class: str
    start_seconds: float
    rate_mbps: float | None = None
    packet_bytes: int | None = None
    # Set for an on/off flow: one transfer of rate x period every period.
    period_seconds: float | None = None
    # Set with ``period_seconds`` for small-segment, web-like transfers.
    write_bytes: int | None = None
    # When the generator ends. None: it runs to the end of the run.
    stop_seconds: float | None = None
    # IPv4 or IPv6. The emulated link, shaping and counters treat both alike.
    family: str = "IPv4"
    # Set to replay a predefined real packet trace instead of a synthetic flow.
    trace_id: str | None = None

    @property
    def burst_kbytes(self) -> float | None:
        if self.period_seconds is None or self.rate_mbps is None:
            return None
        return self.rate_mbps * self.period_seconds * 125.0


@dataclass(frozen=True)
class ImpairmentPlan:
    at_seconds: float
    download_mbps: float | None = None
    # Instead of a fixed rate: a fraction of the run's configured download
    # rate (1.0 restores it). Mirrors the simulator's ``ImpairmentStep``.
    download_fraction: float | None = None
    upload_mbps: float | None = None
    description: str = ""
    # A trace step changes the rate in place and keeps the provider's queue;
    # a one-off drop installs a fresh emulator (see topology).
    keep_queue: bool = False


@dataclass(frozen=True)
class ParameterBound:
    name: str
    label: str
    unit: str
    minimum: float
    maximum: float
    default: float
    description: str


@dataclass(frozen=True)
class LabScenario:
    scenario_id: str
    name: str
    summary: str
    duration_seconds: float
    download_mbps: float
    upload_mbps: float
    base_rtt_ms: float
    queue_limit_packets: int
    flows: tuple[FlowPlan, ...]
    impairments: tuple[ImpairmentPlan, ...] = ()
    parameters: tuple[ParameterBound, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {
            "scenario_id": self.scenario_id,
            "name": self.name,
            "summary": self.summary,
            "is_laboratory_emulation": True,
            "duration_seconds": self.duration_seconds,
            "download_mbps": self.download_mbps,
            "upload_mbps": self.upload_mbps,
            "base_rtt_ms": self.base_rtt_ms,
            "queue_limit_packets": self.queue_limit_packets,
            "flows": [
                {
                    "name": f.name,
                    "device": f.device,
                    "port": f.port,
                    "protocol": f.protocol,
                    "direction": f.direction,
                    "traffic_class": f.traffic_class,
                    "start_seconds": f.start_seconds,
                    "stop_seconds": f.stop_seconds,
                    "rate_mbps": f.rate_mbps,
                    "period_seconds": f.period_seconds,
                    "address_family": f.family,
                }
                for f in self.flows
            ],
            # Published for scoring the capacity estimator offline. The
            # controller reads only flow ports from this plan.
            "impairments": [
                {
                    "at_seconds": i.at_seconds,
                    "download_mbps": i.download_mbps,
                    "download_fraction": i.download_fraction,
                    "upload_mbps": i.upload_mbps,
                    "description": i.description,
                }
                for i in self.impairments
            ],
            "parameters": [
                {
                    "name": p.name,
                    "label": p.label,
                    "unit": p.unit,
                    "minimum": p.minimum,
                    "maximum": p.maximum,
                    "default": p.default,
                    "description": p.description,
                }
                for p in self.parameters
            ],
        }


def _common_parameters(
    download: float,
    upload: float,
    duration: float,
    base_rtt: float = 18.0,
    queue: int = 900,
) -> tuple[ParameterBound, ...]:
    return (
        ParameterBound(
            "bottleneck_download_mbps", "Bottleneck download rate", "Mbps",
            5.0, 500.0, download, "Emulated downstream rate on the provider namespace.",
        ),
        ParameterBound(
            "bottleneck_upload_mbps", "Bottleneck upload rate", "Mbps",
            2.0, 200.0, upload, "Emulated upstream rate on the provider namespace.",
        ),
        ParameterBound(
            "duration_seconds", "Run duration", "s",
            20.0, 600.0, duration, "Total length of the run.",
        ),
        ParameterBound(
            "base_rtt_ms", "Base round-trip time", "ms",
            5.0, 200.0, base_rtt, "Round-trip delay of the emulated link with no queue.",
        ),
        ParameterBound(
            "queue_limit_packets", "Provider buffer", "packets",
            150.0, 3000.0, float(queue), "Size of the emulated provider's drop-tail buffer.",
        ),
    )


def _call_flows(start: float = 0.0) -> tuple[FlowPlan, ...]:
    """A two-way conversation: steady, small datagrams in both directions."""
    return (
        FlowPlan("call-down", "laptop", PORT_CALL_DOWN, "UDP", "DOWNLOAD",
                 "INTERACTIVE", start, rate_mbps=3.2, packet_bytes=760),
        FlowPlan("call-up", "laptop", PORT_CALL_UP, "UDP", "UPLOAD",
                 "INTERACTIVE", start, rate_mbps=1.6, packet_bytes=720),
    )


def _game_flows(start: float = 0.0) -> tuple[FlowPlan, ...]:
    """Low volume, small packets, frequent updates."""
    return (
        FlowPlan("game-down", "console", PORT_GAME_DOWN, "UDP", "DOWNLOAD",
                 "GAMING_LIKE", start, rate_mbps=0.6, packet_bytes=180),
        FlowPlan("game-up", "console", PORT_GAME_UP, "UDP", "UPLOAD",
                 "GAMING_LIKE", start, rate_mbps=0.35, packet_bytes=150),
    )


ISO_DURING_CALL = LabScenario(
    scenario_id="iso_during_call",
    name="Disc image download during a work call",
    summary=(
        "A call and a game run from the start. A greedy transfer begins part-way "
        "through and fills the provider's buffer. The primary demonstrator."
    ),
    duration_seconds=90.0,
    download_mbps=100.0,
    upload_mbps=20.0,
    base_rtt_ms=18.0,
    queue_limit_packets=900,
    flows=(
        *_call_flows(0.0),
        *_game_flows(0.0),
        FlowPlan("tv1-stream", "tv1", PORT_STREAM_1, "TCP", "DOWNLOAD",
                 "STREAMING_LIKE", 4.0, rate_mbps=8.5,
                 period_seconds=STREAM_SEGMENT_SECONDS),
        FlowPlan("web-phone", "phone", PORT_WEB, "TCP", "DOWNLOAD",
                 "WEB_VOICE", 2.0, rate_mbps=1.1,
                 period_seconds=WEB_BURST_SECONDS, write_bytes=WEB_WRITE_BYTES),
        FlowPlan("iso-download", "desktop", PORT_BULK, "TCP", "DOWNLOAD", "BULK", 20.0),
    ),
    parameters=(
        *_common_parameters(100.0, 20.0, 90.0),
        ParameterBound(
            "download_start_after_seconds", "Bulk transfer start", "s",
            0.0, 120.0, 20.0, "Delay before the greedy transfer begins.",
        ),
    ),
)

BOTTLENECK_DROP = LabScenario(
    scenario_id="bottleneck_drop",
    name="Bottleneck drop from 100 Mbps to 20 Mbps",
    summary=(
        "A steady mix runs against a 100 Mbps emulated link that is reduced "
        "part-way through, so the capacity estimator's response can be measured."
    ),
    duration_seconds=90.0,
    download_mbps=100.0,
    upload_mbps=20.0,
    base_rtt_ms=18.0,
    queue_limit_packets=900,
    flows=(
        *_call_flows(0.0),
        FlowPlan("tv1-stream", "tv1", PORT_STREAM_1, "TCP", "DOWNLOAD",
                 "STREAMING_LIKE", 0.0, rate_mbps=9.0,
                 period_seconds=STREAM_SEGMENT_SECONDS),
        FlowPlan("tv2-stream", "tv2", PORT_STREAM_2, "TCP", "DOWNLOAD",
                 "STREAMING_LIKE", 3.0, rate_mbps=8.0,
                 period_seconds=STREAM_SEGMENT_SECONDS),
        FlowPlan("bulk-sync", "desktop", PORT_BULK, "TCP", "DOWNLOAD", "BULK", 6.0),
    ),
    impairments=(
        ImpairmentPlan(
            at_seconds=45.0,
            download_mbps=20.0,
            description="Emulated downstream rate reduced to 20 Mbps.",
        ),
    ),
    parameters=(
        *_common_parameters(100.0, 20.0, 90.0),
        ParameterBound("drop_at_seconds", "Bottleneck drop time", "s",
                       10.0, 400.0, 45.0, "When the emulated rate is reduced."),
        ParameterBound("dropped_download_mbps", "Reduced download rate", "Mbps",
                       5.0, 100.0, 20.0, "Downstream rate after the drop."),
    ),
)

THREE_STREAMS_GAMING = LabScenario(
    scenario_id="three_streams_gaming",
    name="Three television streams plus gaming",
    summary=(
        "Three comparable streams compete with a game. Fairness is computed "
        "across the three comparable streams only."
    ),
    duration_seconds=90.0,
    download_mbps=45.0,
    upload_mbps=12.0,
    base_rtt_ms=20.0,
    queue_limit_packets=700,
    flows=(
        *_game_flows(0.0),
        FlowPlan("tv1-stream", "tv1", PORT_STREAM_1, "TCP", "DOWNLOAD",
                 "STREAMING_LIKE", 0.0, rate_mbps=16.0,
                 period_seconds=STREAM_SEGMENT_SECONDS),
        FlowPlan("tv2-stream", "tv2", PORT_STREAM_2, "TCP", "DOWNLOAD",
                 "STREAMING_LIKE", 5.0, rate_mbps=16.0,
                 period_seconds=STREAM_SEGMENT_SECONDS),
        FlowPlan("tv3-stream", "tv3", PORT_STREAM_3, "TCP", "DOWNLOAD",
                 "STREAMING_LIKE", 10.0, rate_mbps=16.0,
                 period_seconds=STREAM_SEGMENT_SECONDS),
        FlowPlan("web-phone", "phone", PORT_WEB, "TCP", "DOWNLOAD",
                 "WEB_VOICE", 2.0, rate_mbps=1.1,
                 period_seconds=WEB_BURST_SECONDS, write_bytes=WEB_WRITE_BYTES),
    ),
    parameters=_common_parameters(45.0, 12.0, 90.0, 20.0, 700),
)

# Four congestion events in one run, for Model 2 data: two bulk starts and two
# link drops. The same schedule as the simulator's ``congestion_events``.
CONGESTION_EVENTS = LabScenario(
    scenario_id="congestion_events",
    name="Repeated congestion events",
    summary=(
        "A call, a game, a stream and web browsing run throughout. A bulk transfer "
        "starts and stops, a second one starts, then the link drops to a fifth, "
        "recovers, and drops to half. Built to collect congestion onsets for Model 2."
    ),
    duration_seconds=180.0,
    download_mbps=100.0,
    upload_mbps=20.0,
    base_rtt_ms=18.0,
    queue_limit_packets=900,
    flows=(
        *_call_flows(0.0),
        *_game_flows(0.0),
        FlowPlan("tv1-stream", "tv1", PORT_STREAM_1, "TCP", "DOWNLOAD",
                 "STREAMING_LIKE", 4.0, rate_mbps=8.5,
                 period_seconds=STREAM_SEGMENT_SECONDS),
        FlowPlan("web-phone", "phone", PORT_WEB, "TCP", "DOWNLOAD",
                 "WEB_VOICE", 2.0, rate_mbps=1.1,
                 period_seconds=WEB_BURST_SECONDS, write_bytes=WEB_WRITE_BYTES),
        FlowPlan("bulk-burst", "desktop", PORT_BULK, "TCP", "DOWNLOAD", "BULK", 20.0,
                 stop_seconds=45.0),
        FlowPlan("bulk-sync", "desktop", PORT_BULK_2, "TCP", "DOWNLOAD", "BULK", 65.0),
    ),
    impairments=(
        ImpairmentPlan(at_seconds=95.0, download_fraction=0.2,
                       description="Emulated downstream rate reduced to a fifth."),
        ImpairmentPlan(at_seconds=120.0, download_fraction=1.0,
                       description="Emulated downstream rate restored."),
        ImpairmentPlan(at_seconds=145.0, download_fraction=0.5,
                       description="Emulated downstream rate reduced to half."),
    ),
    parameters=(
        *_common_parameters(100.0, 20.0, 180.0),
        ParameterBound("event_shift_seconds", "Event shift", "s", 0.0, 15.0, 0.0,
                       "Moves every bulk start, bulk stop and link change later by this much."),
    ),
)

# The case-study demonstrator on a dual-stack home: the call, the web page and
# the disc-image download run over IPv6, the game and the television stream
# over IPv4, as on a home connection where some services offer IPv6 and some
# do not. It shows that classification, shaping and measurement work in both
# families at once, not that IPv6 performs differently.
DUAL_STACK_CALL = LabScenario(
    scenario_id="dual_stack_call",
    name="Dual-stack home: IPv6 download during an IPv6 call",
    summary=(
        "The disc-image download scenario with mixed address families: the call, "
        "web and the greedy download run over IPv6, the game and the stream over "
        "IPv4. Shaping and measurement must treat both alike."
    ),
    duration_seconds=90.0,
    download_mbps=100.0,
    upload_mbps=20.0,
    base_rtt_ms=18.0,
    queue_limit_packets=900,
    flows=(
        *(replace(f, family="IPv6") for f in _call_flows(0.0)),
        *_game_flows(0.0),
        FlowPlan("tv1-stream", "tv1", PORT_STREAM_1, "TCP", "DOWNLOAD",
                 "STREAMING_LIKE", 4.0, rate_mbps=8.5,
                 period_seconds=STREAM_SEGMENT_SECONDS),
        FlowPlan("web-phone", "phone", PORT_WEB, "TCP", "DOWNLOAD",
                 "WEB_VOICE", 2.0, rate_mbps=1.1,
                 period_seconds=WEB_BURST_SECONDS, write_bytes=WEB_WRITE_BYTES,
                 family="IPv6"),
        FlowPlan("iso-download", "desktop", PORT_BULK, "TCP", "DOWNLOAD", "BULK", 20.0,
                 family="IPv6"),
    ),
    parameters=ISO_DURING_CALL.parameters,
)

def _trace_steps(rates: tuple[float, ...], label: str) -> tuple[ImpairmentPlan, ...]:
    """One link-rate change per trace step after the first."""
    return tuple(
        ImpairmentPlan(
            at_seconds=index * TRACE_STEP_SECONDS,
            download_mbps=rate,
            description=f"{label}: download {rate:g} Mbps",
            keep_queue=True,
        )
        for index, rate in enumerate(rates)
        if index > 0
    )


def _real_4g(scenario_id: str, name: str, rates: tuple[float, ...], label: str) -> LabScenario:
    """The disc-image download household on a link replaying a real 4G trace."""
    return replace(
        ISO_DURING_CALL,
        scenario_id=scenario_id,
        name=name,
        summary=(
            "The disc-image download household on a provider link whose download rate "
            "follows a real 4G measurement every 2 s (Raca et al., MMSys 2018, "
            "CC BY 4.0). Upload and base round-trip time stay at the laboratory default."
        ),
        download_mbps=rates[0],
        impairments=_trace_steps(rates, label),
        parameters=(
            *_common_parameters(rates[0], 20.0, 120.0),
            ParameterBound(
                "download_start_after_seconds", "Bulk transfer start", "s",
                0.0, 120.0, 20.0, "Delay before the greedy transfer begins.",
            ),
        ),
    )


REAL_4G_STEADY = _real_4g(
    "real_4g_steady",
    "Real 4G link, steady (Irish operator A, 2017)",
    UCC_4G_STEADY_MBPS,
    "4G trace A",
)
REAL_4G_VARIABLE = _real_4g(
    "real_4g_variable",
    "Real 4G link, fluctuating (Irish operator B, 2018)",
    UCC_4G_VARIABLE_MBPS,
    "4G trace B",
)


REAL_APP_TRAFFIC = replace(
    ISO_DURING_CALL,
    scenario_id="real_app_traffic",
    name="Real application traffic during a disc-image download",
    summary=(
        "The disc-image download household with the call, the television stream and "
        "the phone's browsing replaced by replays of real recorded connections: a "
        "Google Meet call, a QUIC video stream and web browsing (Naas and Fesl, 2023, "
        "CC BY 4.0). Same packet sizes and timing as recorded; contents are zeros. "
        "The game stays synthetic: the dataset has no game traffic."
    ),
    # rate_mbps on a replayed flow is the recording's average, the figure its
    # delivery is scored against; the replay itself follows the recording.
    flows=(
        FlowPlan("call-down", "laptop", PORT_CALL_DOWN, "UDP", "DOWNLOAD",
                 "INTERACTIVE", 0.0, rate_mbps=0.36, trace_id="meet_call"),
        FlowPlan("call-up", "laptop", PORT_CALL_UP, "UDP", "UPLOAD",
                 "INTERACTIVE", 0.0, rate_mbps=0.012, trace_id="meet_call"),
        *_game_flows(0.0),
        FlowPlan("tv1-stream", "tv1", PORT_STREAM_1, "UDP", "DOWNLOAD",
                 "STREAMING_LIKE", 4.0, rate_mbps=3.41, trace_id="quic_stream"),
        FlowPlan("web-phone", "phone", PORT_WEB, "UDP", "DOWNLOAD",
                 "WEB_VOICE", 2.0, rate_mbps=2.43, trace_id="web_browse"),
        FlowPlan("iso-download", "desktop", PORT_BULK, "TCP", "DOWNLOAD", "BULK", 20.0),
    ),
)


SCENARIOS: dict[str, LabScenario] = {
    s.scenario_id: s
    for s in (
        ISO_DURING_CALL,
        BOTTLENECK_DROP,
        THREE_STREAMS_GAMING,
        CONGESTION_EVENTS,
        DUAL_STACK_CALL,
        REAL_4G_STEADY,
        REAL_4G_VARIABLE,
        REAL_APP_TRAFFIC,
    )
}


def get_scenario(scenario_id: str) -> LabScenario:
    scenario = SCENARIOS.get(scenario_id)
    if scenario is None:
        raise ValidationError(
            f"Unknown scenario '{scenario_id}'. Permitted: {', '.join(SCENARIOS)}."
        )
    return scenario


def resolve_parameters(
    scenario: LabScenario, requested: dict[str, float]
) -> tuple[dict[str, float], list[str]]:
    """Clamp requested parameters to their declared bounds.

    Out-of-range values are clamped rather than rejected so a run still
    starts, and every adjustment is reported so the record says what actually
    ran rather than what was asked for.
    """
    bounds = {p.name: p for p in scenario.parameters}
    resolved = {name: bound.default for name, bound in bounds.items()}
    notes: list[str] = []
    for key, value in (requested or {}).items():
        bound = bounds.get(key)
        if bound is None:
            notes.append(f"Ignored unsupported parameter '{key}'.")
            continue
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            notes.append(f"Ignored non-numeric parameter '{key}'.")
            continue
        clamped = min(max(numeric, bound.minimum), bound.maximum)
        if clamped != numeric:
            notes.append(
                f"Clamped '{key}' from {numeric:g} to {clamped:g} {bound.unit}."
            )
        resolved[key] = clamped
    return resolved, notes
