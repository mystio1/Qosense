"""Validation tests for the privileged agent.

These run anywhere, with no root and no Linux, because they test the layer
that decides whether a request is allowed to reach a privileged command at
all. That layer is the reason the rest of the agent can be trusted, so it is
tested without needing the laboratory to exist.
"""

from __future__ import annotations

import pytest

from agent import enforcement as enf
from agent import scenarios
from agent.safety import (
    INTERFACES,
    NAMESPACES,
    PORT_MAXIMUM,
    PORT_MINIMUM,
    RATE_MBPS,
    SUPPORTED_CLASSES,
    ValidationError,
    class_handle,
    format_rate,
    validate_class_rates,
    validate_identifier,
    validate_interface,
    validate_namespace,
    validate_port,
    validate_profile,
    validate_protocol,
    validate_traffic_class,
)


class TestIsolation:
    """Nothing a caller can say may reach the host's own networking."""

    @pytest.mark.parametrize(
        "name",
        ["eth0", "lo", "wlan0", "docker0", "", "qos-", "../eth0", "eth0; rm -rf /"],
    )
    def test_host_interfaces_are_unreachable(self, name: str) -> None:
        with pytest.raises(ValidationError):
            validate_interface(name)

    @pytest.mark.parametrize("name", list(INTERFACES))
    def test_laboratory_interfaces_are_permitted(self, name: str) -> None:
        assert validate_interface(name) == name

    def test_every_permitted_interface_carries_the_laboratory_prefix(self) -> None:
        assert all(name.startswith("qos-") for name in INTERFACES)

    @pytest.mark.parametrize("name", ["default", "host", "", "qos", "/proc/1/ns/net"])
    def test_other_namespaces_are_unreachable(self, name: str) -> None:
        with pytest.raises(ValidationError):
            validate_namespace(name)

    @pytest.mark.parametrize("name", list(NAMESPACES))
    def test_laboratory_namespaces_are_permitted(self, name: str) -> None:
        assert validate_namespace(name) == name


class TestIdentifiers:
    @pytest.mark.parametrize(
        "value",
        [
            "../../etc/passwd",
            "a b",
            "x" * 65,
            "",
            "$(whoami)",
            "a;b",
            "a|b",
            "a&b",
            "a\nb",
            "`id`",
        ],
    )
    def test_dangerous_identifiers_are_rejected(self, value: str) -> None:
        with pytest.raises(ValidationError):
            validate_identifier(value)

    @pytest.mark.parametrize("value", ["exp-0001", "iso_during_call", "policy.v1", "a:b"])
    def test_ordinary_identifiers_are_accepted(self, value: str) -> None:
        assert validate_identifier(value) == value

    @pytest.mark.parametrize("value", ["protect interactive", "lowercase", "x", "A" * 40])
    def test_profile_names_are_constrained(self, value: str) -> None:
        with pytest.raises(ValidationError):
            validate_profile(value)

    def test_a_real_profile_name_is_accepted(self) -> None:
        assert validate_profile("PROTECT_INTERACTIVE") == "PROTECT_INTERACTIVE"


class TestBounds:
    @pytest.mark.parametrize(
        "port", [0, 1, 80, 443, 22, PORT_MINIMUM - 1, PORT_MAXIMUM + 1, 65_535]
    )
    def test_ports_outside_the_laboratory_range_are_rejected(self, port: int) -> None:
        with pytest.raises(ValidationError):
            validate_port(port)

    def test_laboratory_ports_are_accepted(self) -> None:
        assert validate_port(PORT_MINIMUM) == PORT_MINIMUM
        assert validate_port(PORT_MAXIMUM) == PORT_MAXIMUM

    @pytest.mark.parametrize("rate", [-1.0, 0.0, 1e9, 100_000.0])
    def test_rates_outside_bounds_are_rejected(self, rate: float) -> None:
        with pytest.raises(ValidationError):
            RATE_MBPS.validate(rate, "rate")

    @pytest.mark.parametrize("protocol", ["ICMP", "SCTP", "", "tcp"])
    def test_unsupported_protocols_are_rejected(self, protocol: str) -> None:
        with pytest.raises(ValidationError):
            validate_protocol(protocol)

    @pytest.mark.parametrize("name", ["VIDEO", "", "bulk", "INTERACTIVE "])
    def test_unknown_traffic_classes_are_rejected(self, name: str) -> None:
        with pytest.raises(ValidationError):
            validate_traffic_class(name)

    @pytest.mark.parametrize("name", list(SUPPORTED_CLASSES))
    def test_supported_traffic_classes_are_accepted(self, name: str) -> None:
        assert validate_traffic_class(name) == name

    def test_class_rate_tables_are_validated_entry_by_entry(self) -> None:
        with pytest.raises(ValidationError):
            validate_class_rates({"BULK": 10.0, "NONSENSE": 5.0})
        with pytest.raises(ValidationError):
            validate_class_rates({})
        assert validate_class_rates({"BULK": 10.0}) == {"BULK": 10.0}


