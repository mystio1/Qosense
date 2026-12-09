"""The dashboard's results page reads the published LIVE comparison unchanged."""

from __future__ import annotations

import json

from app.api import v1


def test_results_match_the_published_file(client) -> None:  # type: ignore[no-untyped-def]
    published = json.loads(v1._LIVE_RESULTS.read_text(encoding="utf-8"))
    body = client.get("/api/v1/results/live").json()

    assert body["available"] is True
    assert body["data_mode"] == "LIVE"
    assert body["generated_at"] == published["generated_at"]
    assert body["total_runs"] == len(published["runs"])
    for scenario in body["scenarios"]:
        for mode, cell in scenario["modes"].items():
            source = published["summary"][scenario["scenario_id"]][mode]
            # Every number served is the published one; nothing is recomputed.
            # The two derived scores, Quality of Outcome and the estimated voice
            # MOS, are recomputed here from the same main runs (A/A copies and
            # invalid runs left out).
            derived = {"qoo_interactive": v1._qoo_cell, "voice_mos": v1._mos_cell}
            for name, value in cell["metrics"].items():
                if name in derived:
                    valid = [
                        r for r in published["runs"]
                        if r["scenario_id"] == scenario["scenario_id"] and r["mode"] == mode
                        and r.get("status") == "COMPLETED" and not r.get("aa_replicate")
                    ]
                    assert value == derived[name](valid)
                    assert value["runs"] <= cell["valid_runs"]
                    continue
                assert value == source[name]


def test_no_recording_is_offered_without_one(client) -> None:  # type: ignore[no-untyped-def]
    """The test settings hold no recordings, so no cell may point at one."""
    body = client.get("/api/v1/results/live").json()
    assert all(
        cell["recording_id"] is None
        for scenario in body["scenarios"]
        for cell in scenario["modes"].values()
    )


def test_missing_file_is_reported_not_invented(client, monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(v1, "_LIVE_RESULTS", tmp_path / "absent.json")
    body = client.get("/api/v1/results/live").json()
    assert body == {"available": False, "reason": "No LIVE comparison has been published."}


def _cake_file(tmp_path, runs):  # type: ignore[no-untyped-def]
    metrics = {"added_delay_p95_ms": {"runs": 1, "median": 107.5, "min": 107.5, "max": 107.5}}
    path = tmp_path / "mode_comparison_live_cake.json"
    path.write_text(
        json.dumps(
            {
                "data_mode": "LIVE",
                "generated_at": "2026-12-05T17:38:21+00:00",
                "repeats_requested": 1,
                "runs": runs,
                "summary": {
                    "iso_during_call": {"ADAPTIVE_CAKE": metrics},
                    "bottleneck_drop": {"ADAPTIVE_CAKE": metrics},
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def test_no_cake_block_until_cake_has_been_measured(client, monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(v1, "_CAKE_RESULTS", tmp_path / "absent.json")
    assert client.get("/api/v1/results/live").json()["cake"] is None
    failed = [{"scenario_id": "bottleneck_drop", "mode": "ADAPTIVE_CAKE", "status": "INVALID"}]
    monkeypatch.setattr(v1, "_CAKE_RESULTS", _cake_file(tmp_path, failed))
    assert client.get("/api/v1/results/live").json()["cake"] is None


def test_the_cake_block_holds_only_measured_cells(client, monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    run = {"scenario_id": "bottleneck_drop", "mode": "ADAPTIVE_CAKE", "status": "COMPLETED"}
    monkeypatch.setattr(v1, "_CAKE_RESULTS", _cake_file(tmp_path, [run]))
    cake = client.get("/api/v1/results/live").json()["cake"]
    assert cake["repeats_per_cell"] == 1
    assert [s["scenario_id"] for s in cake["scenarios"]] == ["bottleneck_drop"]
    cell = cake["scenarios"][0]["modes"]["ADAPTIVE_CAKE"]
    assert cell["valid_runs"] == 1
    assert cell["metrics"]["added_delay_p95_ms"]["median"] == 107.5
