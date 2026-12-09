"""Optional router-style marking: classify connections once, by connection mark.

The default way the agent puts a flow's packets into its class is one ``tc``
``u32`` filter per flow and address family, matching the flow's port on every
packet. Home routers usually do it differently (OpenWrt's SQM and qosify, for
example): the firewall marks the *connection* once, the mark is kept in the
connection-tracking table, and the queue reads it from each packet. This module
does the same on the laboratory gateway, as an alternative the operator turns
on at the agent (``QOSENSE_LAB_MARKING=CONNECTION_MARK``). The controller, the
classes, the profiles and the read-back are unchanged; only the "which packet
belongs to which class" step differs.

Path of a packet with marking on::

    upload:   home → qos-g0 → nftables prerouting (connection marked once,
              packet mark copied from it) → qos-g1 egress → fw filter → class
    download: provider → qos-g1 ingress → tc connmark action (packet mark
              copied from the connection) → redirect to qos-ifb0 → fw filter
              → class

Mark layout: ``generation << 8 | class minor``. The class minor (the low byte)
is what the ``fw`` filters match, under the mask ``0xff``. The generation
changes with every policy, so a connection marked under an older policy is
re-marked under the new one instead of keeping a class that may no longer be
right.

Two honest limits:

* The first inbound packet of a connection the home did not open reaches the
  download queue before the firewall has seen it, so it has no mark yet and
  goes to the default class. Every later packet carries the mark.
* Port matching still decides the class, once per connection, exactly as the
  ``u32`` filters do per packet. Marking changes where the decision is kept,
  not how it is made.

Every value written into a rule is an integer port, a protocol name from the
agent's allow-list or a class minor from the agent's own table. Nothing a
caller sends is copied into a rule as text.
"""

from __future__ import annotations

import itertools
import os
import re
from typing import Protocol

from .safety import CLASS_MINORS, ValidationError, validate_port, validate_protocol

MARKING_PORT_FILTER = "PORT_FILTER"
MARKING_CONNECTION_MARK = "CONNECTION_MARK"
MARKINGS = (MARKING_PORT_FILTER, MARKING_CONNECTION_MARK)
MARKING_ENVIRONMENT_VARIABLE = "QOSENSE_LAB_MARKING"

NFT_FAMILY = "inet"
NFT_TABLE = "qosense_mark"
NFT_CHAIN = "prerouting"
CLASS_MASK = 0xFF
MAX_GENERATION = 0xFFFFFF
# The fw filters sit at their own preference, after the u32 families' 1 and 2.
FW_PREFERENCE = "3"

_generations = itertools.count(1)


class Flow(Protocol):
    @property
    def port(self) -> int: ...
    @property
    def protocol(self) -> str: ...
    @property
    def traffic_class(self) -> str: ...


def configured_marking() -> str:
    """The marking method this agent was started with (default: port filters)."""
    value = os.environ.get(MARKING_ENVIRONMENT_VARIABLE, MARKING_PORT_FILTER).strip().upper()
    if value not in MARKINGS:
        raise ValidationError(
            f"{MARKING_ENVIRONMENT_VARIABLE} must be one of {', '.join(MARKINGS)}."
        )
    return value


def next_generation() -> int:
    return next(_generations) % MAX_GENERATION + 1


def class_mark(traffic_class: str, generation: int) -> int:
    if not 1 <= generation <= MAX_GENERATION:
        raise ValidationError("Mark generation out of range.")
    if traffic_class not in CLASS_MINORS:
        raise ValidationError(f"Traffic class '{traffic_class}' is not supported.")
    return (generation << 8) | CLASS_MINORS[traffic_class]


