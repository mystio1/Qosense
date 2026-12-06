"""The CAKE comparison baseline, tested without root or a laboratory.

Traffic control is replaced by a recorder, so these check what the agent would
ask the kernel for, what it accepts, and how it reads CAKE's state back. The
laboratory tests in ``test_laboratory.py`` cover the real kernel.
"""

from __future__ import annotations

import pytest

from agent import enforcement as enf
from agent.commands import CommandResult
from agent.safety import DEFAULT_CLASS, IF_GW_WAN, IF_IFB, ValidationError


def one_class(total: float, name: str = DEFAULT_CLASS) -> enf.DirectionProfile:
    return enf.DirectionProfile(total, (enf.ClassRate(name, total, 0.05),))


def cake_request(**changes) -> enf.PolicyRequest:
    fields = {
        "policy_id": "policy-0001",
        "profile": "CONSERVATIVE_SAFE",
        "download": one_class(95.0),
        "upload": one_class(19.0),
        "queue": enf.QUEUE_CAKE,
    }
    fields.update(changes)
    return enf.PolicyRequest(**fields)


class TestValidation:
    def test_a_one_class_cake_policy_is_accepted(self) -> None:
        assert cake_request().validated().queue == enf.QUEUE_CAKE

    def test_the_default_queue_is_the_class_layout(self) -> None:
        request = cake_request()
        plain = enf.PolicyRequest(
            request.policy_id, request.profile, request.download, request.upload
        )
        assert plain.validated().queue == enf.QUEUE_HTB_FQ_CODEL

    def test_an_unknown_queue_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="Queue must be one of"):
            cake_request(queue="PFIFO").validated()

    def test_cake_with_a_named_class_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="exactly one class"):
            cake_request(download=one_class(95.0, "INTERACTIVE")).validated()

    def test_cake_with_several_classes_is_rejected(self) -> None:
        two = enf.DirectionProfile(
            95.0,
            (enf.ClassRate(DEFAULT_CLASS, 95.0, 0.05), enf.ClassRate("BULK", 50.0, 0.05)),
        )
        with pytest.raises(ValidationError, match="exactly one class"):
            cake_request(upload=two).validated()

    def test_cake_with_flow_selectors_is_rejected(self) -> None:
        flow = enf.FlowSelector(5201, "TCP", "BULK")
        with pytest.raises(ValidationError, match="no flow selectors"):
            cake_request(flows=(flow,)).validated()


class _FakeKernel:
    """Records traffic-control commands and answers ``show`` with fixed text."""

    def __init__(self, qdisc: dict[str, str] | None = None) -> None:
        self.commands: list[list[str]] = []
        self.qdisc = qdisc or {}

    def __call__(self, namespace, argv, check=True, timeout=None):  # type: ignore[no-untyped-def]
        self.commands.append(list(argv))
        stdout = ""
        if argv[:4] == ["tc", "-s", "qdisc", "show"]:
            stdout = self.qdisc.get(argv[-1], "")
        return CommandResult(list(argv), 0, stdout, "", 0.0)


class TestInstall:
    def test_each_direction_gets_one_cake_queue_at_its_rate(self, monkeypatch) -> None:
        kernel = _FakeKernel()
        monkeypatch.setattr(enf, "in_namespace", kernel)
        enf.install(cake_request().validated())
        cakes = [c for c in kernel.commands if "cake" in c]
        assert cakes == [
            ["tc", "qdisc", "add", "dev", IF_GW_WAN, "root", "cake",
             "bandwidth", "19000kbit", "besteffort"],
            ["tc", "qdisc", "add", "dev", IF_IFB, "root", "cake",
             "bandwidth", "95000kbit", "besteffort", "ingress"],
        ]

    def test_no_classes_or_flow_filters_are_installed(self, monkeypatch) -> None:
        kernel = _FakeKernel()
        monkeypatch.setattr(enf, "in_namespace", kernel)
        enf.install(cake_request().validated())
        assert not any("htb" in c or "fq_codel" in c for c in kernel.commands)
        assert not any("sport" in c or "dport" in c for c in kernel.commands)

    def test_download_is_still_redirected_to_the_virtual_interface(self, monkeypatch) -> None:
        kernel = _FakeKernel()
        monkeypatch.setattr(enf, "in_namespace", kernel)
        enf.install(cake_request().validated())
        assert any("mirred" in c and IF_IFB in c for c in kernel.commands)


