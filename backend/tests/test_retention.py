"""The backend forgets old runs instead of growing for ever (found by the soak test)."""

from __future__ import annotations

import pytest

from app.config import Settings
from app.domain.enums import ExperimentMode, ExperimentStatus
from app.domain.experiment import ExperimentCreateRequest
from app.runtime import retention
from app.runtime.retention import RetainingExperimentManager
from app.state import AppState


def _request(seed: int) -> ExperimentCreateRequest:
    return ExperimentCreateRequest(
        scenario_id="iso_during_call", mode=ExperimentMode.CLASSIFIER_ONLY, seed=seed
    )


@pytest.fixture
def state(monkeypatch: pytest.MonkeyPatch) -> AppState:
    monkeypatch.setattr(retention, "KEEP_FINISHED", 2)
    monkeypatch.setattr(retention, "KEEP_UNSTARTED", 2)
    return AppState.build(Settings(max_concurrent_experiments=3))


def _finished(state: AppState, seed: int) -> str:
    run = state.manager.create(_request(seed))
    run.start()
    run.tick()
    run.stop()
    assert run.status in retention.FINISHED
    return str(run.experiment_id)


def test_the_application_uses_the_retaining_manager() -> None:
    assert isinstance(AppState.build(Settings()).manager, RetainingExperimentManager)


def test_only_the_newest_finished_runs_are_kept(state: AppState) -> None:
    ids = [_finished(state, seed) for seed in range(5)]
    state.manager.forget_old_runs()
    kept = [r.experiment_id for r in state.manager.all()]
    assert kept == ids[-2:]
    with pytest.raises(KeyError):
        state.manager.get(ids[0])


def test_a_running_run_is_never_forgotten(state: AppState) -> None:
    running = state.manager.create(_request(100))
    running.start()
    for seed in range(5):
        _finished(state, seed)
    state.manager.forget_old_runs()
    assert state.manager.get(running.experiment_id).status is ExperimentStatus.RUNNING
    running.stop()


def test_old_unstarted_runs_are_forgotten(state: AppState) -> None:
    ids = [state.manager.create(_request(seed)).experiment_id for seed in range(4)]
    state.manager.forget_old_runs()
    assert [r.experiment_id for r in state.manager.all()] == ids[-2:]


def test_a_forgotten_run_leaves_no_events_behind(state: AppState) -> None:
    first = _finished(state, 0)
    assert any(e.experiment_id == first for e in state.bus._history)
    for seed in range(1, 4):
        _finished(state, seed)
    state.manager.forget_old_runs()
    assert not any(e.experiment_id == first for e in state.bus._history)


def test_creating_a_run_forgets_old_ones(state: AppState) -> None:
    for seed in range(4):
        _finished(state, seed)
    state.manager.create(_request(50))
    assert sum(r.status in retention.FINISHED for r in state.manager.all()) == 2
