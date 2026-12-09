"""Real-world link profiles must match their published source or say why not."""

from __future__ import annotations

import pytest

from evaluation.real_world_links import LINK_PROFILES, link_profile


@pytest.mark.parametrize("name", sorted(LINK_PROFILES))
def test_every_profile_names_its_source_and_licence(name: str) -> None:
    profile = LINK_PROFILES[name]
    source = profile["source"]
    assert source["licence"]
    assert source["url"].startswith("https://")
    assert profile["source_values"]


@pytest.mark.parametrize("name", sorted(LINK_PROFILES))
def test_every_number_is_the_source_value_unless_an_adjustment_says_so(name: str) -> None:
    profile = LINK_PROFILES[name]
    parameters = profile["parameters"]
    published = profile["source_values"]
    pairs = {
        "bottleneck_download_mbps": next(v for k, v in published.items() if "download" in k),
        "bottleneck_upload_mbps": next(v for k, v in published.items() if "upload" in k),
        "base_rtt_ms": next(v for k, v in published.items() if k.startswith("latency")),
    }
    differing = [
        key for key, value in pairs.items() if abs(parameters[key] - value) > 0.05
    ]
    # Rounding to one decimal place is the only silent change allowed.
    assert len(profile["adjustments"]) >= len(differing), differing


def test_profiles_sit_inside_the_laboratory_bounds() -> None:
    for profile in LINK_PROFILES.values():
        p = profile["parameters"]
        assert 5.0 <= p["bottleneck_download_mbps"] <= 500.0
        assert 2.0 <= p["bottleneck_upload_mbps"] <= 200.0
        assert 5.0 <= p["base_rtt_ms"] <= 200.0
        assert 150.0 <= p.get("queue_limit_packets", 900.0) <= 3000.0


def test_the_fcc_buffer_holds_the_measured_extra_delay() -> None:
    profile = LINK_PROFILES["us_dsl_fcc"]
    p = profile["parameters"]
    held_ms = p["queue_limit_packets"] * 1500 * 8 / (p["bottleneck_download_mbps"] * 1e6) * 1000
    measured = profile["source_values"]["latency_added_under_download_load_dsl_median_ms"]
    assert abs(held_ms - measured) < 1.0, held_ms


def test_an_unknown_profile_is_refused() -> None:
    with pytest.raises(ValueError):
        link_profile("made_up")


def test_the_results_endpoint_names_each_source(tmp_path, monkeypatch) -> None:
    import json

    from fastapi.testclient import TestClient

    from app.api import v1
    from app.main import create_app

    monkeypatch.setattr(v1, "_LIVE_RESULTS", tmp_path / "mode_comparison_live.json")
    with TestClient(create_app()) as client:
        assert client.get("/api/v1/results/real-world").json()["available"] is False

        run = {
            "scenario_id": "iso_during_call",
            "mode": "CLASSIFIER_ONLY",
            "status": "COMPLETED",
            "added_delay_p95_ms": 9.0,
        }
        (tmp_path / "real_world_india_median.json").write_text(
            json.dumps(
                {
                    "data_mode": "LIVE",
                    "repeats_requested": 1,
                    "link_profile": link_profile("india_median"),
                    "summary": {
                        "iso_during_call": {"CLASSIFIER_ONLY": {"added_delay_p95_ms": 9.0}}
                    },
                    "runs": [run],
                }
            ),
            encoding="utf-8",
        )
        body = client.get("/api/v1/results/real-world").json()
    assert body["available"] is True
    (test,) = body["tests"]
    assert test["test_id"] == "india_median"
    assert test["link_profile"]["source"]["licence"].startswith("CC0")
    assert test["trace_source"] is None
    cell = test["scenarios"][0]["modes"]["CLASSIFIER_ONLY"]
    assert cell["metrics"]["added_delay_p95_ms"] == 9.0
