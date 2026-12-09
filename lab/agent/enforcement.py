"""M5 — real Linux traffic control enforcement.

This installs the two shaping paths from ``docs/ARCHITECTURE.md`` on the
gateway namespace:

**Upload** — Hierarchical Token Bucket classes on the wide area network
interface's egress, each holding a Fair Queuing Controlled Delay queue::

    home device → qos-g0 → [ HTB class on qos-g1 egress → FQ-CoDel ] → provider

**Download** — the wide area network interface has no egress for inbound
traffic, so inbound packets are redirected to an Intermediate Functional Block
device and shaped on *its* egress::

    provider → qos-g1 ingress → mirred redirect → [ HTB class on qos-ifb0
    egress → FQ-CoDel ] → qos-g0 → home device

Why shaping below the bottleneck is the whole trick
---------------------------------------------------

The gateway cannot drain a queue that forms in the provider's buffer. By
shaping slightly below the rate the provider will deliver, the gateway becomes
the slowest point on the path, so the standing queue forms *here* instead,
where Fair Queuing Controlled Delay can keep it short. If the policy's total
were set at or above the real link rate, the queue would stay in the provider
and nothing would improve. The capacity estimator's headroom factor is what
keeps the total below the line.

The CAKE baseline
-----------------

A policy may instead ask for ``queue="CAKE"``: one Common Applications Kept
Enhanced (CAKE) queue per direction at a fixed rate, with no classes and no
flow filters. It is the widely used home-router answer to the same problem and
is here only as a comparison baseline. CAKE has a single rate per direction, so
its read-back reports that rate under the default class; every check that
asks "is anything shaped" works unchanged.

Router-style marking (optional)
-------------------------------

Started with ``QOSENSE_LAB_MARKING=CONNECTION_MARK``, the agent puts flows into
classes the way many home routers do: nftables marks each connection once and
``fw`` filters read the mark, instead of a ``u32`` port filter per flow. See
``marking.py``. The default is the port filters, which every published result
used.

Transaction shape
-----------------

Every policy change is snapshot, apply, read back, compare, and restore on
mismatch. ``APPLIED`` is returned only when the kernel's own reported state
matches what was asked for. A read-back that disagrees is a failure, not a
warning.
"""

from __future__ import annotations

import itertools
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from . import marking
from .autorate import AUTORATE, AutorateLimits
from .commands import CommandError, in_namespace
from .safety import (
    CLASS_MINORS,
    DEFAULT_CLASS,
    IF_GW_WAN,
    IF_IFB,
    NS_GATEWAY,
    PROTOCOL_NUMBERS,
    RATE_MBPS,
    ValidationError,
    class_minor_hex,
    format_rate,
    validate_identifier,
    validate_port,
    validate_profile,
    validate_protocol,
    validate_traffic_class,
)

logger = logging.getLogger("qosense.lab.enforcement")

_transaction_counter = itertools.count(1)
# One change to the gateway's traffic control at a time. The controller's
# requests and the watchdog's recovery arrive on different threads.
TC_LOCK = threading.RLock()
_snapshot_counter = itertools.count(1)

# A read-back rate may differ from the request by this much and still count as
# a match. Traffic control stores rates in bytes per second internally, so a
# small rounding difference is expected and is not a mismatch.
READ_BACK_TOLERANCE_MBPS = 0.05
READ_BACK_TOLERANCE_FRACTION = 0.01

# Fair Queuing Controlled Delay settings. The target is the standing queue
# delay it aims to hold; the interval is the window over which it decides.
CODEL_TARGET_MS = 5
CODEL_INTERVAL_MS = 100

# The two queue layouts a policy may ask for. Nothing else is accepted.
QUEUE_HTB_FQ_CODEL = "HTB_FQ_CODEL"
QUEUE_CAKE = "CAKE"
QUEUES = (QUEUE_HTB_FQ_CODEL, QUEUE_CAKE)

# Filter preference for the ingress redirect. Counting filters occupy the
# lower preferences so a packet is counted before it is redirected.
REDIRECT_PREFERENCE = 900

