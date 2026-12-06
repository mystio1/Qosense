"""Adaptive CAKE baseline: CAKE whose rate is set by cake-autorate.

cake-autorate is a widely used open-source script (GPL-2.0) that measures
delay to a few reflectors and moves a CAKE queue's rate up while delay stays
low and down when it rises. It is the established answer to the same problem
QoSense's capacity estimator addresses, so it is the fair adaptive baseline.

It is installed separately on the laboratory host by
``scripts/install-cake-autorate.sh`` and is never copied into this repository.

What the agent controls, and nothing more:

* the script that runs is ``cake-autorate.sh`` in a fixed directory, accepted
  only if root owns it and no one else can write to it;
* the configuration is written by this module from fixed interface names, the
  laboratory's own reflector, and whole-number rates validated here;
* one instance at a time, started after a CAKE policy is verified and stopped
  before any other change to traffic control.

cake-autorate changes only the CAKE rate (``tc qdisc change ... cake
bandwidth``). The read-back of a running instance therefore shows the rate it
has chosen, which is the evidence that it is adapting.
"""

from __future__ import annotations

import logging
import os
import signal
import stat
import subprocess
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .commands import executable
from .safety import IF_GW_WAN, IF_IFB, IP_WAN, NS_GATEWAY, RATE_MBPS, ValidationError

logger = logging.getLogger("qosense.lab.autorate")

INSTALL_DIRECTORY = Path(os.environ.get("QOSENSE_CAKE_AUTORATE_DIR", "/opt/cake-autorate"))
SCRIPT_NAME = "cake-autorate.sh"
# cake-autorate requires the file to be named config.<instance>.sh.
RUN_DIRECTORY = Path("/run/qosense/cake-autorate")
CONFIG_PATH = RUN_DIRECTORY / "config.qosense.sh"

# The far side of the emulated provider link. Its replies cross the
# bottleneck in both directions, which is the delay cake-autorate must see.
REFLECTOR = IP_WAN


@dataclass(frozen=True)
class AutorateLimits:
    """The range cake-autorate may move each direction's rate within.

    The policy's own direction totals are the base rates it starts from.
    """

    min_download_mbps: float
    max_download_mbps: float
    min_upload_mbps: float
    max_upload_mbps: float

    def validated(self, base_download_mbps: float, base_upload_mbps: float) -> AutorateLimits:
        values = {
            name: RATE_MBPS.validate(getattr(self, name), name.replace("_", " "))
            for name in (
                "min_download_mbps", "max_download_mbps", "min_upload_mbps", "max_upload_mbps"
            )
        }
        for direction, base in (("download", base_download_mbps), ("upload", base_upload_mbps)):
            low, high = values[f"min_{direction}_mbps"], values[f"max_{direction}_mbps"]
            if not low <= base <= high:
                raise ValidationError(
                    f"cake-autorate {direction} range must hold its base rate: "
                    f"{low:g} <= {base:g} <= {high:g} Mbps does not."
                )
        return AutorateLimits(**values)


def _kbps(mbps: float) -> int:
    return max(1, int(round(mbps * 1000)))


def render_config(
    limits: AutorateLimits, base_download_mbps: float, base_upload_mbps: float
) -> str:
    """The configuration file. Every value is a constant or a whole number."""
    lines = [
        "#!/bin/bash",
        "# Written by the QoSense laboratory agent. Do not edit; it is rewritten",
        "# each time the adaptive CAKE baseline starts.",
        f"dl_if={IF_IFB}",
        f"ul_if={IF_GW_WAN}",
        "adjust_dl_shaper_rate=1",
        "adjust_ul_shaper_rate=1",
        f"min_dl_shaper_rate_kbps={_kbps(limits.min_download_mbps)}",
        f"base_dl_shaper_rate_kbps={_kbps(base_download_mbps)}",
        f"max_dl_shaper_rate_kbps={_kbps(limits.max_download_mbps)}",
        f"min_ul_shaper_rate_kbps={_kbps(limits.min_upload_mbps)}",
        f"base_ul_shaper_rate_kbps={_kbps(base_upload_mbps)}",
        f"max_ul_shaper_rate_kbps={_kbps(limits.max_upload_mbps)}",
        f'reflectors=("{REFLECTOR}")',
        "no_pingers=1",
        "randomize_reflectors=0",
        "pinger_binary=fping",
        "startup_wait_s=0.0",
        "log_to_file=1",
        f'log_file_path_override="{RUN_DIRECTORY}"',
        "output_cake_changes=1",
        "debug=0",
    ]
    return "\n".join(lines) + "\n"


def trusted_script() -> Path:
    """The installed script, refused unless only root can change it."""
    script = INSTALL_DIRECTORY / SCRIPT_NAME
    for path in (INSTALL_DIRECTORY, script):
        try:
            info = path.stat()
        except FileNotFoundError as exc:
            raise ValidationError(
                f"cake-autorate is not installed at {INSTALL_DIRECTORY}. Run "
                "scripts/install-cake-autorate.sh on the laboratory host."
            ) from exc
        if info.st_uid != 0 or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise ValidationError(
                f"{path} must be owned by root and writable by no one else."
            )
    return script


class AutorateProcess:
    """At most one running cake-autorate instance."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._started_at: str | None = None
        self._policy_id: str | None = None

    def start(
        self,
        policy_id: str,
        limits: AutorateLimits,
        base_download_mbps: float,
        base_upload_mbps: float,
    ) -> None:
        script = trusted_script()
        with self._lock:
            self._stop_locked()
            RUN_DIRECTORY.mkdir(parents=True, exist_ok=True)
            CONFIG_PATH.write_text(
                render_config(limits, base_download_mbps, base_upload_mbps), encoding="utf-8"
            )
            CONFIG_PATH.chmod(0o600)
            self._process = subprocess.Popen(  # noqa: S603 - fixed paths, argument array
                [executable("ip"), "netns", "exec", NS_GATEWAY, str(script), str(CONFIG_PATH)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
                start_new_session=True,
            )
            self._started_at = datetime.now(UTC).isoformat()
            self._policy_id = policy_id
            logger.info("cake-autorate started for %s", policy_id)

    def stop(self) -> bool:
        with self._lock:
            return self._stop_locked()

    def _stop_locked(self) -> bool:
        process, self._process = self._process, None
        self._started_at = self._policy_id = None
        if process is None or process.poll() is not None:
            return False
        # The script starts helper processes (pingers, monitors); stop the
        # whole group it leads so none outlives it.
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        except Exception:  # pragma: no cover - best effort teardown
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except Exception:
                return False
        logger.info("cake-autorate stopped")
        return True

    def describe(self) -> dict[str, Any]:
        with self._lock:
            running = self._process is not None and self._process.poll() is None
            return {
                "running": running,
                "policy_id": self._policy_id if running else None,
                "started_at": self._started_at if running else None,
                "exit_code": (
                    self._process.returncode
                    if self._process is not None and not running
                    else None
                ),
                "reflector": REFLECTOR,
            }


AUTORATE = AutorateProcess()
