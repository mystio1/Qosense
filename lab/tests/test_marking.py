"""Router-style marking: rule text, mark layout, read-back and the setting."""

from __future__ import annotations

import pytest

from agent import marking
from agent.enforcement import FlowSelector
from agent.safety import CLASS_MINORS, ValidationError

FLOWS = (
    FlowSelector(5201, "UDP", "INTERACTIVE"),
    FlowSelector(5209, "TCP", "BULK"),
)


def test_default_is_the_port_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(marking.MARKING_ENVIRONMENT_VARIABLE, raising=False)
    assert marking.configured_marking() == marking.MARKING_PORT_FILTER


def test_connection_marking_is_chosen_by_the_operator(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(marking.MARKING_ENVIRONMENT_VARIABLE, "connection_mark")
    assert marking.configured_marking() == marking.MARKING_CONNECTION_MARK


def test_an_unknown_setting_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(marking.MARKING_ENVIRONMENT_VARIABLE, "DSCP; rm -rf /")
    with pytest.raises(ValidationError):
        marking.configured_marking()


def test_mark_layout_keeps_the_class_in_the_low_byte() -> None:
    mark = marking.class_mark("BULK", 7)
    assert mark & marking.CLASS_MASK == CLASS_MINORS["BULK"]
    assert mark >> 8 == 7
    with pytest.raises(ValidationError):
        marking.class_mark("BULK", 0)
    with pytest.raises(ValidationError):
        marking.class_mark("NOT_A_CLASS", 1)


def test_generations_cycle_and_never_reach_zero() -> None:
    values = {marking.next_generation() for _ in range(50)}
    assert all(1 <= v <= marking.MAX_GENERATION for v in values)
    assert len(values) == 50


def test_program_marks_both_ends_of_every_flow() -> None:
    program = marking.nft_program(FLOWS, 3)
    assert "udp dport 5201 ct mark set 0x310" in program
    assert "udp sport 5201 ct mark set 0x310" in program
    assert "tcp dport 5209 ct mark set 0x350" in program
    assert "tcp sport 5209 ct mark set 0x350" in program
    # Inet family: one rule covers IPv4 and IPv6.
    assert "add table inet qosense_mark" in program
    # Older generations are cleared first; packets take the connection mark last.
    commands = program.split(" ; ")
    clear = next(i for i, c in enumerate(commands) if "ct mark and" in c)
    first_flow = next(i for i, c in enumerate(commands) if "port" in c)
    assert commands[clear].endswith("ct mark and 0xffffff00 != 0x300 ct mark set 0x0")
    assert clear < first_flow
    assert commands[-1].endswith("meta mark set ct mark")
    # Each connection is decided once: only unmarked connections are matched.
    assert all("ct mark 0x0 " in c for c in commands if "port" in c)


def test_program_rejects_values_outside_the_allow_lists() -> None:
    with pytest.raises(ValidationError):
        marking.nft_program((FlowSelector(22, "UDP", "INTERACTIVE"),), 1)
    with pytest.raises(ValidationError):
        marking.nft_program((FlowSelector(5201, "ICMP", "INTERACTIVE"),), 1)
    with pytest.raises(ValidationError):
        marking.nft_program((FlowSelector(5201, "UDP", "VIP"),), 1)


def test_fw_filter_matches_the_class_minor_under_the_mask() -> None:
    args = marking.fw_filter_args("qos-ifb0", "INTERACTIVE")
    assert args[args.index("handle") + 1] == "0x10/0xff"
    assert args[args.index("flowid") + 1] == "1:10"
    assert "fw" in args


# What the kernel prints, trimmed from a real nft and tc listing.
NFT_LISTING = """table inet qosense_mark {
	chain prerouting {
		type filter hook prerouting priority mangle; policy accept;
		ct mark & 0xffffff00 != 0x00000300 ct mark set 0x00000000
		ct mark 0x00000000 udp dport 5201 ct mark set 0x00000310
		ct mark 0x00000000 udp sport 5201 ct mark set 0x00000310
		ct mark 0x00000000 tcp dport 5209 ct mark set 0x00000350
		ct mark 0x00000000 tcp sport 5209 ct mark set 0x00000350
		meta mark set ct mark
	}
}"""
FW = (
    "filter parent 1: protocol all pref 3 fw chain 0\n"
    "filter parent 1: protocol all pref 3 fw chain 0 handle 0x10/0xff classid 1:10\n"
    "filter parent 1: protocol all pref 3 fw chain 0 handle 0x50/0xff classid 1:50\n"
)
INGRESS = (
    "filter parent ffff: protocol all pref 900 u32 ...\n"
    "\taction order 1: connmark zone 0 pipe"
)


def test_read_back_accepts_the_kernel_listing() -> None:
    assert marking.read_back_mismatches(FLOWS, 3, NFT_LISTING, FW, FW, INGRESS) == []


def test_read_back_catches_a_wrong_or_missing_piece() -> None:
    stale = marking.read_back_mismatches(FLOWS, 4, NFT_LISTING, FW, FW, INGRESS)
    assert len(stale) == 4  # every rule carries the old generation
    no_fw = marking.read_back_mismatches(FLOWS, 3, NFT_LISTING, FW, FW.splitlines()[0], INGRESS)
    assert any("download: no fw filter" in m for m in no_fw)
    no_restore = marking.read_back_mismatches(FLOWS, 3, NFT_LISTING, FW, FW, "u32 mirred")
    assert any("connection marks" in m for m in no_restore)
    no_copy = marking.read_back_mismatches(
        FLOWS, 3, NFT_LISTING.replace("meta mark set ct mark", ""), FW, FW, INGRESS
    )
    assert any("copying the connection mark" in m for m in no_copy)