# Classification filters, per address family: the ``tc`` protocol, the ``u32``
# header selector and the filter preference. The ``ip6`` selector reads ports
# right after the fixed 40-byte header, so an IPv6 packet with extension
# headers before its transport header would fall into the default class; the
# laboratory's generators send none.
FILTER_FAMILIES = (("ip", "ip", "1"), ("ipv6", "ip6", "2"))

_RATE_PATTERN = re.compile(r"(?P<value>[\d.]+)(?P<unit>[KMGT]?)(?:bit|bps)", re.IGNORECASE)
_UNIT_SCALE = {"": 1.0, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}


def parse_rate_to_mbps(text: str) -> float | None:
    """Parse a traffic-control rate such as ``55Mbit`` into megabits."""
    match = _RATE_PATTERN.search(text)
    if not match:
        return None
    value = float(match.group("value"))
    scale = _UNIT_SCALE.get(match.group("unit").upper(), 1.0)
    return value * scale / 1e6


@dataclass(frozen=True)
class ClassRate:
    traffic_class: str
    ceiling_mbps: float
    floor_mbps: float

    def validated(self) -> ClassRate:
        validate_traffic_class(self.traffic_class)
        ceiling = RATE_MBPS.validate(self.ceiling_mbps, f"{self.traffic_class} ceiling")
        floor = RATE_MBPS.validate(max(self.floor_mbps, 0.05), f"{self.traffic_class} floor")
        if floor > ceiling:
            raise ValidationError(
                f"{self.traffic_class} floor {floor:g} Mbps exceeds its ceiling "
                f"{ceiling:g} Mbps."
            )
        return ClassRate(self.traffic_class, ceiling, floor)


@dataclass(frozen=True)
class FlowSelector:
    """Which packets belong to which class.

    The classifier decided the class from behaviour; this only says how to
    recognise that flow's packets in the data path. A real gateway would carry
    the same decision as a connection mark.
    """

    port: int
    protocol: str
    traffic_class: str

    def validated(self) -> FlowSelector:
        return FlowSelector(
            port=validate_port(self.port),
            protocol=validate_protocol(self.protocol),
            traffic_class=validate_traffic_class(self.traffic_class),
        )


@dataclass(frozen=True)
class DirectionProfile:
    total_mbps: float
    classes: tuple[ClassRate, ...]

    def validated(self) -> DirectionProfile:
        total = RATE_MBPS.validate(self.total_mbps, "total rate")
        classes = tuple(c.validated() for c in self.classes)
        if not classes:
            raise ValidationError("A shaping direction must define at least one class.")
        floors = sum(c.floor_mbps for c in classes)
        if floors > total * 1.001:
            raise ValidationError(
                f"Guaranteed floors total {floors:.2f} Mbps, which exceeds the shaped "
                f"total of {total:.2f} Mbps."
            )
        return DirectionProfile(total, classes)


@dataclass(frozen=True)
class PolicyRequest:
    policy_id: str
    profile: str
    download: DirectionProfile
    upload: DirectionProfile
    flows: tuple[FlowSelector, ...] = ()
    queue: str = QUEUE_HTB_FQ_CODEL
    # Set only for the adaptive CAKE baseline: cake-autorate then moves each
    # direction's rate within these limits, starting from the totals above.
    autorate: AutorateLimits | None = None

    def validated(self) -> PolicyRequest:
        if self.queue not in QUEUES:
            raise ValidationError(f"Queue must be one of {', '.join(QUEUES)}.")
        request = PolicyRequest(
            policy_id=validate_identifier(self.policy_id, "policy identifier"),
            profile=validate_profile(self.profile),
            download=self.download.validated(),
            upload=self.upload.validated(),
            flows=tuple(f.validated() for f in self.flows),
            queue=self.queue,
        )
        if self.autorate is not None:
            if self.queue != QUEUE_CAKE:
                raise ValidationError("cake-autorate can only drive a CAKE policy.")
            request = PolicyRequest(
                **{
                    **request.__dict__,
                    "autorate": self.autorate.validated(
                        request.download.total_mbps, request.upload.total_mbps
                    ),
                }
            )
        if request.queue == QUEUE_CAKE:
            # CAKE has one rate per direction and no classes to direct flows
            # into, so anything more than that would be silently ignored.
            for direction in (request.download, request.upload):
                names = [c.traffic_class for c in direction.classes]
                if names != [DEFAULT_CLASS]:
                    raise ValidationError(
                        f"A CAKE policy has exactly one class, {DEFAULT_CLASS}, per direction."
                    )
            if request.flows:
                raise ValidationError("A CAKE policy has no flow selectors.")
        return request


