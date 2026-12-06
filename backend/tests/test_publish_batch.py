"""Splitting one combined LIVE batch into the two published files changes no run."""

from __future__ import annotations

from typing import Any

from evaluation.publish_batch import CAKE_TABLE_MODES, split

MODES = (
    "NO_QOS",
    "FIXED_SHAPING",
    "TRADITIONAL_ADAPTIVE",
    "CLASSIFIER_ONLY",
    "FIXED_CAKE",
    "ADAPTIVE_CAKE",
    "FULL_QOSENSE",
)


def _batch() -> dict[str, Any]:
    runs: list[dict[str, Any]] = []
    for seed in (2000, 2001):
        for mode in MODES:
            runs.append({"scenario_id": "s", "mode": mode, "seed": seed, "status": "COMPLETED"})
        runs.append(
            {
                "scenario_id": "s",
                "mode": "CLASSIFIER_ONLY",
                "seed": seed,
                "status": "COMPLETED",
                "aa_replicate": True,
            }
        )
    return {
        "data_mode": "LIVE",
        "generated_at": "t",
        "repeats_requested": 2,
        "controller_code": {"a.py": "hash"},
        "summary": {"s": {m: {"added_delay_p95_ms": i} for i, m in enumerate(MODES)}},
        "aa_noise": {"s": {"pairs": 2}},
        "runs": runs,
        "_source": "combined.json",
    }


def test_main_file_has_every_non_cake_mode_and_the_aa_copies() -> None:
    live, _ = split(_batch())
    modes = {r["mode"] for r in live["runs"]}
    assert modes == set(MODES) - {"FIXED_CAKE", "ADAPTIVE_CAKE"}
    assert sum(1 for r in live["runs"] if r.get("aa_replicate")) == 2
    assert list(live["summary"]["s"]) == [m for m in MODES if "CAKE" not in m]
    assert live["aa_noise"] == {"s": {"pairs": 2}}


def test_cake_file_has_cake_and_its_two_anchor_modes_without_aa_copies() -> None:
    _, cake = split(_batch())
    assert {r["mode"] for r in cake["runs"]} == set(CAKE_TABLE_MODES)
    assert not any(r.get("aa_replicate") for r in cake["runs"])
    assert set(cake["summary"]["s"]) == set(CAKE_TABLE_MODES)
    assert cake["aa_noise"] == {"s": None}


def test_runs_and_summaries_are_copied_unchanged_with_provenance() -> None:
    batch = _batch()
    live, cake = split(batch)
    for published in (live, cake):
        for run in published["runs"]:
            assert run in batch["runs"]
        for mode, cell in published["summary"]["s"].items():
            assert cell == batch["summary"]["s"][mode]
        assert published["controller_code"] == batch["controller_code"]
        assert published["published_from"] == "combined.json"
        assert "_source" not in published
