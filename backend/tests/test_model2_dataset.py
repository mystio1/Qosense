"""Model 2 dataset: observable and privileged tables, joined only for labels."""

from __future__ import annotations

import gzip
import json

import pytest

from ml.model2.dataset import build_run_table, evidence_rows, observable_rows
from ml.model2.features import FEATURE_NAMES, OBSERVABLE_COLUMNS
from ml.model2.labels import LabelSpec
from tests.test_replay import _record_live_run, setup  # noqa: F401 - fixture

SPEC = LabelSpec(persistence_ticks=3, refractory_ticks=5, horizon_ticks=(2, 5))


def _frame(t: float, delay: float, gateway_queue: float = 0.0, served: float = 50.0) -> dict:  # type: ignore[type-arg]
    return {"kind": "frame", "t": t, "view": {"latest_snapshot": {
        "elapsed_seconds": t, "added_delay_ms": delay, "jitter_ms": 1.0,
        "packet_loss_percent": 0.0, "active_flows": 4, "usable_capacity_mbps": 90.0,
        "capacity_quality": "GOOD", "policy_id": "policy-1",
        "per_direction": [
            {"direction": "DOWNLOAD", "offered_mbps": served + 2, "served_mbps": served,
             "queue_occupancy_percent": gateway_queue, "dropped_packets": 0},
            {"direction": "UPLOAD", "offered_mbps": 2.0, "served_mbps": 2.0,
             "queue_occupancy_percent": 0.0, "dropped_packets": 0},
        ],
    }}}


def _hidden(t: float, queue_packets: int = 0, download_mbps: float = 100.0) -> dict:  # type: ignore[type-arg]
    return {"elapsed_seconds": t, "queue_limit_packets": 900, "download_mbps": download_mbps,
            "upload_mbps": 20.0, "bottleneck_download": {"queue_packets": queue_packets},
            "bottleneck_upload": {"queue_packets": 0}}


class TestTables:
    def test_observable_rows_carry_only_controller_visible_columns(self) -> None:
        rows = observable_rows([_frame(0.0, 1.0), _frame(1.0, 2.0)])
        assert len(rows) == 2
        assert set(rows[0]) <= set(OBSERVABLE_COLUMNS)

    def test_the_join_computes_true_utilisation_and_provider_queue(self) -> None:
        observable = observable_rows([_frame(0.0, 40.0, served=95.0)])
        (evidence,) = evidence_rows(observable, [_hidden(0.0, queue_packets=450)])
        assert evidence.down_utilisation == pytest.approx(0.95)
        assert evidence.down_bottleneck_queue_percent == pytest.approx(50.0)

    def test_tables_of_different_lengths_are_refused(self) -> None:
        with pytest.raises(ValueError, match="length"):
            evidence_rows(observable_rows([_frame(0.0, 1.0)]), [])

    def test_tables_out_of_step_are_refused(self) -> None:
        with pytest.raises(ValueError, match="Tick 0"):
            evidence_rows(observable_rows([_frame(0.0, 1.0)]), [_hidden(3.0)])


class TestRunTable:
    def test_a_hidden_queue_building_makes_an_onset_the_features_cannot_see(self) -> None:
        frames, hidden = [], []
        for t in range(40):
            congested = 20 <= t < 26
            frames.append(_frame(float(t), 45.0 if congested else 1.0))
            hidden.append(_hidden(float(t), queue_packets=600 if congested else 0))
        table = build_run_table("run-1", frames, hidden, SPEC)
        assert [e.onset for e in table.episodes] == [20]
        assert [w.tick for w in table.labels[2] if w.y == 1] == [18, 19]
        assert list(table.features[0]) == FEATURE_NAMES
        assert table.label_spec_key == SPEC.key()


def test_a_recorded_live_run_becomes_feature_rows(setup) -> None:  # type: ignore[no-untyped-def]  # noqa: F811
    client, agent, _, tmp_path = setup
    _record_live_run(client, agent, ticks=30)
    path = next(
        p for p in (tmp_path / "recordings").glob("*.jsonl.gz") if ".privileged" not in p.name
    )
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        frames = [r for r in (json.loads(line) for line in handle) if r["kind"] == "frame"]
    rows = observable_rows(frames)
    assert len(rows) == 30
    from ml.model2.features import build_all

    assert len(build_all(rows)) == 30


def test_privileged_rows_take_the_link_and_queues_from_the_sidecar() -> None:
    from ml.model2.dataset import privileged_rows

    rows = privileged_rows([
        {"elapsed_seconds": 1.0, "emulator_truth": {
            "queues": {"bottleneck_download": {"queue_packets": 90}},
            "link": {"download_mbps": 25.0, "upload_mbps": 10.0, "queue_limit_packets": 150},
        }},
        {"elapsed_seconds": 2.0, "emulator_truth": None},  # an agent error tick
    ])
    assert rows[0]["download_mbps"] == 25.0 and rows[0]["queue_limit_packets"] == 150
    assert rows[0]["bottleneck_download"] == {"queue_packets": 90}
    assert rows[1]["download_mbps"] is None  # missing, never invented