@dataclass
class TrafficControlState:
    """What the kernel reports for one shaped device."""

    interface: str
    qdisc: str
    classes: str
    filters: str
    class_rates_mbps: dict[str, float] = field(default_factory=dict)
    class_ceilings_mbps: dict[str, float] = field(default_factory=dict)
    queue: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "interface": self.interface,
            "queue": self.queue,
            "qdisc": self.qdisc,
            "classes": self.classes,
            "filters": self.filters,
            "class_rates_mbps": self.class_rates_mbps,
            "class_ceilings_mbps": self.class_ceilings_mbps,
        }


# ---------------------------------------------------------------------------
# Reading state back
# ---------------------------------------------------------------------------

_MINOR_TO_CLASS = {minor: name for name, minor in CLASS_MINORS.items()}


def read_state(interface: str) -> TrafficControlState:
    """Read the kernel's own view of one shaped device.

    This is the evidence a policy application is judged against. Nothing here
    reports what was requested; every value comes from ``tc``.
    """
    qdisc = in_namespace(
        NS_GATEWAY, ["tc", "-s", "qdisc", "show", "dev", interface], check=False
    ).stdout
    classes = in_namespace(
        NS_GATEWAY, ["tc", "-s", "class", "show", "dev", interface], check=False
    ).stdout
    filters = in_namespace(
        NS_GATEWAY, ["tc", "filter", "show", "dev", interface], check=False
    ).stdout

    rates: dict[str, float] = {}
    ceilings: dict[str, float] = {}
    queue: str | None = None
    cake = re.search(r"qdisc cake \S+ root\b[^\n]*?\bbandwidth (\S+)", qdisc)
    if cake:
        # CAKE's one rate is the whole direction's rate: reported under the
        # default class, as a one-class HTB policy would be.
        queue = QUEUE_CAKE
        parsed = parse_rate_to_mbps(cake.group(1))
        if parsed is not None:
            rates[DEFAULT_CLASS] = ceilings[DEFAULT_CLASS] = round(parsed, 4)
    elif re.search(r"qdisc htb 1: root", qdisc):
        queue = QUEUE_HTB_FQ_CODEL
    for line in classes.splitlines():
        if "htb" not in line or "class" not in line:
            continue
        handle = re.search(r"class htb 1:([0-9a-f]+)", line)
        if not handle:
            continue
        minor = int(handle.group(1), 16)
        name = _MINOR_TO_CLASS.get(minor)
        if name is None:
            continue
        rate_match = re.search(r"\brate (\S+)", line)
        ceil_match = re.search(r"\bceil (\S+)", line)
        if rate_match:
            parsed = parse_rate_to_mbps(rate_match.group(1))
            if parsed is not None:
                rates[name] = round(parsed, 4)
        if ceil_match:
            parsed = parse_rate_to_mbps(ceil_match.group(1))
            if parsed is not None:
                ceilings[name] = round(parsed, 4)

    return TrafficControlState(
        interface=interface,
        qdisc=qdisc.strip(),
        classes=classes.strip(),
        filters=filters.strip(),
        class_rates_mbps=rates,
        class_ceilings_mbps=ceilings,
        queue=queue,
    )


def read_all_state() -> dict[str, Any]:
    """Read both shaped devices. Used by the ``read_tc_state`` operation."""
    return {
        "upload": read_state(IF_GW_WAN).as_dict(),
        "download": read_state(IF_IFB).as_dict(),
        "autorate": AUTORATE.describe(),
        "marking": read_marking_state(),
        "read_at": datetime.now(UTC).isoformat(),
    }


