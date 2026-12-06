"""RFC 10084 Quality of Outcome score."""

from __future__ import annotations

import pytest

from evaluation.qoo import INTERACTIVE, Requirement, qoo_score, run_qoo

# RFC 10084, Section 3.4: the worked example.
RFC_EXAMPLE = Requirement(
    name="RFC 10084 example",
    rop_latency_ms={99: 200.0, 99.9: 300.0},
    cpup_latency_ms={99: 500.0, 99.9: 600.0},
    rop_loss_percent=1.0,
    cpup_loss_percent=5.0,
    min_throughput_mbps=4.0,
)


def test_reproduces_the_rfc_worked_example() -> None:
    score = qoo_score(RFC_EXAMPLE, {99: 350.0, 99.9: 375.0}, 2.0, throughput_mbps=28.0)
    assert score is not None
    assert score.latency == 50.0
    assert score.loss == 75.0
    assert score.throughput == 100.0
    assert score.score == 50.0
    assert score.limited_by == "latency"


def test_optimal_is_100_and_unacceptable_is_0() -> None:
    assert qoo_score(INTERACTIVE, {50: 1.0, 95: 5.0}, 0.0).score == 100.0  # type: ignore[union-attr]
    assert qoo_score(INTERACTIVE, {50: 300.0, 95: 700.0}, 0.0).score == 0.0  # type: ignore[union-attr]


def test_the_worst_dimension_decides() -> None:
    score = qoo_score(INTERACTIVE, {50: 1.0, 95: 5.0}, 1.05)
    assert score is not None
    assert score.latency == 100.0
    assert score.loss == 50.0
    assert score.score == 50.0
    assert score.limited_by == "loss"


def test_throughput_below_requirement_is_zero() -> None:
    score = qoo_score(RFC_EXAMPLE, {99: 100.0, 99.9: 100.0}, 0.0, throughput_mbps=3.0)
    assert score is not None and score.score == 0.0


def test_missing_inputs_are_not_scored_as_perfect() -> None:
    assert qoo_score(INTERACTIVE, {50: 1.0, 95: None}, 0.0) is None
    assert qoo_score(RFC_EXAMPLE, {99: 1.0, 99.9: 1.0}, 0.0, throughput_mbps=None) is None
    no_loss = qoo_score(INTERACTIVE, {50: 1.0, 95: 50.0}, None)
    assert no_loss is not None and no_loss.loss is None


def test_requirements_must_match_the_rfc_rules() -> None:
    with pytest.raises(ValueError, match="same latency percentiles"):
        Requirement("x", {50: 1.0}, {95: 2.0}, 0.1, 2.0)
    with pytest.raises(ValueError, match="worse than ROP"):
        Requirement("x", {50: 5.0}, {50: 5.0}, 0.1, 2.0)


def test_scores_a_comparison_run() -> None:
    row = {"added_delay_median_ms": 0.3, "added_delay_p95_ms": 4.6,
           "delay_sensitive_loss_percent": 0.02}
    assert run_qoo(row).score == 100.0  # type: ignore[union-attr]
    no_qos = {"added_delay_median_ms": 258.0, "added_delay_p95_ms": 362.0,
              "delay_sensitive_loss_percent": 0.09}
    assert run_qoo(no_qos).score == 0.0  # type: ignore[union-attr]
