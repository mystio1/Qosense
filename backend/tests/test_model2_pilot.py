"""Model 2 pilot report: the sizing arithmetic and the measured reaction time."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ml.model2.pilot_report import measured_reaction, size_collection


def _runs(n: int, onsets_each: int) -> tuple[list[dict], dict]:  # type: ignore[type-arg]
    runs = [{"recording": f"r{i}", "finished_at": f"2026-12-04T01:{2 * i:02d}:00+00:00"}
            for i in range(n)]
    tables = {f"r{i}": SimpleNamespace(episodes=[object()] * onsets_each) for i in range(n)}
    return runs, tables


def test_runs_needed_is_set_by_the_split_that_needs_most() -> None:
    runs, tables = _runs(10, 1)  # one onset per run, two minutes apart
    sizing = size_collection(runs, tables)  # type: ignore[arg-type]
    # train needs 100 onsets from 60% of runs -> 167; validation/test 30 from 20% -> 150
    assert sizing["runs_needed"] == 167
    assert sizing["minutes_per_run"] == pytest.approx(2.0)
    assert sizing["lab_hours_needed"] == pytest.approx(167 * 2 / 60)


def test_no_onsets_gives_no_estimate() -> None:
    runs, tables = _runs(4, 0)
    sizing = size_collection(runs, tables)  # type: ignore[arg-type]
    assert sizing["runs_needed"] is None and sizing["lab_hours_needed"] is None


def test_the_actionable_lead_is_the_measured_reaction_time(tmp_path: Path) -> None:
    path = tmp_path / "reaction_time.json"
    path.write_text(json.dumps({
        "generated_at": "2026-12-04T10:00:00+00:00",
        "selection": {"since": "a", "until": "b", "recordings": 18},
        "recommended_min_actionable_lead_seconds": 4.2,
    }), encoding="utf-8")
    reaction = measured_reaction(path)
    assert reaction is not None
    assert reaction["min_actionable_lead_seconds"] == pytest.approx(4.2)
    assert reaction["selection"]["recordings"] == 18


def test_no_measurement_means_no_actionable_share(tmp_path: Path) -> None:
    assert measured_reaction(tmp_path / "missing.json") is None
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"recommended_min_actionable_lead_seconds": None}),
                     encoding="utf-8")
    assert measured_reaction(empty) is None