def read_marking_state() -> dict[str, Any]:
    """The marking method in use and, with connection marks, the kernel's rules."""
    method = marking.configured_marking()
    rules = None
    if method == marking.MARKING_CONNECTION_MARK:
        rules = in_namespace(NS_GATEWAY, marking.list_table_args(), check=False).stdout.strip()
    return {"method": method, "nftables": rules}


def _ingress_filters() -> str:
    return in_namespace(
        NS_GATEWAY, ["tc", "filter", "show", "dev", IF_GW_WAN, "ingress"], check=False
    ).stdout


# ---------------------------------------------------------------------------
# Installing and clearing
# ---------------------------------------------------------------------------


def clear_shaping() -> None:
    """Remove this agent's shaping; serialised with every other change."""
    with TC_LOCK:
        return _clear_shaping_unlocked()


def _clear_shaping_unlocked() -> None:
    """Remove the shaping this agent installs, and nothing else.

    Two things are deliberately left alone. The emulated bottleneck belongs
    to the provider namespace and is not the gateway's to remove. The ingress
    qdiscs carry the per-flow measurement counters, so tearing them down with
    the shaping would blind the observer every time a policy changed; only
    the redirect filter is removed from them.

    A running cake-autorate is stopped first, so nothing changes a rate
    behind the next policy's back.
    """
    AUTORATE.stop()
    in_namespace(NS_GATEWAY, ["tc", "qdisc", "del", "dev", IF_GW_WAN, "root"], check=False)
    in_namespace(NS_GATEWAY, ["tc", "qdisc", "del", "dev", IF_IFB, "root"], check=False)
    in_namespace(
        NS_GATEWAY,
        [
            "tc", "filter", "del", "dev", IF_GW_WAN, "parent", "ffff:",
            "prio", str(REDIRECT_PREFERENCE),
        ],
        check=False,
    )
    # The marking table, if a connection-mark policy installed one. Fails
    # harmlessly when there is none or nftables is not installed.
    in_namespace(NS_GATEWAY, marking.delete_table_args(), check=False)


def _install_htb(interface: str, direction: DirectionProfile) -> None:
    """Build the class hierarchy on one device."""
    default_minor = class_minor_hex(DEFAULT_CLASS)
    in_namespace(
        NS_GATEWAY,
        [
            "tc", "qdisc", "add", "dev", interface, "root", "handle", "1:",
            "htb", "default", default_minor,
        ],
    )
    total = format_rate(direction.total_mbps)
    in_namespace(
        NS_GATEWAY,
        [
            "tc", "class", "add", "dev", interface, "parent", "1:", "classid", "1:1",
            "htb", "rate", total, "ceil", total,
        ],
    )

    present = {c.traffic_class for c in direction.classes}
    classes = list(direction.classes)
    if DEFAULT_CLASS not in present:
        # Always provide the default class, or unmatched traffic has nowhere
        # to go and the kernel drops it.
        classes.append(
            ClassRate(DEFAULT_CLASS, ceiling_mbps=direction.total_mbps, floor_mbps=0.05)
        )

    for entry in classes:
        minor = class_minor_hex(entry.traffic_class)
        in_namespace(
            NS_GATEWAY,
            [
                "tc", "class", "add", "dev", interface, "parent", "1:1",
                "classid", f"1:{minor}", "htb",
                "rate", format_rate(entry.floor_mbps),
                "ceil", format_rate(entry.ceiling_mbps),
            ],
        )
        # One Fair Queuing Controlled Delay queue per class keeps the standing
        # queue short inside the class and shares it fairly between flows.
        in_namespace(
            NS_GATEWAY,
            [
                "tc", "qdisc", "add", "dev", interface, "parent", f"1:{minor}",
                "handle", f"{minor}0:", "fq_codel",
                "target", f"{CODEL_TARGET_MS}ms", "interval", f"{CODEL_INTERVAL_MS}ms",
            ],
        )


