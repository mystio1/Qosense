"""The enforcement watchdog: when it acts, what it installs, and what it never does.

These use a fake clock and a fake enforcer, so they need no root. The
real-kernel version, with an actual controller process killed mid-run, is in
``test_laboratory.py`` and ``scripts/fault_injection.py``.
"""

from __future__ import annotations

from typing import Any

import pytest

from agent import enforcement as enf
from agent import watchdog as wd
from agent.safety import ValidationError


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class _FakeKernel:
    """Records what the watchdog asked for, and answers like the agent."""

    def __init__(self, *, apply_status: str = "APPLIED", raise_on_apply: bool = False,
                 clear_leaves_classes: bool = False) -> None:
        self.applied: list[enf.PolicyRequest] = []
        self.cleared = 0
        self.apply_status = apply_status
        self.raise_on_apply = raise_on_apply
        self.clear_leaves_classes = clear_leaves_classes

    def apply_policy(self, request: enf.PolicyRequest) -> dict[str, Any]:
        if self.raise_on_apply:
            raise RuntimeError("tc exploded")
        self.applied.append(request)
        return {"status": self.apply_status, "mismatches": []}

    def clear_shaping(self) -> None:
        self.cleared += 1

    def read_state(self, interface: str) -> enf.TrafficControlState:
        ceilings = {"UNKNOWN": 5.0} if self.clear_leaves_classes else {}
        return enf.TrafficControlState(
            interface=interface, qdisc="", classes="", filters="",
            class_ceilings_mbps=ceilings,
        )


@pytest.fixture
def kernel(monkeypatch: pytest.MonkeyPatch) -> _FakeKernel:
    fake = _FakeKernel()
    monkeypatch.setattr(wd.enf, "apply_policy", fake.apply_policy)
    monkeypatch.setattr(wd.enf, "clear_shaping", fake.clear_shaping)
    monkeypatch.setattr(wd.enf, "read_state", fake.read_state)
    return fake


def _controller_policy(download: float = 80.0, upload: float = 1000.0) -> enf.PolicyRequest:
    return enf.PolicyRequest(
        policy_id="policy-controller-7",
        profile="PROTECT_INTERACTIVE",
        download=enf.DirectionProfile(
            total_mbps=download,
            classes=(enf.ClassRate("INTERACTIVE", 10.0, 2.0), enf.ClassRate("BULK", 70.0, 1.0)),
        ),
        upload=enf.DirectionProfile(
            total_mbps=upload, classes=(enf.ClassRate("BULK", upload, 1.0),)
        ),
        flows=(),
    )


def _armed(clock: _Clock) -> wd.EnforcementWatchdog:
    dog = wd.EnforcementWatchdog(timeout_seconds=3.0, clock=clock)
    dog.policy_applied({"status": "APPLIED"}, _controller_policy())
    return dog


class TestWhenItActs:
    def test_unarmed_it_never_acts(self, kernel: _FakeKernel) -> None:
        clock = _Clock()
        dog = wd.EnforcementWatchdog(timeout_seconds=3.0, clock=clock)
        dog.heartbeat()
        clock.now += 60
        assert dog.check() is None
        assert kernel.applied == [] and kernel.cleared == 0

    def test_regular_heartbeats_keep_it_quiet(self, kernel: _FakeKernel) -> None:
        clock = _Clock()
        dog = _armed(clock)
        for _ in range(20):
            clock.now += 1.0
            dog.heartbeat()
            assert dog.check() is None
        assert kernel.applied == []

    def test_silence_at_the_timeout_is_not_yet_a_failure(self, kernel: _FakeKernel) -> None:
        clock = _Clock()
        dog = _armed(clock)
        clock.now += 3.0
        assert dog.check() is None

    def test_silence_past_the_timeout_installs_the_safe_profile_once(
        self, kernel: _FakeKernel
    ) -> None:
        clock = _Clock()
        dog = _armed(clock)
        clock.now += 3.2
        record = dog.check()
        assert record is not None
        assert record["outcome"] == "SAFE_PROFILE_VERIFIED"
        assert record["replaced_policy_id"] == "policy-controller-7"
        assert record["heartbeat_silence_seconds"] == pytest.approx(3.2)
        # Once per silence, not once per check.
        clock.now += 10
        assert dog.check() is None
        assert len(kernel.applied) == 1

    def test_a_failed_policy_does_not_arm_it(self, kernel: _FakeKernel) -> None:
        clock = _Clock()
        dog = wd.EnforcementWatchdog(timeout_seconds=3.0, clock=clock)
        dog.policy_applied({"status": "FAILED_ROLLED_BACK"}, _controller_policy())
        clock.now += 60
        assert dog.check() is None

    @pytest.mark.parametrize("reason", ["scenario stopped", "shaping cleared", "laboratory reset"])
    def test_a_deliberate_stop_owes_no_recovery(self, kernel: _FakeKernel, reason: str) -> None:
        clock = _Clock()
        dog = _armed(clock)
        dog.disarm(reason)
        clock.now += 60
        assert dog.check() is None
        assert kernel.applied == []

    def test_a_heartbeat_after_recovery_does_not_rearm_it(self, kernel: _FakeKernel) -> None:
        clock = _Clock()
        dog = _armed(clock)
        clock.now += 5
        dog.check()
        dog.heartbeat()
        clock.now += 60
        assert dog.check() is None
        assert len(kernel.applied) == 1


