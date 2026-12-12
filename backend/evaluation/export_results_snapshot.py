"""Export the published LIVE comparison for the dashboard's offline mode.

The dashboard normally reads ``GET /api/v1/results/live``. When the server is
not running — a judge opening the built site, or a laptop with the backend
down — Home and Results fall back to the file this script writes. It is the
same endpoint's own response, captured verbatim: no value is recomputed,
rounded or filled in here.

Replay recording ids are dropped, because a replay needs the server that holds
the recording. Everything else is kept exactly as the endpoint returned it.

Usage (from ``backend/``)::

    python -m evaluation.export_results_snapshot

Writes ``frontend/src/data/results_snapshot.json``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import app

BACKEND = Path(__file__).resolve().parents[1]
OUTPUT = BACKEND.parent / "frontend" / "src" / "data" / "results_snapshot.json"


def _drop_recordings(value: Any) -> Any:
    """Remove recording ids: offline there is no server to play them back."""
    if isinstance(value, dict):
        return {k: _drop_recordings(v) for k, v in value.items() if k != "recording_id"}
    if isinstance(value, list):
        return [_drop_recordings(v) for v in value]
    return value


def main() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/results/live")
    response.raise_for_status()
    payload = response.json()
    if not payload.get("available"):
        raise SystemExit(f"The server has no published comparison: {payload.get('reason')}")

    snapshot = _drop_recordings(payload)
    snapshot["offline_snapshot"] = True
    OUTPUT.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    scenarios = len(snapshot.get("scenarios", []))
    print(f"Wrote {OUTPUT} ({scenarios} scenarios, {snapshot.get('total_runs')} runs)")


if __name__ == "__main__":
    main()