def _install_cake(interface: str, direction: DirectionProfile, ingress: bool) -> None:
    """One CAKE queue at the direction's total rate.

    ``ingress`` is set on the download path: CAKE then counts the packets it
    drops against the rate too, which is right when shaping traffic that has
    already crossed the bottleneck. Flow isolation, round-trip time and
    overhead stay at CAKE's defaults, as an ordinary router would ship them.
    """
    command = [
        "tc", "qdisc", "add", "dev", interface, "root", "cake",
        "bandwidth", format_rate(direction.total_mbps), "besteffort",
    ]
    if ingress:
        command.append("ingress")
    in_namespace(NS_GATEWAY, command)


def _install_filters(
    interface: str, flows: tuple[FlowSelector, ...], match_source_port: bool
) -> None:
    """Direct each known flow's packets into its class.

    ``match_source_port`` picks which end of the connection identifies the
    flow. Inbound traffic from a generator carries its port as the source;
    outbound traffic carries it as the destination.
    """
    for flow in flows:
        protocol_number = PROTOCOL_NUMBERS[flow.protocol]
        port_selector = "sport" if match_source_port else "dport"
        # One filter per address family: an IPv6 flow must land in the same
        # class as an IPv4 one, or a dual-stack home would see its IPv6 call
        # fall into the default class. Traffic control keeps one protocol per
        # preference, so the families sit at their own preferences.
        for tc_protocol, selector, preference in FILTER_FAMILIES:
            in_namespace(
                NS_GATEWAY,
                [
                    "tc", "filter", "add", "dev", interface, "protocol", tc_protocol,
                    "parent", "1:", "prio", preference, "u32",
                    "match", selector, "protocol", str(protocol_number), "0xff",
                    "match", selector, port_selector, str(flow.port), "0xffff",
                    "flowid", f"1:{class_minor_hex(flow.traffic_class)}",
                ],
            )


def _install_ingress_redirect(restore_marks: bool = False) -> None:
    """Redirect inbound traffic to the Intermediate Functional Block device.

    The ingress qdisc already exists: the topology creates it so the
    measurement counters can live there permanently. This adds only the
    redirect, at a preference after the counting filters so each packet is
    counted before it is moved.

    With ``restore_marks`` the packet first takes its connection's mark (tc
    ``connmark`` action): inbound packets reach this point before the firewall,
    so without it the download queue would see no mark.
    """
    restore = ["action", "connmark", "pipe"] if restore_marks else []
    in_namespace(
        NS_GATEWAY,
        [
            "tc", "filter", "add", "dev", IF_GW_WAN, "parent", "ffff:",
            # Every family: IPv6 downloads must be shaped as well.
            "protocol", "all", "prio", str(REDIRECT_PREFERENCE), "u32",
            "match", "u32", "0", "0",
            *restore,
            "action", "mirred", "egress", "redirect", "dev", IF_IFB,
        ],
    )


def _install_marking(flows: tuple[FlowSelector, ...], generation: int) -> None:
    """Connection marks in nftables, and one fw filter per class used, both ways."""
    in_namespace(NS_GATEWAY, ["nft", marking.nft_program(flows, generation)])
    for interface in (IF_GW_WAN, IF_IFB):
        for traffic_class in sorted({f.traffic_class for f in flows}):
            in_namespace(NS_GATEWAY, marking.fw_filter_args(interface, traffic_class))


# The generation of the connection marks the last install used, for the read-back.
_MARK_GENERATION = {"value": 0}