class TestWhatItInstalls:
    def test_the_safe_profile_prioritises_nothing_at_the_last_verified_rate(
        self, kernel: _FakeKernel
    ) -> None:
        clock = _Clock()
        dog = wd.EnforcementWatchdog(timeout_seconds=3.0, clock=clock)
        dog.policy_applied({"status": "APPLIED"}, _controller_policy(download=64.0))
        clock.now += 4
        dog.check()
        (safe,) = kernel.applied
        assert safe.policy_id == wd.SAFE_POLICY_ID
        assert safe.download.total_mbps == 64.0  # never above what was verified
        assert [c.traffic_class for c in safe.download.classes] == ["UNKNOWN"]
        assert [c.traffic_class for c in safe.upload.classes] == ["UNKNOWN"]
        assert safe.flows == ()

    def test_its_own_safe_profile_never_arms_it(self, kernel: _FakeKernel) -> None:
        clock = _Clock()
        dog = wd.EnforcementWatchdog(timeout_seconds=3.0, clock=clock)
        dog.policy_applied({"status": "APPLIED"}, enf.known_safe_profile(50.0, 1000.0))
        clock.now += 60
        assert dog.check() is None

    def test_an_unverified_safe_profile_falls_back_to_removing_shaping(
        self, monkeypatch: pytest.MonkeyPatch, kernel: _FakeKernel
    ) -> None:
        kernel.apply_status = "FAILED_ROLLED_BACK"
        clock = _Clock()
        dog = _armed(clock)
        clock.now += 4
        record = dog.check()
        assert record is not None
        assert record["outcome"] == "SHAPING_REMOVED_VERIFIED"
        assert kernel.cleared == 1

    def test_an_error_while_applying_still_ends_in_a_verified_state(
        self, kernel: _FakeKernel
    ) -> None:
        kernel.raise_on_apply = True
        clock = _Clock()
        dog = _armed(clock)
        clock.now += 4
        record = dog.check()
        assert record is not None
        assert record["safe_profile_status"] == "ERROR"
        assert record["outcome"] == "SHAPING_REMOVED_VERIFIED"

    def test_an_unconfirmed_clear_is_reported_as_a_failure(self, kernel: _FakeKernel) -> None:
        kernel.apply_status = "FAILED_SAFE_MODE"
        kernel.clear_leaves_classes = True
        clock = _Clock()
        dog = _armed(clock)
        clock.now += 4
        record = dog.check()
        assert record is not None
        assert record["outcome"] == "FAILED_UNVERIFIED"

    def test_every_recovery_is_reported(self, kernel: _FakeKernel) -> None:
        clock = _Clock()
        dog = _armed(clock)
        clock.now += 4
        dog.check()
        state = dog.describe()
        assert state["recovery_count"] == 1
        assert state["armed"] is False
        assert state["last_recovery"]["outcome"] == "SAFE_PROFILE_VERIFIED"


class TestBounds:
    @pytest.mark.parametrize("timeout", [0.0, 0.5, 31.0, float("nan")])
    def test_the_timeout_is_bounded(self, timeout: float) -> None:
        with pytest.raises(ValidationError):
            wd.EnforcementWatchdog(timeout_seconds=timeout)


class TestServiceInterface:
    @pytest.fixture
    def client(self, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
        import importlib

        from fastapi.testclient import TestClient

        monkeypatch.setenv("QOSENSE_LAB_AGENT_TOKEN", "test-token")
        import agent.service as service

        importlib.reload(service)
        return TestClient(service.create_app())

    def test_heartbeat_and_state_need_a_token(self, client) -> None:  # type: ignore[no-untyped-def]
        assert client.post("/watchdog/heartbeat").status_code == 401
        assert client.get("/watchdog").status_code == 401

    def test_a_heartbeat_takes_no_instructions(self, client) -> None:  # type: ignore[no-untyped-def]
        auth = {"Authorization": "Bearer test-token"}
        response = client.post(
            "/watchdog/heartbeat", headers=auth,
            json={"timeout_seconds": 999, "profile": "anything"},
        )
        assert response.status_code == 200
        assert response.json()["timeout_seconds"] == wd.DEFAULT_TIMEOUT_SECONDS


class TestStartUpReconciliation:
    def test_shaping_left_by_an_earlier_agent_is_removed_and_verified(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        state = {"classes": {"BULK": 40.0}}
        cleared: list[bool] = []

        def read_state(interface: str) -> enf.TrafficControlState:
            return enf.TrafficControlState(
                interface=interface, qdisc="", classes="", filters="",
                class_ceilings_mbps=dict(state["classes"]),
            )

        def clear() -> None:
            cleared.append(True)
            state["classes"] = {}

        monkeypatch.setattr(wd.enf, "read_state", read_state)
        monkeypatch.setattr(wd.enf, "clear_shaping", clear)
        dog = wd.EnforcementWatchdog()
        record = dog.reconcile_on_start()
        assert record is not None
        assert record["trigger"] == "AGENT_START_FOUND_UNWATCHED_SHAPING"
        assert record["outcome"] == "SHAPING_REMOVED_VERIFIED"
        assert cleared == [True]

    def test_an_unshaped_gateway_is_left_alone(self, kernel: _FakeKernel) -> None:
        assert wd.EnforcementWatchdog().reconcile_on_start() is None
        assert kernel.cleared == 0
