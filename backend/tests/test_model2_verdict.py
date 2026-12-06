"""The pre-agreed rule for keeping Model 2 (Round 2 item 6), on synthetic runs."""

from __future__ import annotations

import json
from typing import Any

from app.api import v1
from evaluation.model2_verdict import MIN_PAIRED_SEEDS, model2_verdict


def _runs(
    m3: list[float], m4: list[float], scenario: str = "iso_during_call"
) -> list[dict[str, Any]]:
    runs = []
    for seed, (a, b) in enumerate(zip(m3, m4, strict=True)):
        for mode, value in (("CLASSIFIER_ONLY", a), ("FULL_QOSENSE", b)):
            runs.append(
                {
                    "scenario_id": scenario,
                    "mode": mode,
                    "seed": seed,
                    "status": "COMPLETED",
                    "added_delay_p95_ms": value,
                }
            )
    return runs


def _live(runs: list[dict[str, Any]]) -> dict[str, Any]:
    return {"summary": {"iso_during_call": {}}, "runs": runs}


def test_no_verdict_without_mode_4() -> None:
    runs = [r for r in _runs([5.0] * 3, [4.0] * 3) if r["mode"] != "FULL_QOSENSE"]
    assert model2_verdict(_live(runs)) is None


def test_kept_only_when_mode_4_is_clearly_better_on_enough_seeds() -> None:
    n = MIN_PAIRED_SEEDS
    m3 = [10.0 + i for i in range(n)]
    verdict = model2_verdict(_live(_runs(m3, [v - 5.0 for v in m3])))
    assert verdict is not None
    assert verdict["model_2_kept"] is True
    assert verdict["scenarios"][0]["median_difference_ms"] == -5.0


def test_a_clear_win_on_too_few_seeds_is_not_enough() -> None:
    verdict = model2_verdict(_live(_runs([10.0, 11.0, 12.0], [5.0, 6.0, 7.0])))
    assert verdict is not None
    assert verdict["scenarios"][0]["mode_4_better"] is False
    assert verdict["model_2_kept"] is False


def test_worse_or_noisy_mode_4_is_not_kept() -> None:
    n = MIN_PAIRED_SEEDS
    verdict = model2_verdict(_live(_runs([5.0] * n, [5.0 + (i % 3) - 1 for i in range(n)])))
    assert verdict is not None
    assert verdict["model_2_kept"] is False


def test_invalid_runs_are_left_out() -> None:
    runs = _runs([10.0, 11.0], [5.0, 6.0])
    runs[1]["status"] = "INVALID_INFRASTRUCTURE"  # seed 0, Mode 4
    verdict = model2_verdict(_live(runs))
    assert verdict is not None
    assert verdict["scenarios"][0]["paired_seeds"] == 1


def test_an_aa_copy_never_replaces_the_main_mode_3_run() -> None:
    runs = _runs([10.0], [5.0])
    runs.append({**runs[0], "added_delay_p95_ms": 1.0, "aa_replicate": True})
    verdict = model2_verdict(_live(runs))
    assert verdict is not None
    assert verdict["scenarios"][0]["paired_seeds"] == 1
    assert verdict["scenarios"][0]["median_difference_ms"] == -5.0


def test_the_dashboard_gets_the_same_verdict_as_the_document(client) -> None:  # type: ignore[no-untyped-def]
    published = json.loads(v1._LIVE_RESULTS.read_text(encoding="utf-8"))
    body = client.get("/api/v1/results/live").json()
    assert body["model_2_verdict"] == model2_verdict(published)