def install(request: PolicyRequest) -> None:
    """Install a validated policy on both directions."""
    clear_shaping()

    if request.queue == QUEUE_CAKE:
        _install_cake(IF_GW_WAN, request.upload, ingress=False)
        _install_ingress_redirect()
        _install_cake(IF_IFB, request.download, ingress=True)
        return

    if marking.configured_marking() == marking.MARKING_CONNECTION_MARK:
        _install_htb(IF_GW_WAN, request.upload)
        _install_ingress_redirect(restore_marks=True)
        _install_htb(IF_IFB, request.download)
        generation = marking.next_generation()
        _install_marking(request.flows, generation)
        _MARK_GENERATION["value"] = generation
        return

    # Upload: ordinary egress shaping on the wide area network interface.
    _install_htb(IF_GW_WAN, request.upload)
    _install_filters(IF_GW_WAN, request.flows, match_source_port=False)

    # Download: redirect inbound traffic and shape it on the virtual device.
    _install_ingress_redirect()
    _install_htb(IF_IFB, request.download)
    _install_filters(IF_IFB, request.flows, match_source_port=True)


# ---------------------------------------------------------------------------
# Snapshots
# ---------------------------------------------------------------------------


@dataclass
class Snapshot:
    snapshot_id: str
    taken_at: str
    upload: TrafficControlState
    download: TrafficControlState
    had_shaping: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "taken_at": self.taken_at,
            "had_shaping": self.had_shaping,
            "upload": self.upload.as_dict(),
            "download": self.download.as_dict(),
        }


_SNAPSHOTS: dict[str, Snapshot] = {}
# The last successfully applied request, so a restore can rebuild it exactly.
_APPLIED: dict[str, PolicyRequest] = {}
# How many of each to keep. Every policy change adds one of each, and a
# snapshot holds the kernel's full read-back text: kept for ever, they made the
# agent grow by about 0.2 MB per laboratory run in the soak test (6 December
# 2026). A restore only ever needs a recent snapshot and the latest request.
KEEP_RECENT = 64


def _remember(store: dict[str, Any], key: str, value: Any) -> None:
    """Store as the newest entry, dropping the oldest beyond ``KEEP_RECENT``."""
    store.pop(key, None)  # a re-applied policy becomes the newest again
    store[key] = value
    while len(store) > KEEP_RECENT:
        del store[next(iter(store))]


def take_snapshot() -> Snapshot:
    upload = read_state(IF_GW_WAN)
    download = read_state(IF_IFB)
    snapshot = Snapshot(
        snapshot_id=f"snap-{next(_snapshot_counter):04d}",
        taken_at=datetime.now(UTC).isoformat(),
        upload=upload,
        download=download,
        had_shaping=bool(upload.class_rates_mbps or download.class_rates_mbps),
    )
    _remember(_SNAPSHOTS, snapshot.snapshot_id, snapshot)
    return snapshot


def _rates_match(intended: DirectionProfile, observed: dict[str, float]) -> list[str]:
    """Compare what was asked for against what the kernel reports."""
    mismatches: list[str] = []
    for entry in intended.classes:
        actual = observed.get(entry.traffic_class)
        if actual is None:
            mismatches.append(f"{entry.traffic_class}: no class found in the read-back")
            continue
        tolerance = max(
            READ_BACK_TOLERANCE_MBPS, entry.ceiling_mbps * READ_BACK_TOLERANCE_FRACTION
        )
        if abs(actual - entry.ceiling_mbps) > tolerance:
            mismatches.append(
                f"{entry.traffic_class}: asked for {entry.ceiling_mbps:.3f} Mbps, "
                f"kernel reports {actual:.3f} Mbps"
            )
    return mismatches


def apply_policy(request: PolicyRequest) -> dict[str, Any]:
    """Apply a policy transactionally, one change at a time."""
    with TC_LOCK:
        return _apply_policy_unlocked(request)