class TestTrafficControlFormatting:
    def test_class_handles_are_hexadecimal(self) -> None:
        """Traffic control parses class minors as hexadecimal.

        Formatting them any other way makes the number asked for and the
        number the kernel prints disagree, and a read-back can then never be
        matched to its class.
        """
        assert class_handle("INTERACTIVE") == "1:10"
        assert class_handle("UNKNOWN") == "1:60"

    def test_rates_are_expressed_in_kilobits(self) -> None:
        assert format_rate(55.0) == "55000kbit"
        assert format_rate(0.05) == "50kbit"

    def test_a_tiny_rate_never_formats_to_zero(self) -> None:
        assert format_rate(0.0) == "1kbit"


class TestPolicyRequestValidation:
    def _direction(self, **overrides) -> enf.DirectionProfile:
        defaults = {
            "total_mbps": 95.0,
            "classes": (enf.ClassRate("BULK", 55.0, 2.0),),
        }
        defaults.update(overrides)
        return enf.DirectionProfile(**defaults)  # type: ignore[arg-type]

    def test_a_sound_request_validates(self) -> None:
        request = enf.PolicyRequest(
            policy_id="policy-0001",
            profile="PROTECT_INTERACTIVE",
            download=self._direction(),
            upload=self._direction(total_mbps=19.0),
            flows=(enf.FlowSelector(5201, "TCP", "BULK"),),
        )
        assert request.validated().policy_id == "policy-0001"

    def test_a_floor_above_its_ceiling_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="exceeds its ceiling"):
            enf.ClassRate("BULK", 5.0, 50.0).validated()

    def test_floors_exceeding_the_shaped_total_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="exceeds the shaped total"):
            enf.DirectionProfile(
                total_mbps=10.0,
                classes=(
                    enf.ClassRate("BULK", 9.0, 8.0),
                    enf.ClassRate("INTERACTIVE", 9.0, 8.0),
                ),
            ).validated()

    def test_an_empty_direction_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="at least one class"):
            enf.DirectionProfile(total_mbps=10.0, classes=()).validated()

    def test_a_flow_selector_outside_the_laboratory_ports_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            enf.FlowSelector(443, "TCP", "BULK").validated()

    def test_the_known_safe_profile_validates(self) -> None:
        request = enf.known_safe_profile(100.0, 20.0).validated()
        assert request.profile == "CONSERVATIVE_SAFE"
        assert request.flows == ()


class TestRateParsing:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("55Mbit", 55.0),
            ("55000Kbit", 55.0),
            ("1Gbit", 1000.0),
            ("500Kbit", 0.5),
        ],
    )
    def test_kernel_rate_strings_parse_back_to_megabits(
        self, text: str, expected: float
    ) -> None:
        assert enf.parse_rate_to_mbps(text) == pytest.approx(expected)

    def test_unparseable_text_returns_nothing(self) -> None:
        assert enf.parse_rate_to_mbps("no rate here") is None


class TestScenarios:
    def test_scenarios_are_named_the_same_as_the_simulator(self) -> None:
        """A laboratory run and a simulated run must describe one experiment."""
        assert {"iso_during_call", "bottleneck_drop", "three_streams_gaming"} <= set(
            scenarios.SCENARIOS
        )

    def test_an_unknown_scenario_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="Unknown scenario"):
            scenarios.get_scenario("../../etc/passwd")

    def test_every_generated_flow_uses_a_laboratory_port(self) -> None:
        for scenario in scenarios.SCENARIOS.values():
            for flow in scenario.flows:
                assert PORT_MINIMUM <= flow.port <= PORT_MAXIMUM
                validate_traffic_class(flow.traffic_class)
                validate_protocol(flow.protocol)

    def test_ports_are_unique_within_a_scenario(self) -> None:
        for scenario in scenarios.SCENARIOS.values():
            ports = [flow.port for flow in scenario.flows]
            assert len(ports) == len(set(ports)), scenario.scenario_id

    def test_out_of_range_parameters_are_clamped_and_reported(self) -> None:
        scenario = scenarios.get_scenario("iso_during_call")
        resolved, notes = scenarios.resolve_parameters(
            scenario, {"bottleneck_download_mbps": 99_999, "nonsense": 1}
        )
        assert resolved["bottleneck_download_mbps"] == 500.0
        assert any("Clamped" in note for note in notes)
        assert any("nonsense" in note for note in notes)

    def test_parameters_default_within_their_own_bounds(self) -> None:
        for scenario in scenarios.SCENARIOS.values():
            for parameter in scenario.parameters:
                assert parameter.minimum <= parameter.default <= parameter.maximum


