"""Estimated voice-call MOS (ITU-T G.107 E-model)."""

from __future__ import annotations

import pytest

from evaluation.mos import (
    delay_impairment,
    loss_impairment,
    mos_from_r,
    run_mos,
    voice_mos,
)


def test_perfect_network_scores_the_g711_ceiling() -> None:
    # R = 93.2 with no delay or loss: MOS about 4.41, the best G.711 can score.
    score = voice_mos(0.0, 0.0)
    assert score.r_factor == pytest.approx(93.2)
    assert score.mos == pytest.approx(4.41, abs=0.01)


def test_mos_from_r_known_points_and_bounds() -> None:
    assert mos_from_r(-5) == 1.0
    assert mos_from_r(0) == 1.0
    assert mos_from_r(100) == 4.5
    assert mos_from_r(120) == 4.5
    # Standard R-to-MOS reference points.
    assert mos_from_r(80) == pytest.approx(4.02, abs=0.01)
    assert mos_from_r(70) == pytest.approx(3.60, abs=0.01)
    assert mos_from_r(50) == pytest.approx(2.58, abs=0.01)


def test_delay_impairment_has_a_knee_at_177_ms() -> None:
    assert delay_impairment(100) == pytest.approx(2.4)
    assert delay_impairment(177.3) == pytest.approx(0.024 * 177.3)
    assert delay_impairment(300) == pytest.approx(0.024 * 300 + 0.11 * (300 - 177.3))
    assert delay_impairment(-10) == 0.0


def test_loss_impairment_g711_plc() -> None:
    assert loss_impairment(0) == 0.0
    # 1% random loss with PLC: 95 * 1 / (1 + 25.1) = 3.64.
    assert loss_impairment(1.0) == pytest.approx(3.64, abs=0.01)
    assert loss_impairment(150) == loss_impairment(100)


def test_more_delay_or_loss_never_scores_better() -> None:
    previous = 5.0
    for d in range(0, 1000, 25):
        m = voice_mos(float(d), 0.0).mos
        assert m <= previous
        previous = m
    previous = 5.0
    for loss in (0, 0.1, 0.5, 1, 2, 5, 10, 30):
        m = voice_mos(20.0, float(loss)).mos
        assert m <= previous
        previous = m


def test_run_mos_uses_half_rtt_added_p95_and_jitter_buffer() -> None:
    row = {
        "base_rtt_ms": 18.0,
        "added_delay_p95_ms": 10.0,
        "jitter_median_ms": 1.5,
        "delay_sensitive_loss_percent": 0.0,
    }
    score = run_mos(row)
    assert score is not None
    assert score.one_way_delay_ms == pytest.approx(9.0 + 10.0 + 3.0)
    assert 4.3 < score.mos < 4.42


def test_bufferbloat_run_scores_badly() -> None:
    row = {
        "base_rtt_ms": 18.0,
        "added_delay_p95_ms": 700.0,
        "jitter_median_ms": 20.0,
        "delay_sensitive_loss_percent": 3.0,
    }
    score = run_mos(row)
    assert score is not None
    assert score.mos < 2.0


def test_missing_inputs_give_no_score() -> None:
    full = {
        "base_rtt_ms": 18.0,
        "added_delay_p95_ms": 10.0,
        "jitter_median_ms": 1.0,
        "delay_sensitive_loss_percent": 0.1,
    }
    for key in ("base_rtt_ms", "added_delay_p95_ms", "delay_sensitive_loss_percent"):
        assert run_mos({**full, key: None}) is None
    # Missing jitter means no jitter buffer, not no score.
    assert run_mos({**full, "jitter_median_ms": None}) is not None
