"""Real 4G trace scenarios: the link follows the trace and keeps its queue.

No root and no Linux needed: commands are recorded, not executed. The
real-kernel check is in ``test_laboratory.py`` (``TestTraceRateChange``).
"""

from __future__ import annotations

from typing import Any

import pytest

from agent import topology
from agent.commands import CommandResult
from agent.scenarios import SCENARIOS
from agent.traces import TRACE_STEP_SECONDS, UCC_4G_STEADY_MBPS, UCC_4G_VARIABLE_MBPS


class Recorder:
    def __init__(self, root: str) -> None:
        self.calls: list[list[str]] = []
        self.root = root

    def __call__(self, namespace: str, argv: list[str], **_: Any) -> CommandResult:
        self.calls.append(argv)
        stdout = self.root if argv[:3] == ["tc", "qdisc", "show"] else ""
        return CommandResult(
            argv=argv, returncode=0, stdout=stdout, stderr="", duration_ms=1.0
        )


@pytest.mark.parametrize(
    ("scenario_id", "rates"),
    [("real_4g_steady", UCC_4G_STEADY_MBPS), ("real_4g_variable", UCC_4G_VARIABLE_MBPS)],
)
def test_the_link_follows_the_trace_in_place(scenario_id: str, rates: tuple[float, ...]) -> None:
    scenario = SCENARIOS[scenario_id]
    assert scenario.download_mbps == rates[0]
    steps = [(i.at_seconds, i.download_mbps) for i in scenario.impairments]
    assert steps == [(n * TRACE_STEP_SECONDS, r) for n, r in enumerate(rates) if n > 0]
    assert all(i.keep_queue for i in scenario.impairments)
    # Every trace rate is inside the laboratory's bounds.
    assert all(5.0 <= r <= 500.0 for r in rates)


def test_a_one_off_drop_still_installs_a_fresh_emulator() -> None:
    assert not any(i.keep_queue for i in SCENARIOS["bottleneck_drop"].impairments)


def test_a_trace_step_changes_the_rate_without_replacing_the_queue(monkeypatch) -> None:
    recorder = Recorder("qdisc netem 10: root refcnt 2 limit 900 delay 9ms rate 42Mbit\n")
    monkeypatch.setattr(topology, "in_namespace", recorder)
    topology.change_download_rate(
        topology.LinkProfile(download_mbps=31.4, upload_mbps=20.0, base_rtt_ms=18.0)
    )
    writes = [c for c in recorder.calls if c[:2] == ["tc", "qdisc"] and c[2] != "show"]
    assert len(writes) == 1
    command = writes[0]
    assert command[2] == "change"
    assert command[command.index("handle") + 1] == "10:"
    assert command[command.index("rate") + 1] == "31.400mbit"
    assert command[command.index("dev") + 1] == topology.IF_ISP_GW