CAKE_SHOW = (
    "qdisc cake 8005: root refcnt 2 bandwidth 95Mbit besteffort triple-isolate "
    "nonat nowash no-ack-filter split-gso rtt 100ms raw overhead 0\n"
    " Sent 1234 bytes 10 pkt (dropped 0, overlimits 0 requeues 0)"
)
HTB_SHOW = "qdisc htb 1: root refcnt 2 r2q 10 default 0x60 direct_packets_stat 0"


class TestReadBack:
    def test_cake_rate_is_read_from_the_kernel(self, monkeypatch) -> None:
        monkeypatch.setattr(enf, "in_namespace", _FakeKernel({IF_IFB: CAKE_SHOW}))
        state = enf.read_state(IF_IFB)
        assert state.queue == enf.QUEUE_CAKE
        assert state.class_ceilings_mbps == {DEFAULT_CLASS: 95.0}

    def test_htb_is_recognised(self, monkeypatch) -> None:
        monkeypatch.setattr(enf, "in_namespace", _FakeKernel({IF_IFB: HTB_SHOW}))
        assert enf.read_state(IF_IFB).queue == enf.QUEUE_HTB_FQ_CODEL

    def test_an_unshaped_device_reports_no_queue(self, monkeypatch) -> None:
        monkeypatch.setattr(enf, "in_namespace", _FakeKernel({IF_IFB: "qdisc noqueue 0: root"}))
        state = enf.read_state(IF_IFB)
        assert state.queue is None
        assert state.class_ceilings_mbps == {}

    def test_a_wrong_queue_in_the_kernel_fails_the_apply(self, monkeypatch) -> None:
        """A CAKE request answered by an HTB read-back is not APPLIED."""
        monkeypatch.setattr(enf, "install", lambda request: None)
        monkeypatch.setattr(enf, "_roll_back", lambda snapshot_id: ("FAILED_ROLLED_BACK", ""))
        htb_with_rates = enf.TrafficControlState(
            interface=IF_IFB, qdisc=HTB_SHOW, classes="", filters="",
            class_rates_mbps={DEFAULT_CLASS: 95.0},
            class_ceilings_mbps={DEFAULT_CLASS: 95.0},
            queue=enf.QUEUE_HTB_FQ_CODEL,
        )
        monkeypatch.setattr(enf, "read_state", lambda interface: htb_with_rates)
        result = enf.apply_policy(cake_request(upload=one_class(95.0)))
        assert result["status"] == "FAILED_ROLLED_BACK"
        assert any("asked for a CAKE queue" in m for m in result["mismatches"])


# ---------------------------------------------------------------------------
# Adaptive CAKE (cake-autorate)
# ---------------------------------------------------------------------------

from agent import autorate as ar  # noqa: E402

LIMITS = ar.AutorateLimits(
    min_download_mbps=10.0, max_download_mbps=100.0, min_upload_mbps=2.0, max_upload_mbps=20.0
)


class TestAutorateValidation:
    def test_limits_that_hold_the_base_rates_are_accepted(self) -> None:
        assert cake_request(autorate=LIMITS).validated().autorate == LIMITS

    def test_a_base_rate_outside_the_range_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="must hold its base rate"):
            cake_request(download=one_class(120.0), autorate=LIMITS).validated()

    def test_autorate_needs_a_cake_queue(self) -> None:
        with pytest.raises(ValidationError, match="only drive a CAKE policy"):
            cake_request(queue=enf.QUEUE_HTB_FQ_CODEL, autorate=LIMITS).validated()