def _apply_policy_unlocked(request: PolicyRequest) -> dict[str, Any]:
    """Apply a policy transactionally and verify it against the kernel.

    Returns ``APPLIED`` only when the read-back matches. On any mismatch or
    error the snapshot is restored and the restore is itself verified.
    """
    validated = request.validated()
    method = marking.configured_marking()
    transaction_id = f"txn-{next(_transaction_counter):05d}"
    requested_at = datetime.now(UTC)
    started = time.perf_counter()

    snapshot = take_snapshot()

    def finish(status: str, error: str | None, mismatches: list[str]) -> dict[str, Any]:
        upload_state = read_state(IF_GW_WAN)
        download_state = read_state(IF_IFB)
        cake = validated.queue == QUEUE_CAKE
        marked = not cake and method == marking.MARKING_CONNECTION_MARK
        queue_steps = (
            ["one Common Applications Kept Enhanced (CAKE) queue at a fixed rate"]
            if cake
            else [
                "classified by connection mark (fw filter)"
                if marked
                else "classified by traffic-control filter",
                "Hierarchical Token Bucket class",
                "Fair Queuing Controlled Delay queue",
            ]
        )
        return {
            "policy_id": validated.policy_id,
            "profile": validated.profile,
            "queue": validated.queue,
            "marking": method if not cake else None,
            "autorate": AUTORATE.describe(),
            "transaction_id": transaction_id,
            "snapshot_id": snapshot.snapshot_id,
            "status": status,
            "data_mode": "LIVE",
            "requested_at": requested_at.isoformat(),
            "completed_at": datetime.now(UTC).isoformat(),
            "apply_duration_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "error": error,
            "mismatches": mismatches,
            "read_back": {
                "source": "Linux traffic control on the gateway namespace",
                "matches_intent": status == "APPLIED",
                "upload": upload_state.as_dict(),
                "download": download_state.as_dict(),
                "observed_class_rates_mbps": download_state.class_ceilings_mbps,
                "marking_rules": read_marking_state()["nftables"] if marked else None,
                "upload_path": [
                    "home device",
                    "qos-g0 ingress",
                    *(["nftables marks the connection"] if marked else []),
                    "qos-g1 egress",
                    *queue_steps,
                    "provider",
                ],
                "download_path": [
                    "provider",
                    "qos-g1 ingress",
                    *(["connection mark copied to the packet (tc connmark)"] if marked else []),
                    "redirect to Intermediate Functional Block qos-ifb0",
                    "qos-ifb0 egress",
                    *queue_steps,
                    "home device",
                ],
            },
        }

    try:
        install(validated)
    except (CommandError, ValidationError) as exc:
        status, detail = _roll_back(snapshot.snapshot_id)
        return finish(status, f"{exc}{detail}", [])

    upload_state = read_state(IF_GW_WAN)
    download_state = read_state(IF_IFB)
    mismatches = _rates_match(validated.upload, upload_state.class_ceilings_mbps)
    mismatches += _rates_match(validated.download, download_state.class_ceilings_mbps)
    for state in (upload_state, download_state):
        if state.queue != validated.queue:
            mismatches.append(
                f"{state.interface}: asked for a {validated.queue} queue, "
                f"kernel reports {state.queue or 'none'}"
            )
    if validated.queue != QUEUE_CAKE and method == marking.MARKING_CONNECTION_MARK:
        mismatches += marking.read_back_mismatches(
            validated.flows,
            _MARK_GENERATION["value"],
            read_marking_state()["nftables"] or "",
            upload_state.filters,
            download_state.filters,
            _ingress_filters(),
        )

    if mismatches:
        logger.warning("read-back mismatch, rolling back: %s", mismatches)
        status, detail = _roll_back(snapshot.snapshot_id)
        return finish(status, f"Read-back did not match the requested state.{detail}", mismatches)

    if validated.autorate is not None:
        # Started only now: the read-back above checked the base rates, and
        # from here on the rate is cake-autorate's to move.
        try:
            _start_autorate(validated)
        except (OSError, ValidationError) as exc:
            status, detail = _roll_back(snapshot.snapshot_id)
            return finish(status, f"cake-autorate did not start: {exc}{detail}", [])

    _remember(_APPLIED, validated.policy_id, validated)
    return finish("APPLIED", None, [])


def _start_autorate(request: PolicyRequest) -> None:
    assert request.autorate is not None
    AUTORATE.start(
        request.policy_id,
        request.autorate,
        request.download.total_mbps,
        request.upload.total_mbps,
    )


