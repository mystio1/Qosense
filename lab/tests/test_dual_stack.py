"""IPv6 is handled like IPv4 by shaping, counting and traffic generation.

These run anywhere, with no root and no Linux: commands are recorded by a
stand-in for the kernel, not executed. The real-kernel checks are in
``test_laboratory.py`` (``TestDualStack``).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from agent import enforcement as enf
from agent import measurement as m
from agent.commands import CommandResult
from agent.safety import IP6_WAN, IP_WAN, ValidationError, validate_family
from agent.scenarios import SCENARIOS


class Recorder:
    def __init__(self, stdout: str = "") -> None:
        self.calls: list[list[str]] = []
        self.stdout = stdout

    def __call__(self, namespace: str, argv: list[str], **_: Any) -> CommandResult:
        self.calls.append(argv)
        return CommandResult(
            argv=argv, returncode=0, stdout=self.stdout, stderr="", duration_ms=1.0
        )


def _filters(calls: list[list[str]]) -> list[list[str]]:
    return [c for c in calls if c[:3] == ["tc", "filter", "add"]]


def _policy() -> enf.PolicyRequest:
    return enf.PolicyRequest(
        policy_id="policy-dual-0001",
        profile="PROTECT_INTERACTIVE",
        download=enf.DirectionProfile(
            total_mbps=90.0, classes=(enf.ClassRate("INTERACTIVE", 8.0, 4.0),)
        ),
        upload=enf.DirectionProfile(
            total_mbps=18.0, classes=(enf.ClassRate("INTERACTIVE", 4.0, 2.0),)
        ),
        flows=(enf.FlowSelector(5201, "UDP", "INTERACTIVE"),),
    )


class TestShaping:
    def test_every_flow_is_classified_in_both_families_on_both_directions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        kernel = Recorder()
        monkeypatch.setattr(enf, "in_namespace", kernel)
        monkeypatch.setattr(enf.AUTORATE, "stop", lambda: None)
        enf.install(_policy())

        classify = [c for c in _filters(kernel.calls) if "flowid" in c]
        families = sorted((c[c.index("protocol") + 1], c[c.index("dev") + 1]) for c in classify)
        assert families == sorted(
            [("ip", "qos-g1"), ("ipv6", "qos-g1"), ("ip", "qos-ifb0"), ("ipv6", "qos-ifb0")]
        )
        for command in classify:
            header = "ip6" if command[command.index("protocol") + 1] == "ipv6" else "ip"
            matched = [command[i + 1] for i, word in enumerate(command) if word == "match"]
            assert matched == [header, header]  # protocol match and port match
            assert command[command.index("flowid") + 1] == "1:10"

    def test_the_two_families_never_share_a_filter_preference(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        kernel = Recorder()
        monkeypatch.setattr(enf, "in_namespace", kernel)
        monkeypatch.setattr(enf.AUTORATE, "stop", lambda: None)
        enf.install(_policy())
        by_pref: dict[tuple[str, str], set[str]] = {}
        for c in _filters(kernel.calls):
            key = (c[c.index("dev") + 1], c[c.index("prio") + 1])
            by_pref.setdefault(key, set()).add(c[c.index("protocol") + 1])
        assert all(len(protocols) == 1 for protocols in by_pref.values())

    def test_downloads_of_every_family_are_redirected_to_the_shaper(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        kernel = Recorder()
        monkeypatch.setattr(enf, "in_namespace", kernel)
        monkeypatch.setattr(enf.AUTORATE, "stop", lambda: None)
        enf.install(_policy())
        redirect = [c for c in _filters(kernel.calls) if "mirred" in c]
        assert len(redirect) == 1
        assert redirect[0][redirect[0].index("protocol") + 1] == "all"


class TestCounters:
    FLOWS = [{"name": "call", "port": 5201, "protocol": "UDP", "direction": "DOWNLOAD"}]

    def test_each_flow_gets_a_counter_per_family(self, monkeypatch: pytest.MonkeyPatch) -> None:
        kernel = Recorder()
        monkeypatch.setattr(m, "in_namespace", kernel)
        m.install_flow_counters(self.FLOWS)
        counters = _filters(kernel.calls)
        assert sorted(c[c.index("protocol") + 1] for c in counters) == ["ip", "ipv6"]
        prefs = {c[c.index("prio") + 1] for c in counters}
        assert prefs == {
            str(m.counter_preference(5201)),
            str(m.counter_preference(5201) + m.IPV6_PREFERENCE_OFFSET),
        }

    def test_a_flows_figures_add_both_families_and_say_which_carried_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(m, "in_namespace", Recorder())
        m.install_flow_counters(self.FLOWS)
        pref = m.counter_preference(5201)
        shown = (
            f"filter protocol ip pref {pref} u32 chain 0\n"
            " action order 1: gact action pass\n"
            " Sent 1000 bytes 10 pkt (dropped 0, overlimits 0 requeues 0)\n"
            f"filter protocol ipv6 pref {pref + m.IPV6_PREFERENCE_OFFSET} u32 chain 0\n"
            " action order 1: gact action pass\n"
            " Sent 78000 bytes 100 pkt (dropped 0, overlimits 0 requeues 0)\n"
        )
        monkeypatch.setattr(m, "in_namespace", Recorder(shown))
        reading = m.flow_counters()["call"]
        assert reading["total_bytes"] == 79000
        assert reading["total_packets"] == 110
        assert reading["ipv4_bytes"] == 1000
        assert reading["ipv6_bytes"] == 78000
        assert reading["address_family"] == "IPv4+IPv6"

    def test_the_family_label(self) -> None:
        assert m._family_seen(0, 0) is None
        assert m._family_seen(5, 0) == "IPv4"
        assert m._family_seen(0, 5) == "IPv6"


class TestGenerators:
    @pytest.fixture
    def spawned(self, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
        argvs: list[list[str]] = []

        class Process:
            def poll(self) -> None:
                return None

        def spawn(namespace: str, argv: list[str]) -> Process:
            argvs.append(argv)
            return Process()

        monkeypatch.setattr(m, "_spawn", spawn)
        monkeypatch.setattr(m, "ensure_server", lambda port: None)
        monkeypatch.setattr(m.POOL, "flows", [])
        return argvs

    def test_an_ipv6_flow_targets_the_ipv6_address(self, spawned: list[list[str]]) -> None:
        generator = m.start_flow(
            name="call", port=5201, protocol="UDP", traffic_class="INTERACTIVE",
            direction="DOWNLOAD", duration_seconds=10, rate_mbps=3.2, family="IPv6",
        )
        assert spawned[-1][spawned[-1].index("--client") + 1] == IP6_WAN
        assert generator.family == "IPv6"

    def test_flows_stay_on_ipv4_unless_asked(self, spawned: list[list[str]]) -> None:
        m.start_flow(
            name="call", port=5201, protocol="UDP", traffic_class="INTERACTIVE",
            direction="DOWNLOAD", duration_seconds=10, rate_mbps=3.2,
        )
        assert spawned[-1][spawned[-1].index("--client") + 1] == IP_WAN

    def test_an_unknown_family_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            validate_family("IPX")


class TestScenario:
    def test_the_dual_stack_scenario_mixes_families_on_the_disc_image_plan(self) -> None:
        dual = SCENARIOS["dual_stack_call"]
        iso = SCENARIOS["iso_during_call"]
        assert {f.name for f in dual.flows if f.family == "IPv6"} == {
            "call-down", "call-up", "web-phone", "iso-download",
        }
        assert [replace(f, family="IPv4") for f in dual.flows] == list(iso.flows)
        assert all(f["address_family"] for f in dual.as_dict()["flows"])  # type: ignore[index]

    def test_published_scenarios_stay_ipv4(self) -> None:
        for scenario_id, scenario in SCENARIOS.items():
            if scenario_id != "dual_stack_call":
                assert {f.family for f in scenario.flows} == {"IPv4"}