class TestAutorateConfig:
    def test_the_config_names_only_laboratory_interfaces_and_the_reflector(self) -> None:
        text = ar.render_config(LIMITS, 95.0, 19.0)
        assert f"dl_if={IF_IFB}" in text
        assert f"ul_if={IF_GW_WAN}" in text
        assert 'reflectors=("10.200.3.2")' in text
        assert "no_pingers=1" in text

    def test_rates_are_whole_kilobits(self) -> None:
        text = ar.render_config(LIMITS, 95.0, 19.0)
        for line in (
            "min_dl_shaper_rate_kbps=10000",
            "base_dl_shaper_rate_kbps=95000",
            "max_dl_shaper_rate_kbps=100000",
            "min_ul_shaper_rate_kbps=2000",
            "base_ul_shaper_rate_kbps=19000",
            "max_ul_shaper_rate_kbps=20000",
        ):
            assert line in text

    def test_a_missing_install_is_refused(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setattr(ar, "INSTALL_DIRECTORY", tmp_path / "absent")
        with pytest.raises(ValidationError, match="not installed"):
            ar.trusted_script()

    def test_a_script_others_can_write_is_refused(self, monkeypatch, tmp_path) -> None:
        script = tmp_path / ar.SCRIPT_NAME
        script.write_text("#!/bin/bash\n")
        script.chmod(0o777)
        monkeypatch.setattr(ar, "INSTALL_DIRECTORY", tmp_path)
        with pytest.raises(ValidationError, match="owned by root"):
            ar.trusted_script()


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def start(self, policy_id, limits, down, up):  # type: ignore[no-untyped-def]
        self.calls.append(f"start {policy_id} {down:g}/{up:g}")

    def stop(self) -> bool:
        self.calls.append("stop")
        return False

    def describe(self) -> dict:
        return {"running": "start" in " ".join(self.calls)}


def _cake_state(interface: str, rate: float) -> enf.TrafficControlState:
    return enf.TrafficControlState(
        interface=interface, qdisc="", classes="", filters="",
        class_rates_mbps={DEFAULT_CLASS: rate}, class_ceilings_mbps={DEFAULT_CLASS: rate},
        queue=enf.QUEUE_CAKE,
    )


class TestAutorateLifecycle:
    def test_it_starts_only_after_the_read_back_matches(self, monkeypatch) -> None:
        recorder = _Recorder()
        monkeypatch.setattr(enf, "AUTORATE", recorder)
        monkeypatch.setattr(enf, "install", lambda request: recorder.calls.append("install"))
        rates = {IF_GW_WAN: 19.0, IF_IFB: 95.0}

        def read(interface: str) -> enf.TrafficControlState:
            recorder.calls.append("read")
            return _cake_state(interface, rates[interface])

        monkeypatch.setattr(enf, "read_state", read)
        result = enf.apply_policy(cake_request(autorate=LIMITS))
        assert result["status"] == "APPLIED"
        first_start = recorder.calls.index("start policy-0001 95/19")
        assert "install" in recorder.calls[:first_start]
        assert "read" in recorder.calls[recorder.calls.index("install"):first_start]

    def test_a_failed_start_is_not_applied(self, monkeypatch) -> None:
        recorder = _Recorder()

        def refuse(*args):  # type: ignore[no-untyped-def]
            raise ValidationError("cake-autorate is not installed")

        recorder.start = refuse  # type: ignore[method-assign]
        monkeypatch.setattr(enf, "AUTORATE", recorder)
        monkeypatch.setattr(enf, "install", lambda request: None)
        monkeypatch.setattr(enf, "_roll_back", lambda snapshot_id: ("FAILED_ROLLED_BACK", ""))
        rates = {IF_GW_WAN: 19.0, IF_IFB: 95.0}
        monkeypatch.setattr(enf, "read_state", lambda i: _cake_state(i, rates[i]))
        result = enf.apply_policy(cake_request(autorate=LIMITS))
        assert result["status"] == "FAILED_ROLLED_BACK"
        assert "cake-autorate did not start" in result["error"]

    def test_clearing_shaping_stops_it_first(self, monkeypatch) -> None:
        recorder = _Recorder()
        monkeypatch.setattr(enf, "AUTORATE", recorder)
        kernel = _FakeKernel()
        monkeypatch.setattr(enf, "in_namespace", kernel)
        enf.clear_shaping()
        assert recorder.calls == ["stop"]
        assert kernel.commands  # and then the qdiscs were removed