class TestPatternedGenerators:
    """On/off and small-segment generators are bounded like every other input."""

    def _start(self, **overrides):  # type: ignore[no-untyped-def]
        from agent import measurement

        params = dict(
            name="probe", port=5205, traffic_class="STREAMING_LIKE", direction="DOWNLOAD",
            duration_seconds=10.0, period_seconds=4.0, burst_kbytes=1000.0,
        )
        params.update(overrides)
        return measurement.start_patterned_flow(**params)

    def test_every_out_of_bounds_parameter_is_refused_before_anything_runs(self) -> None:
        import pytest

        from agent.safety import ValidationError

        for bad in (
            {"period_seconds": 0.1},
            {"period_seconds": 600.0},
            {"burst_kbytes": 1.0},
            {"burst_kbytes": 10_000_000.0},
            {"write_bytes": 8},
            {"write_bytes": 1_000_000},
            {"direction": "SIDEWAYS"},
            {"duration_seconds": 10_000.0},
            {"port": 22},
        ):
            with pytest.raises(ValidationError):
                self._start(**bad)

    def test_streams_and_web_flows_are_patterned_in_every_scenario(self) -> None:
        from agent.scenarios import SCENARIOS

        for scenario in SCENARIOS.values():
            for flow in scenario.flows:
                # A replayed recording carries its own real on/off pattern.
                if flow.traffic_class in ("STREAMING_LIKE", "WEB_VOICE") and not flow.trace_id:
                    assert flow.burst_kbytes is not None, flow.name
                    # The average over a period is still the planned rate.
                    assert flow.burst_kbytes == flow.rate_mbps * flow.period_seconds * 125.0
                if flow.traffic_class == "WEB_VOICE" and not flow.trace_id:
                    assert flow.write_bytes is not None and flow.write_bytes < 1460
                if flow.traffic_class == "BULK":
                    assert flow.burst_kbytes is None


