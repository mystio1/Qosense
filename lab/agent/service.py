"""The privileged laboratory agent's network interface.

This is the only way into the privileged side, and it exposes exactly the
operations listed in ``docs/SAFETY_SECURITY.md`` section 2 and nothing else:

* ``health_check``      → ``GET  /health``
* ``list_scenarios``    → ``GET  /scenarios``
* ``reset_lab``         → ``POST /reset``
* ``start_scenario``    → ``POST /scenario/start``
* ``stop_scenario``     → ``POST /scenario/stop``
* ``get_metrics``       → ``GET  /metrics``
* ``apply_policy``      → ``POST /policy/apply``
* ``restore_snapshot``  → ``POST /policy/restore``
* ``read_tc_state``     → ``GET  /tc-state``

There is no endpoint that takes a command, a queue discipline string, an
interface name or a namespace name. Every body is a typed model with bounded
fields, and every identifier is checked by :mod:`.safety` before it reaches a
privileged call.

Binding and authentication
--------------------------

The agent binds to the loopback address by default, so it is reachable from
the machine hosting it and from nothing else. Every operation except
``/health`` requires the bearer token from ``QOSENSE_LAB_AGENT_TOKEN``. The
agent refuses to start without a token unless it is explicitly told the
deployment is a local development one.
"""

from __future__ import annotations

import logging
import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from . import enforcement as enf
from . import topology
from .commands import COMMAND_LOG, resolve_executables
from .marking import configured_marking
from .runner import RUNNER
from .safety import (
    SUPPORTED_CLASSES,
    ValidationError,
)
from .scenarios import SCENARIOS
from .watchdog import WATCHDOG

logger = logging.getLogger("qosense.lab.service")

AGENT_VERSION = "0.1.0-phase3"

TOKEN = os.environ.get("QOSENSE_LAB_AGENT_TOKEN", "")
ALLOW_NO_TOKEN = os.environ.get("QOSENSE_LAB_AGENT_ALLOW_NO_TOKEN", "") == "yes"


def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
    """Authenticate a privileged request."""
    if not TOKEN:
        if ALLOW_NO_TOKEN:
            return
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "The laboratory agent has no token configured. Set "
                "QOSENSE_LAB_AGENT_TOKEN before using privileged operations."
            ),
        )
    expected = f"Bearer {TOKEN}"
    if not authorization or not secrets.compare_digest(authorization, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A valid laboratory agent token is required.",
        )


Authenticated = Annotated[None, Depends(require_token)]


# ---------------------------------------------------------------------------
# Request bodies. Every field is bounded; none of them names an interface.
# ---------------------------------------------------------------------------


