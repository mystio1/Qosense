"""How many experiments the backend keeps in memory.

Every run holds its samples, policy history, leases and recording state until
it is forgotten. The one-hour soak test (``evaluation/soak.py``, 6 December
2026) found the backend growing by about 6.5 MB per LIVE run because nothing
was ever forgotten. Over days on a public server that is unbounded.

This manager keeps the most recent finished runs, enough for the dashboard's
experiment list and for a report requested just after a run ends, and forgets
older ones. A LIVE run is already saved to disk as a recording when it ends,
so forgetting it here loses nothing that can be replayed. Running and paused
runs are never forgotten.

This lives outside ``app/runtime/experiment.py`` on purpose: that file is part
of the controller fingerprint stored with every published result, and keeping
finished runs in memory has no effect on what the controller decides.
"""

from __future__ import annotations

from typing import Any

from app.domain.enums import ExperimentStatus
from app.runtime.experiment import ExperimentManager

# Finished runs kept for the experiment list and late report requests.
KEEP_FINISHED = 20
# Runs created but never started. A client starts a run right after creating
# it; a pile of unstarted runs is either abandoned or abuse.
KEEP_UNSTARTED = 10

FINISHED = (ExperimentStatus.COMPLETED, ExperimentStatus.STOPPED, ExperimentStatus.FAILED)


class RetainingExperimentManager(ExperimentManager):
    """An experiment manager that forgets old runs instead of keeping all of them."""

    def create(self, request: Any) -> Any:
        self.forget_old_runs()
        return super().create(request)

    def reset(self, experiment_id: str) -> Any:
        replacement = super().reset(experiment_id)
        self.forget_old_runs()
        return replacement

    def forget_old_runs(self) -> list[str]:
        """Forget the oldest finished and unstarted runs beyond the limits.

        Returns the identifiers forgotten, oldest first.
        """
        runs = list(self._runs.values())  # insertion order: oldest first
        finished = [r for r in runs if r.status in FINISHED]
        unstarted = [r for r in runs if r.status is ExperimentStatus.CREATED]
        drop = finished[: max(0, len(finished) - KEEP_FINISHED)]
        drop += unstarted[: max(0, len(unstarted) - KEEP_UNSTARTED)]
        forgotten: list[str] = []
        for run in drop:
            self._runs.pop(run.experiment_id, None)
            self._next_tick.pop(run.experiment_id, None)
            self.bus.clear(run.experiment_id)
            forgotten.append(run.experiment_id)
        return forgotten
