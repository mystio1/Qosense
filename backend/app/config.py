"""Application configuration and safety bounds.

Bounds here are enforced server-side. A client cannot widen them.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parents[1]

# The checked-in Model 1 artifact, written by ml/train_model1.py. It is trained
# on the observer's window features, so it runs in SIMULATION and LIVE alike.
_DEFAULT_TRAFFIC_CLASSIFIER_PATH = str(
    Path(__file__).resolve().parent
    / "models"
    / "artifacts"
    / "traffic_classifier_window"
    / "model.txt"
)

# The Model 2 artifact, written by ml/model2/final.py. Used only if it is
# there; the registry then still refuses it unless it passed its offline tests.
_CONGESTION_PREDICTOR_PATH = (
    Path(__file__).resolve().parent / "models" / "artifacts" / "congestion_predictor" / "model.txt"
)


def _default_congestion_predictor_path() -> str:
    return str(_CONGESTION_PREDICTOR_PATH) if _CONGESTION_PREDICTOR_PATH.is_file() else ""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="QOSENSE_", env_file=".env", extra="ignore"
    )

    env: str = "development"
    build_version: str = "0.2.0-round2"
    data_mode: str = "SIMULATION"
    allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Laboratory agent. Empty means no privileged Linux control is reachable,
    # which is the default and the only supported state in this build.
    lab_agent_url: str = ""
    lab_agent_token: str = ""
    enable_live_enforcement: bool = False

    # Experiment safety bounds.
    max_scenario_duration_seconds: float = Field(default=600.0, gt=0)
    min_scenario_duration_seconds: float = Field(default=10.0, gt=0)
    max_intent_duration_seconds: float = Field(default=3600.0, gt=0)
    max_policy_rate_step_percent: float = Field(default=20.0, gt=0, le=100)
    require_policy_readback: bool = True
    max_concurrent_experiments: int = Field(default=4, ge=1, le=16)

    # Simulation engine.
    tick_seconds: float = Field(default=0.2, gt=0.01, le=1.0)
    # Whether the server advances running experiments on its own. Tests turn
    # this off so they can step the simulator deterministically.
    autorun_experiment_loop: bool = True
    # A live run samples a real link, so it ticks far slower than the
    # simulator: a probe window needs time to actually contain probes.
    live_tick_seconds: float = Field(default=1.0, ge=0.25, le=10.0)
    event_history_limit: int = Field(default=2000, ge=100)
    subscriber_queue_limit: int = Field(default=512, ge=32)

    # Capacity estimator (M3A).
    capacity_ewma_alpha: float = Field(default=0.25, gt=0, le=1)
    capacity_sample_staleness_seconds: float = Field(default=5.0, gt=0)
    capacity_headroom_fraction: float = Field(default=0.95, gt=0, le=1)

    # Policy engine (M4).
    policy_min_hold_seconds: float = Field(default=4.0, ge=0)
    policy_cooldown_seconds: float = Field(default=3.0, ge=0)
    added_delay_target_ms: float = Field(default=30.0, gt=0)
    bulk_minimum_floor_mbps: float = Field(default=2.0, ge=0)
    verification_window_seconds: float = Field(default=4.0, gt=0)

    # Recording and replay. Every LIVE run is recorded so it can be replayed
    # for review (REPLAY data mode); curated recordings are checked in for
    # demonstrations where no laboratory is reachable.
    record_live_runs: bool = True
    recordings_dir: str = Field(default_factory=lambda: str(_BACKEND_DIR / "recordings"))
    curated_replays_dir: str = Field(default_factory=lambda: str(_BACKEND_DIR / "replays"))

    # Model artifacts. Empty means the model is NOT_CONFIGURED.
    traffic_classifier_path: str = Field(default_factory=lambda: _DEFAULT_TRAFFIC_CLASSIFIER_PATH)
    congestion_predictor_path: str = Field(default_factory=_default_congestion_predictor_path)
    # Mode 4: at most this many switches driven by a Model 2 alarm in any 60 s.
    max_preemptive_switches_per_minute: int = Field(default=2, ge=0, le=10)
    # Fixed-shaping baseline: the shaped rate as a share of the plan rate a
    # user would type into a router. Set once per run and never adapted.
    fixed_shaping_fraction: float = Field(default=0.95, gt=0.5, le=1.0)
    # A Model 2 prediction older than this may not drive a switch.
    max_prediction_age_seconds: float = Field(default=2.5, gt=0, le=10)

    @property
    def origin_list(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