def _roll_back(snapshot_id: str) -> tuple[str, str]:
    """Undo a failed apply, and say honestly how far that got.

    ``FAILED_ROLLED_BACK`` only when the previous state was restored *and*
    verified by read-back. Otherwise the gateway may be half-configured, so
    the shaping is removed altogether and that, too, is verified: an
    unshaped gateway is the one state that cannot starve anything.
    ``FAILED_SAFE_MODE`` then reports where it ended up.
    """
    restore = _restore_snapshot_unlocked(snapshot_id)
    if restore["restored"] and restore["verified"]:
        return "FAILED_ROLLED_BACK", ""
    logger.error("rollback not verified (%s); removing shaping", restore.get("error"))
    try:
        _clear_shaping_unlocked()
        unshaped = not (
            read_state(IF_GW_WAN).class_ceilings_mbps or read_state(IF_IFB).class_ceilings_mbps
        )
    except (CommandError, ValidationError):
        unshaped = False
    return "FAILED_SAFE_MODE", (
        " The previous state could not be restored; shaping was removed and the "
        + ("gateway verified unshaped." if unshaped else "removal could NOT be verified.")
    )


def restore_snapshot(snapshot_id: str) -> dict[str, Any]:
    """Restore a snapshot, one change at a time."""
    with TC_LOCK:
        return _restore_snapshot_unlocked(snapshot_id)


def _restore_snapshot_unlocked(snapshot_id: str) -> dict[str, Any]:
    """Restore a snapshot and verify the restore itself."""
    validate_identifier(snapshot_id, "snapshot identifier")
    snapshot = _SNAPSHOTS.get(snapshot_id)
    started = time.perf_counter()

    if snapshot is None:
        return {
            "snapshot_id": snapshot_id,
            "restored": False,
            "verified": False,
            "error": f"Snapshot '{snapshot_id}' is not known to this agent.",
            "duration_ms": round((time.perf_counter() - started) * 1000.0, 3),
        }

    try:
        clear_shaping()
        if snapshot.had_shaping:
            # Rebuild from the request that produced that state. A snapshot of
            # text output cannot be replayed into the kernel, so the agent
            # keeps the validated request that created it.
            previous = next(
                (
                    request
                    for policy_id, request in reversed(list(_APPLIED.items()))
                    if policy_id
                ),
                None,
            )
            if previous is not None:
                install(previous)
                if previous.autorate is not None:
                    _start_autorate(previous)
    except (CommandError, ValidationError, OSError) as exc:
        return {
            "snapshot_id": snapshot_id,
            "restored": False,
            "verified": False,
            "error": str(exc),
            "duration_ms": round((time.perf_counter() - started) * 1000.0, 3),
        }

    after_upload = read_state(IF_GW_WAN)
    after_download = read_state(IF_IFB)
    expected_empty = not snapshot.had_shaping
    now_empty = not (after_upload.class_ceilings_mbps or after_download.class_ceilings_mbps)
    verified = now_empty if expected_empty else not now_empty

    return {
        "snapshot_id": snapshot_id,
        "restored": True,
        "verified": verified,
        "error": None if verified else "Restore could not be confirmed by read-back.",
        "duration_ms": round((time.perf_counter() - started) * 1000.0, 3),
        "state": {
            "upload": after_upload.as_dict(),
            "download": after_download.as_dict(),
        },
    }


def known_safe_profile(download_mbps: float, upload_mbps: float) -> PolicyRequest:
    """The configuration the watchdog falls back to.

    One class covering everything at the full shaped rate with Fair Queuing
    Controlled Delay underneath. It prioritises nothing, which is the point:
    it is the state that cannot be wrong, only unhelpful.
    """
    return PolicyRequest(
        policy_id="policy-known-safe",
        profile="CONSERVATIVE_SAFE",
        download=DirectionProfile(
            total_mbps=download_mbps,
            classes=(ClassRate(DEFAULT_CLASS, download_mbps, 0.05),),
        ),
        upload=DirectionProfile(
            total_mbps=upload_mbps,
            classes=(ClassRate(DEFAULT_CLASS, upload_mbps, 0.05),),
        ),
        flows=(),
    )
