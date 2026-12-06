"""Changing the emulated link never leaves a moment with no emulator.

These run anywhere, with no root and no Linux: the ``tc`` commands are
recorded by a stand-in for the kernel, not executed.
"""

from __future__ import annotations

from typing import Any

import pytest

from agent import topology
from agent.commands import CommandResult
from agent.safety import IF_ISP_GW, IF_ISP_WAN

LINK = topology.LinkProfile(download_mbps=100.0, upload_mbps=20.0, base_rtt_ms=18.0)
DROPPED = topology.LinkProfile(download_mbps=20.0, upload_mbps=20.0, base_rtt_ms=18.0)


class FakeKernel:
    """Records commands and keeps the root qdisc handle of each interface."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.root: dict[str, str] = {}

    def __call__(self, namespace: str, argv: list[str], **_: Any) -> CommandResult:
        self.calls.append(argv)
        interface = argv[argv.index("dev") + 1]
        stdout = ""
        if argv[:3] == ["tc", "qdisc", "show"]:
            if interface in self.root:
                stdout = f"qdisc netem {self.root[interface]} root refcnt 2 limit 900\n"
            else:
                stdout = "qdisc noqueue 0: root refcnt 2\n"
        elif argv[:3] == ["tc", "qdisc", "replace"]:
            self.root[interface] = argv[argv.index("handle") + 1]
        return CommandResult(argv=argv, returncode=0, stdout=stdout, stderr="", duration_ms=1.0)

    def changes(self) -> list[list[str]]:
        return [c for c in self.calls if c[:3] != ["tc", "qdisc", "show"]]


@pytest.fixture
def kernel(monkeypatch: pytest.MonkeyPatch) -> FakeKernel:
    fake = FakeKernel()
    monkeypatch.setattr(topology, "in_namespace", fake)
    return fake


def test_the_emulator_is_replaced_in_one_step_never_deleted_first(kernel: FakeKernel) -> None:
    topology.apply_bottleneck(LINK)
    topology.apply_bottleneck(DROPPED)
    assert kernel.changes()
    assert all(c[:3] == ["tc", "qdisc", "replace"] for c in kernel.changes())


def test_each_change_names_the_handle_not_installed_so_the_kernel_swaps_it(
    kernel: FakeKernel,
) -> None:
    # A replace naming the installed handle would modify that emulator in
    # place instead, keeping its queue: a different behaviour from before.
    seen = []
    for link in (LINK, DROPPED, LINK):
        topology.apply_bottleneck(link)
        seen.append((kernel.root[IF_ISP_GW], kernel.root[IF_ISP_WAN]))
    assert seen == [("10:", "10:"), ("20:", "20:"), ("10:", "10:")]


def test_the_new_emulator_carries_the_link(kernel: FakeKernel) -> None:
    topology.apply_bottleneck(DROPPED)
    download = next(c for c in kernel.changes() if IF_ISP_GW in c)
    assert download[download.index("netem") + 1:download.index("netem") + 3] == [
        "rate", "20.000mbit"
    ]
    assert "delay" in download and "limit" in download


@pytest.mark.parametrize(
    ("installed", "expected"),
    [(None, "10:"), ("0:", "10:"), ("10:", "20:"), ("20:", "10:"), ("8001:", "10:")],
)
def test_next_handle(installed: str | None, expected: str) -> None:
    assert topology.next_emulator_handle(installed) == expected
