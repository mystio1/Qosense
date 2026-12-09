"""The real 4G trace scenarios replay the published trace, and only in the lab."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.domain.enums import DataMode, ExperimentMode
from app.domain.experiment import ExperimentCreateRequest
from app.simulation import traces
from app.simulation.scenarios import REAL_4G_STEADY, REAL_4G_VARIABLE

LAB_TRACES = Path(__file__).resolve().parents[2] / "lab" / "agent" / "traces.py"


def _lab_constants() -> dict[str, object]:
    namespace: dict[str, object] = {}
    exec(compile(LAB_TRACES.read_text(encoding="utf-8"), str(LAB_TRACES), "exec"), namespace)  # noqa: S102 - our own file
    return namespace


def test_backend_and_laboratory_hold_the_same_trace() -> None:
    lab = _lab_constants()
    assert lab["UCC_4G_STEADY_MBPS"] == traces.UCC_4G_STEADY_MBPS
    assert lab["UCC_4G_VARIABLE_MBPS"] == traces.UCC_4G_VARIABLE_MBPS
    assert lab["TRACE_STEP_SECONDS"] == traces.TRACE_STEP_SECONDS


@pytest.mark.parametrize(
    ("scenario", "rates"),
    [
        (REAL_4G_STEADY, traces.UCC_4G_STEADY_MBPS),
        (REAL_4G_VARIABLE, traces.UCC_4G_VARIABLE_MBPS),
    ],
)
def test_the_link_follows_the_trace_every_step(scenario, rates) -> None:
    assert scenario.default_download_mbps == rates[0]
    steps = [(i.at_seconds, i.download_mbps) for i in scenario.impairments]
    expected = [(n * traces.TRACE_STEP_SECONDS, r) for n, r in enumerate(rates) if n > 0]
    assert steps == expected
    # The trace covers the whole run.
    assert len(rates) * traces.TRACE_STEP_SECONDS >= scenario.default_duration_seconds
    assert scenario.live_only


def test_the_trace_is_refused_in_simulation() -> None:
    with pytest.raises(ValidationError):
        ExperimentCreateRequest(
            scenario_id="real_4g_variable",
            mode=ExperimentMode.CLASSIFIER_ONLY,
            data_mode=DataMode.SIMULATION,
        )