def nft_program(flows: tuple[Flow, ...] | list[Flow], generation: int) -> str:
    """The nftables commands for one policy, applied by nft as one transaction.

    The table is created, emptied by deletion and created again, so applying
    is the same whether or not an older table exists.
    """
    current = generation << 8
    table = f"{NFT_FAMILY} {NFT_TABLE}"
    commands = [
        f"add table {table}",
        f"delete table {table}",
        f"add table {table}",
        # Priority mangle (-150): after connection tracking (-200), so every
        # packet already has its connection.
        f"add chain {table} {NFT_CHAIN} "
        "{ type filter hook prerouting priority mangle ; policy accept ; }",
        # A mark from an older policy is cleared so the connection is decided again.
        f"add rule {table} {NFT_CHAIN} ct mark and 0x{~CLASS_MASK & 0xFFFFFFFF:08x} "
        f"!= 0x{current:x} ct mark set 0x0",
    ]
    for flow in flows:
        port = validate_port(flow.port)
        protocol = validate_protocol(flow.protocol).lower()
        mark = class_mark(flow.traffic_class, generation)
        # Outbound packets carry the flow's port as destination, inbound as source.
        for end in ("dport", "sport"):
            commands.append(
                f"add rule {table} {NFT_CHAIN} ct mark 0x0 {protocol} {end} {port} "
                f"ct mark set 0x{mark:x}"
            )
    # Every packet carries its connection's mark, for the upload fw filters.
    commands.append(f"add rule {table} {NFT_CHAIN} meta mark set ct mark")
    return " ; ".join(commands)


def fw_filter_args(interface: str, traffic_class: str) -> list[str]:
    """One ``fw`` filter: packets whose mark's low byte is this class's minor."""
    minor = CLASS_MINORS[traffic_class]
    return [
        "tc", "filter", "add", "dev", interface, "protocol", "all",
        "parent", "1:", "prio", FW_PREFERENCE,
        "handle", f"0x{minor:x}/0x{CLASS_MASK:x}", "fw", "flowid", f"1:{minor:x}",
    ]


def delete_table_args() -> list[str]:
    return ["nft", "delete", "table", NFT_FAMILY, NFT_TABLE]


def list_table_args() -> list[str]:
    return ["nft", "list", "table", NFT_FAMILY, NFT_TABLE]


_MARK_SET = re.compile(r"\b(tcp|udp) (dport|sport) (\d+) ct mark set (0x[0-9a-f]+)")
_FW_FILTER = re.compile(r"\bfw\b.*?\bhandle (0x[0-9a-f]+)/0xff\b.*?classid 1:([0-9a-f]+)")


def read_back_mismatches(
    flows: tuple[Flow, ...] | list[Flow],
    generation: int,
    nft_listing: str,
    upload_filters: str,
    download_filters: str,
    ingress_filters: str,
) -> list[str]:
    """Compare the kernel's own listings with what this policy asked for."""
    mismatches: list[str] = []
    found = {
        (m.group(1).upper(), m.group(2), int(m.group(3))): int(m.group(4), 16)
        for m in _MARK_SET.finditer(nft_listing)
    }
    for flow in flows:
        expected = class_mark(flow.traffic_class, generation)
        for end in ("dport", "sport"):
            actual = found.get((flow.protocol, end, flow.port))
            if actual != expected:
                mismatches.append(
                    f"nftables: {flow.protocol} {end} {flow.port} should set mark "
                    f"0x{expected:x}, kernel reports "
                    + (f"0x{actual:x}" if actual is not None else "no rule")
                )
    if flows and "meta mark set ct mark" not in nft_listing:
        mismatches.append("nftables: the rule copying the connection mark to packets is missing")
    needed = {CLASS_MINORS[f.traffic_class] for f in flows}
    for name, listing in (("upload", upload_filters), ("download", download_filters)):
        present = {
            int(m.group(2), 16)
            for m in _FW_FILTER.finditer(listing)
            if int(m.group(1), 16) == int(m.group(2), 16)
        }
        for minor in sorted(needed - present):
            mismatches.append(f"{name}: no fw filter for class minor 0x{minor:x}")
    if flows and "connmark" not in ingress_filters:
        mismatches.append("download: the ingress redirect does not restore connection marks")
    return mismatches