class TestEmulatorTruthBoundary:
    """The gateway's measurements and the emulated provider's are kept apart."""

    QUEUES = {
        "gateway_upload": {"queue_packets": 1},
        "gateway_download": {"queue_packets": 2},
        "bottleneck_download": {"queue_packets": 800},
        "bottleneck_upload": {"queue_packets": 300},
    }

    def test_the_controller_queues_hold_no_provider_state(self) -> None:
        from agent import measurement

        visible = measurement.gateway_queues(self.QUEUES)
        assert set(visible) == {"gateway_upload", "gateway_download"}
        assert not any(key.startswith("bottleneck") for key in visible)

    def test_the_provider_queues_are_kept_as_emulator_truth(self) -> None:
        from agent import measurement

        truth = measurement.emulator_truth(self.QUEUES)
        assert set(truth) == {"bottleneck_download", "bottleneck_upload"}

    def test_the_metrics_payload_separates_the_two(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        from agent import measurement as m
        from agent import runner

        monkeypatch.setattr(m, "recent_probe", lambda window_seconds=2.0: {})
        monkeypatch.setattr(m, "queue_stats", lambda: dict(self.QUEUES))
        monkeypatch.setattr(m, "flow_counters", lambda: {})
        monkeypatch.setattr(m, "flow_rates", lambda: {})
        monkeypatch.setattr(m, "class_throughput", lambda interface: {})
        monkeypatch.setattr(m, "probe_running", lambda: False)
        monkeypatch.setattr(m, "direction_rates", lambda: {"download": {}, "upload": {}})

        payload = runner.LabRunner().metrics()
        assert set(payload["queues"]) == {"gateway_upload", "gateway_download"}
        assert set(payload["emulator_truth"]["queues"]) == {
            "bottleneck_download", "bottleneck_upload",
        }


class TestDirectionRates:
    """Offered and served per direction come from different interface counters."""

    @staticmethod
    def _links(lan: tuple[int, int], wan: tuple[int, int]) -> str:
        import json

        def link(name: str, rx: int, tx: int) -> dict:  # type: ignore[type-arg]
            return {"ifname": name, "stats64": {"rx": {"bytes": rx}, "tx": {"bytes": tx}}}

        return json.dumps([link("lo", 0, 0), link("qos-g0", *lan), link("qos-g1", *wan)])

    def test_rates_are_differenced_per_interface_and_direction(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        from agent import measurement as m
        from agent.commands import CommandResult

        readings = iter([
            # (lan rx, lan tx), (wan rx, wan tx)
            self._links((0, 0), (0, 0)),
            # 1 s later: 6.25 MB arrived from the provider, 5 MB left to the
            # home; 250 kB arrived from the home, 240 kB left to the provider.
            self._links((250_000, 5_000_000), (6_250_000, 240_000)),
        ])
        clock = iter([100.0, 101.0])
        monkeypatch.setattr(
            m, "in_namespace",
            lambda ns, argv, check=False: CommandResult(argv, 0, next(readings), "", 1.0),
        )
        monkeypatch.setattr(m.time, "monotonic", lambda: next(clock))
        m._LAST_INTERFACE_BYTES.clear()

        first = m.direction_rates()
        assert first["download"]["served_mbps"] is None  # a total is not a rate

        second = m.direction_rates()
        assert second["download"]["offered_mbps"] == 50.0
        assert second["download"]["served_mbps"] == 40.0
        assert second["upload"]["offered_mbps"] == 2.0
        assert second["upload"]["served_mbps"] == 1.92
        m._LAST_INTERFACE_BYTES.clear()

    def test_unreadable_counters_report_nothing_rather_than_zero(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        from agent import measurement as m
        from agent.commands import CommandResult

        monkeypatch.setattr(
            m, "in_namespace",
            lambda ns, argv, check=False: CommandResult(argv, 1, "not json", "", 1.0),
        )
        m._LAST_INTERFACE_BYTES.clear()
        for _ in range(2):
            rates = m.direction_rates()
        assert rates["download"] == {"offered_mbps": None, "served_mbps": None}
        m._LAST_INTERFACE_BYTES.clear()


class TestGeneratorReports:
    """A UDP generator's interval report carries counts, not only a percentage."""

    def test_loss_counts_and_interval_are_parsed(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        from agent import measurement

        log = tmp_path / "call-down-5201.log"
        log.write_text(
            "[  5]   0.00-1.00   sec   390 KBytes  3.20 Mbits/sec  0.050 ms  2/400 (0.5%)\n"
            "[  5]   1.00-2.00   sec   390 KBytes  3.20 Mbits/sec  0.040 ms  1/400 (0.25%)\n"
        )
        last = measurement._last_interval(log)
        assert last is not None
        assert last["window_start_seconds"] == 1.0
        assert last["lost_packets"] == 1
        assert last["total_packets"] == 400
        assert last["packet_loss_percent"] == 0.25

    def test_a_wrapped_negative_loss_count_is_unknown_not_huge(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        # Packets reordered across an interval boundary: iperf3 printed the
        # interval's negative loss as a wrapped unsigned number.
        from agent import measurement

        log = tmp_path / "call-down-5201.log"
        log.write_text(
            "[  5]   1.00-2.00   sec   390 KBytes  3.20 Mbits/sec  0.040 ms  "
            "18446744073709551611/400 (0%)\n"
        )
        last = measurement._last_interval(log)
        assert last is not None
        assert last["lost_packets"] is None
        assert last["packet_loss_percent"] is None
        assert last["total_packets"] == 400

    def test_a_tcp_report_has_no_loss_counts(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        from agent import measurement

        log = tmp_path / "iso-5209.log"
        log.write_text("[  5]   3.00-4.00   sec  8.11 MBytes  68.1 Mbits/sec\n")
        last = measurement._last_interval(log)
        assert last is not None
        assert "lost_packets" not in last


class TestEmulatorLinkTruth:
    """The link in force is reported as emulator truth, for labels only."""

    def test_the_current_link_is_emulator_truth_not_a_measurement(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        from agent import measurement as m
        from agent import runner, topology

        monkeypatch.setattr(m, "recent_probe", lambda window_seconds=2.0: {})
        monkeypatch.setattr(m, "queue_stats", lambda: {})
        monkeypatch.setattr(m, "flow_counters", lambda: {})
        monkeypatch.setattr(m, "flow_rates", lambda: {})
        monkeypatch.setattr(m, "class_throughput", lambda interface: {})
        monkeypatch.setattr(m, "probe_running", lambda: False)
        monkeypatch.setattr(m, "direction_rates", lambda: {"download": {}, "upload": {}})

        lab = runner.LabRunner()

        class _Run:
            experiment_id = "exp-1"
            elapsed_seconds = 50.0
            finished = False
            link = topology.LinkProfile(download_mbps=20.0, upload_mbps=20.0, base_rtt_ms=18.0)

        lab._run = _Run()  # type: ignore[assignment]
        payload = lab.metrics()
        assert payload["emulator_truth"]["link"]["download_mbps"] == 20.0
        # Nowhere else: the controller-facing parts carry no configured rate.
        visible = {k: v for k, v in payload.items() if k != "emulator_truth"}
        assert "download_mbps" not in str(visible)


class TestLinkParameters:
    def test_base_delay_and_buffer_resolve_within_bounds(self) -> None:
        from agent.scenarios import SCENARIOS, resolve_parameters

        scenario = SCENARIOS["iso_during_call"]
        resolved, _ = resolve_parameters(scenario, {"base_rtt_ms": 60, "queue_limit_packets": 300})
        assert resolved["base_rtt_ms"] == 60 and resolved["queue_limit_packets"] == 300
        clamped, notes = resolve_parameters(
            scenario, {"base_rtt_ms": 10_000, "queue_limit_packets": 1}
        )
        assert clamped["base_rtt_ms"] == 200 and clamped["queue_limit_packets"] == 150
        assert len(notes) == 2

    def test_defaults_are_each_scenarios_own_link(self) -> None:
        from agent.scenarios import SCENARIOS, resolve_parameters

        for scenario in SCENARIOS.values():
            resolved, _ = resolve_parameters(scenario, {})
            assert resolved["base_rtt_ms"] == scenario.base_rtt_ms
            assert resolved["queue_limit_packets"] == scenario.queue_limit_packets


class TestMultiEventSchedule:
    """``congestion_events``: bulk transfers that stop, and link changes relative
    to the configured rate, all moved together by ``event_shift_seconds``."""

    def _runner(self, monkeypatch, parameters):  # type: ignore[no-untyped-def]
        import time

        from agent import measurement as m
        from agent import runner, topology
        from agent.scenarios import SCENARIOS, resolve_parameters

        flows: dict[str, float] = {}
        links: list[float] = []
        def record(name, duration_seconds, **_):  # type: ignore[no-untyped-def]
            flows[name] = duration_seconds

        monkeypatch.setattr(m, "start_flow", record)
        monkeypatch.setattr(m, "start_patterned_flow", record)
        monkeypatch.setattr(topology, "apply_bottleneck", lambda p: links.append(p.download_mbps))

        scenario = SCENARIOS["congestion_events"]
        resolved, _ = resolve_parameters(scenario, parameters)
        link = topology.LinkProfile(
            download_mbps=resolved["bottleneck_download_mbps"], upload_mbps=10.0,
            base_rtt_ms=18.0,
        )
        lab = runner.LabRunner()
        lab._run = runner.RunState(  # type: ignore[assignment]
            experiment_id="exp-1", scenario=scenario, parameters=resolved, notes=[],
            started_at=time.monotonic(), duration_seconds=180.0, link=link,
            configured_download_mbps=link.download_mbps,
        )
        lab._stop_event.wait = lambda timeout=None: lab._stop_event.set()  # type: ignore[method-assign]

        def at(seconds: float) -> None:
            lab._run.started_at = time.monotonic() - seconds  # type: ignore[union-attr]
            lab._stop_event.clear()
            lab._schedule_loop()

        return at, flows, links

    def test_events_run_in_order_relative_to_the_configured_rate(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        import pytest

        at, flows, links = self._runner(monkeypatch, {"bottleneck_download_mbps": 50.0})
        at(19.0)
        assert "bulk-burst" not in flows
        at(20.5)
        # The first bulk transfer is started for the time left until it stops.
        assert flows["bulk-burst"] == pytest.approx(24.5, abs=0.2)
        at(64.0)
        assert "bulk-sync" not in flows
        at(65.5)
        assert flows["bulk-sync"] == pytest.approx(114.5, abs=0.2)
        for seconds in (95.5, 120.5, 145.5):
            at(seconds)
        assert links == pytest.approx([10.0, 50.0, 25.0])

    def test_the_shift_moves_every_event(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        import pytest

        at, flows, links = self._runner(
            monkeypatch, {"bottleneck_download_mbps": 20.0, "event_shift_seconds": 10.0}
        )
        at(29.0)
        assert "bulk-burst" not in flows
        at(30.5)
        assert flows["bulk-burst"] == pytest.approx(24.5, abs=0.2)
        at(100.0)
        assert links == []
        at(105.5)
        assert links == pytest.approx([4.0])

    def test_no_other_scenario_stops_a_flow_early(self) -> None:
        from agent.scenarios import SCENARIOS

        for scenario in SCENARIOS.values():
            if scenario.scenario_id == "congestion_events":
                continue
            assert all(f.stop_seconds is None for f in scenario.flows), scenario.scenario_id
