"""Listing recordings reads only their summaries, with the same values as a full load."""

from __future__ import annotations

from pathlib import Path

from app.replay.recording import FORMAT, RecordingLibrary, RunRecorder, load, summarise


def _record(path: Path, *, finish: bool) -> None:
    recorder = RunRecorder(path)
    recorder.header(
        experiment_id="exp-0001",
        data_mode="LIVE",
        recorded_at="2026-12-04T18:00:00+00:00",
        config={"scenario_id": "iso_during_call", "scenario_name": "Disc", "mode": "NO_QOS"},
    )
    for tick in range(5):
        recorder.event(tick * 1.0, {"type": "metrics.snapshot", "sequence": tick})
        recorder.frame(tick * 1.0 + 0.5, {"state": {"tick": tick}})
    if finish:
        recorder.close(state={"status": "COMPLETED"}, report={})
    else:
        recorder._abandon()  # an interrupted run: no footer


def test_summary_matches_a_full_load(tmp_path: Path) -> None:
    for finish in (True, False):
        path = tmp_path / f"run-{finish}.jsonl.gz"
        _record(path, finish=finish)
        full = load(path, path.name, True).summary()
        assert summarise(path, path.name, True) == full
        assert full["complete"] is finish
        assert full["duration_seconds"] == 4.5
        assert full["event_count"] == 5


def test_library_lists_curated_only_on_request(tmp_path: Path) -> None:
    curated, recorded = tmp_path / "replays", tmp_path / "recordings"
    curated.mkdir()
    recorded.mkdir()
    _record(curated / "a-curated.jsonl.gz", finish=True)
    _record(recorded / "b-recorded.jsonl.gz", finish=True)
    library = RecordingLibrary(curated, recorded)
    assert [s["recording_id"] for s in library.list()] == ["a-curated", "b-recorded"]
    assert [s["recording_id"] for s in library.list(curated_only=True)] == ["a-curated"]
    assert library.has_replayable()
    assert library.get("b-recorded").header["format"] == FORMAT