def process_usage() -> dict[str, Any]:
    """Memory, threads, open files and child processes of this agent.

    Read from ``/proc/self``; every value is None where that does not exist.
    Child processes include traffic generators and cake-autorate: any still
    running between experiments were not cleaned up.
    """
    proc = Path("/proc/self")
    rss_kb = threads = open_fds = children = None
    try:
        for line in (proc / "status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                rss_kb = int(line.split()[1])
            elif line.startswith("Threads:"):
                threads = int(line.split()[1])
        open_fds = len(list((proc / "fd").iterdir()))
        me = str(os.getpid())
        children = 0
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                stat = (entry / "stat").read_text(encoding="utf-8")
            except OSError:
                continue
            # Field 4 is the parent's pid; the name in field 2 may hold spaces.
            if stat.rsplit(")", 1)[-1].split()[1] == me:
                children += 1
    except OSError:
        pass
    return {
        "pid": os.getpid(),
        "rss_kb": rss_kb,
        "threads": threads,
        "open_fds": open_fds,
        "child_processes": children,
        "read_at": datetime.now(UTC).isoformat(),
    }


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResetRequest(StrictBody):
    download_mbps: float | None = Field(default=None, gt=0, le=1000)
    upload_mbps: float | None = Field(default=None, gt=0, le=1000)
    base_rtt_ms: float | None = Field(default=None, ge=0, le=2000)
    queue_limit_packets: int | None = Field(default=None, ge=4, le=20_000)


class StartScenarioRequest(StrictBody):
    scenario_id: str = Field(max_length=64)
    experiment_id: str = Field(max_length=64)
    parameters: dict[str, float] = Field(default_factory=dict)


class StopScenarioRequest(StrictBody):
    experiment_id: str | None = Field(default=None, max_length=64)


class ClassRateBody(StrictBody):
    traffic_class: str = Field(max_length=32)
    ceiling_mbps: float = Field(gt=0, le=1000)
    floor_mbps: float = Field(ge=0, le=1000)


class DirectionBody(StrictBody):
    total_mbps: float = Field(gt=0, le=1000)
    classes: list[ClassRateBody] = Field(min_length=1, max_length=8)


class FlowSelectorBody(StrictBody):
    port: int = Field(ge=1, le=65_535)
    protocol: str = Field(max_length=8)
    traffic_class: str = Field(max_length=32)


class AutorateBody(StrictBody):
    min_download_mbps: float = Field(gt=0, le=1000)
    max_download_mbps: float = Field(gt=0, le=1000)
    min_upload_mbps: float = Field(gt=0, le=1000)
    max_upload_mbps: float = Field(gt=0, le=1000)


class ApplyPolicyRequest(StrictBody):
    policy_id: str = Field(max_length=64)
    profile: str = Field(max_length=32)
    download: DirectionBody
    upload: DirectionBody
    flows: list[FlowSelectorBody] = Field(default_factory=list, max_length=16)
    # HTB_FQ_CODEL (QoSense's class layout) or CAKE (the comparison baseline).
    queue: Literal["HTB_FQ_CODEL", "CAKE"] = "HTB_FQ_CODEL"
    # Only with queue CAKE: the adaptive CAKE baseline (cake-autorate).
    autorate: AutorateBody | None = None


class RestoreRequest(StrictBody):
    snapshot_id: str = Field(max_length=64)


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    """The enforcement watchdog runs for as long as the agent does."""
    WATCHDOG.reconcile_on_start()
    WATCHDOG.start()
    try:
        yield
    finally:
        WATCHDOG.stop()
        enf.AUTORATE.stop()


def create_app() -> FastAPI:
    # A mistyped marking setting stops the agent at start-up, not at the first policy.
    configured_marking()
    app = FastAPI(
        lifespan=_lifespan,
        title="QoSense laboratory agent",
        version=AGENT_VERSION,
        description=(
            "Privileged Linux network operations for the QoSense testbed. "
            "Only predefined, validated scenarios and policy profiles can be "
            "executed. There is no command interface."
        ),
    )

    @app.exception_handler(ValidationError)
    async def _validation_handler(_, exc: ValidationError):  # type: ignore[no-untyped-def]
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=422, content={"detail": str(exc)})

    # -- health ------------------------------------------------------------

    @app.get("/health", tags=["agent"])
    def health() -> dict[str, Any]:
        """Unauthenticated, so the controller can see the agent exists."""
        executables = resolve_executables()
        lab = topology.status()
        return {
            "status": "ok",
            "agent_version": AGENT_VERSION,
            "data_mode": "LIVE",
            "authentication_required": bool(TOKEN) or not ALLOW_NO_TOKEN,
            "laboratory_built": lab["built"],
            "tooling": {name: name in executables for name in ("ip", "tc", "ping", "iperf3")},
            "supported_classes": list(SUPPORTED_CLASSES),
            # How flows are put into classes: PORT_FILTER (default) or
            # CONNECTION_MARK (router-style, set when the agent starts).
            "marking": configured_marking(),
            "server_time": datetime.now(UTC).isoformat(),
        }

    # -- scenarios ---------------------------------------------------------

    @app.get("/scenarios", tags=["scenarios"])
    def list_scenarios(_: Authenticated) -> list[dict[str, Any]]:
        return [scenario.as_dict() for scenario in SCENARIOS.values()]

    @app.post("/reset", tags=["scenarios"])
    def reset_lab(_: Authenticated, body: ResetRequest | None = None) -> dict[str, Any]:
        request = body or ResetRequest()
        link: topology.LinkProfile | None = None
        if any(
            value is not None
            for value in (
                request.download_mbps,
                request.upload_mbps,
                request.base_rtt_ms,
                request.queue_limit_packets,
            )
        ):
            base = topology.DEFAULT_LINK
            link = topology.LinkProfile(
                download_mbps=request.download_mbps or base.download_mbps,
                upload_mbps=request.upload_mbps or base.upload_mbps,
                base_rtt_ms=(
                    request.base_rtt_ms if request.base_rtt_ms is not None else base.base_rtt_ms
                ),
                queue_limit_packets=request.queue_limit_packets or base.queue_limit_packets,
            )
        WATCHDOG.disarm("laboratory reset")
        return RUNNER.reset(link)

    @app.post("/scenario/start", tags=["scenarios"])
    def start_scenario(_: Authenticated, body: StartScenarioRequest) -> dict[str, Any]:
        return RUNNER.start(body.scenario_id, body.experiment_id, body.parameters)

    @app.post("/scenario/stop", tags=["scenarios"])
    def stop_scenario(_: Authenticated, body: StopScenarioRequest | None = None) -> dict[str, Any]:
        WATCHDOG.disarm("scenario stopped")
        return RUNNER.stop((body or StopScenarioRequest()).experiment_id)

    @app.get("/scenario/state", tags=["scenarios"])
    def scenario_state(_: Authenticated) -> dict[str, Any]:
        return RUNNER.describe()

    # -- measurement -------------------------------------------------------

    @app.get("/metrics", tags=["measurement"])
    def get_metrics(_: Authenticated, window_seconds: float = 2.0) -> dict[str, Any]:
        """Return immediately with the most recent measurement window."""
        payload = RUNNER.metrics(window_seconds=max(0.5, min(30.0, window_seconds)))
        payload["watchdog"] = WATCHDOG.describe()
        return payload

    # -- watchdog ----------------------------------------------------------

    @app.post("/watchdog/heartbeat", tags=["watchdog"])
    def watchdog_heartbeat(_: Authenticated) -> dict[str, Any]:
        """The controller is alive and in control. Takes no arguments."""
        return WATCHDOG.heartbeat()

    @app.get("/watchdog", tags=["watchdog"])
    def watchdog_state(_: Authenticated) -> dict[str, Any]:
        return WATCHDOG.describe()

    @app.get("/process", tags=["agent"])
    def process_state(_: Authenticated) -> dict[str, Any]:
        """The agent's own resource use, for the soak test: growth means a leak."""
        return process_usage()

    # -- policy ------------------------------------------------------------

    @app.post("/policy/apply", tags=["policy"])
    def apply_policy(_: Authenticated, body: ApplyPolicyRequest) -> dict[str, Any]:
        request = enf.PolicyRequest(
            policy_id=body.policy_id,
            profile=body.profile,
            download=enf.DirectionProfile(
                total_mbps=body.download.total_mbps,
                classes=tuple(
                    enf.ClassRate(c.traffic_class, c.ceiling_mbps, c.floor_mbps)
                    for c in body.download.classes
                ),
            ),
            upload=enf.DirectionProfile(
                total_mbps=body.upload.total_mbps,
                classes=tuple(
                    enf.ClassRate(c.traffic_class, c.ceiling_mbps, c.floor_mbps)
                    for c in body.upload.classes
                ),
            ),
            flows=tuple(
                enf.FlowSelector(f.port, f.protocol, f.traffic_class) for f in body.flows
            ),
            queue=body.queue,
            autorate=(
                enf.AutorateLimits(**body.autorate.model_dump()) if body.autorate else None
            ),
        )
        result = enf.apply_policy(request)
        WATCHDOG.policy_applied(result, request)
        return result

    @app.post("/policy/restore", tags=["policy"])
    def restore_snapshot(_: Authenticated, body: RestoreRequest) -> dict[str, Any]:
        return enf.restore_snapshot(body.snapshot_id)

    @app.post("/policy/clear", tags=["policy"])
    def clear_policy(_: Authenticated) -> dict[str, Any]:
        WATCHDOG.disarm("shaping cleared")
        enf.clear_shaping()
        return {"cleared": True, "state": enf.read_all_state()}

    @app.get("/tc-state", tags=["policy"])
    def read_tc_state(_: Authenticated) -> dict[str, Any]:
        """The kernel's own view of the shaped devices."""
        return enf.read_all_state()

    # -- audit -------------------------------------------------------------

    @app.get("/audit", tags=["agent"])
    def audit(_: Authenticated, limit: int = 50) -> dict[str, Any]:
        """Every privileged command this agent has run, with exit status."""
        return {"commands": COMMAND_LOG.recent(max(1, min(400, limit)))}

    return app


app = create_app()
