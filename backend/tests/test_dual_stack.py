"""The dual-stack scenario: IPv6 and IPv4 flows in one laboratory run."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.domain.enums import LIVE_ONLY_SCENARIOS, DataMode, ExperimentMode
from app.domain.experiment import ExperimentCreateRequest
from app.simulation.scenarios import ISO_DURING_CALL, SCENARIOS

IPV6_FLOWS = {"call-down", "call-up", "web-phone", "iso-download"}


def test_the_dual_stack_scenario_mixes_both_families() -> None:
    scenario = SCENARIOS["dual_stack_call"]
    families = {f.flow_id: f.address_family for f in scenario.flows}
    assert {f for f, family in families.items() if family == "IPv6"} == IPV6_FLOWS
    assert "IPv4" in families.values()


def test_apart_from_the_family_it_is_the_disc_image_scenario() -> None:
    dual = SCENARIOS["dual_stack_call"]
    assert [f.model_dump(exclude={"address_family"}) for f in dual.flows] == [
        f.model_dump(exclude={"address_family"}) for f in ISO_DURING_CALL.flows
    ]
    assert dual.parameters == ISO_DURING_CALL.parameters


def test_every_other_scenario_is_ipv4_only_so_published_results_are_unchanged() -> None:
    for scenario_id, scenario in SCENARIOS.items():
        if scenario_id == "dual_stack_call":
            continue
        assert {f.address_family for f in scenario.flows} == {"IPv4"}, scenario_id


def test_live_only_flag_matches_the_request_rule() -> None:
    assert {s for s, d in SCENARIOS.items() if d.live_only} == set(LIVE_ONLY_SCENARIOS)


def test_a_simulated_dual_stack_run_is_refused_with_a_reason() -> None:
    with pytest.raises(ValidationError, match="runs only in the laboratory"):
        ExperimentCreateRequest(
            scenario_id="dual_stack_call",
            mode=ExperimentMode.CLASSIFIER_ONLY,
            data_mode=DataMode.SIMULATION,
        )


def test_a_live_dual_stack_request_is_valid() -> None:
    request = ExperimentCreateRequest(
        scenario_id="dual_stack_call",
        mode=ExperimentMode.CLASSIFIER_ONLY,
        data_mode=DataMode.LIVE,
    )
    assert request.scenario_id == "dual_stack_call"


def test_the_api_lists_flow_families_and_the_live_only_flag(client: TestClient) -> None:
    scenarios = {s["scenario_id"]: s for s in client.get("/api/v1/scenarios").json()}
    dual = scenarios["dual_stack_call"]
    assert dual["live_only"] is True
    assert {f["flow_id"] for f in dual["flows"] if f["address_family"] == "IPv6"} == IPV6_FLOWS
    assert scenarios["iso_during_call"]["live_only"] is False
