"""Enforcement watchdog: return the gateway to a known-safe state on its own.

The controller runs in a different process, and possibly on a different
machine, from this agent. If it crashes, hangs or loses its connection while
a prioritising policy is installed, that policy would otherwise stay in the
kernel indefinitely, tuned to traffic and capacity that no longer exist.

The watchdog lives here, beside the traffic-control state it protects, so it
keeps working when the controller does not. Its only authority is narrow:

* It arms when a controller policy is applied and verified.
* The controller sends a heartbeat each tick it completes.
* If no heartbeat arrives within the timeout while armed, it installs the
  known-safe profile (one class, the last verified total rate, Fair Queuing
  Controlled Delay underneath: prioritises nothing, starves nothing) through
  the same transactional apply with read-back as any other change.
* If even that cannot be verified, it removes the shaping altogether and
  verifies that the gateway is back to its unshaped baseline.

It never chooses a policy, never raises a rate above what was last verified,
and never acts on anything but heartbeat silence.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from . import enforcement as enf
from .safety import IF_GW_WAN, IF_IFB, Bound

logger = logging.getLogger("qosense.lab.watchdog")

HEARTBEAT_TIMEOUT_SECONDS = Bound(1.0, 30.0, "s")
DEFAULT_TIMEOUT_SECONDS = 3.0
CHECK_INTERVAL_SECONDS = 0.1
SAFE_POLICY_ID = "policy-known-safe"


class EnforcementWatchdog:
    """Heartbeat monitor with the single power to install the safe profile."""

    def __init__(
        self,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.timeout_seconds = HEARTBEAT_TIMEOUT_SECONDS.validate(
            timeout_seconds, "watchdog timeout"
        )
        self._clock = clock
        self._lock = threading.Lock()
        self._armed = False
        self._last_heartbeat: float | None = None
        self._totals: tuple[float, float] | None = None
        self._armed_by: str | None = None
        self._recoveries: list[dict[str, Any]] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # -- inputs ---------------------------------------------------------

    def heartbeat(self) -> dict[str, Any]:
        with self._lock:
            self._last_heartbeat = self._clock()
            return self._describe_locked()

    def policy_applied(self, result: dict[str, Any], request: enf.PolicyRequest) -> None:
        """Arm after a verified controller policy; the safe profile never arms it."""
        if result.get("status") != "APPLIED" or request.policy_id == SAFE_POLICY_ID:
            return
        with self._lock:
            self._armed = True
            self._armed_by = request.policy_id
            self._totals = (request.download.total_mbps, request.upload.total_mbps)
            # The apply itself proves the controller was alive just now.
            self._last_heartbeat = self._clock()

    def disarm(self, reason: str) -> None:
        """A deliberate stop, reset or clear: no recovery is owed."""
        with self._lock:
            if self._armed:
                logger.info("watchdog disarmed: %s", reason)
            self._armed = False
            self._armed_by = None

    # -- the check ------------------------------------------------------

    def check(self) -> dict[str, Any] | None:
        """Recover if armed and the heartbeat is overdue. Returns the record."""
        with self._lock:
            if not self._armed or self._last_heartbeat is None or self._totals is None:
                return None
            silence = self._clock() - self._last_heartbeat
            if silence <= self.timeout_seconds:
                return None
            # One recovery per silence: disarm before acting so a slow apply
            # cannot be started twice.
            self._armed = False
            armed_by = self._armed_by
            download_mbps, upload_mbps = self._totals
        return self._recover(silence, armed_by, download_mbps, upload_mbps)

    def _recover(
        self, silence: float, armed_by: str | None, download_mbps: float, upload_mbps: float
    ) -> dict[str, Any]:
        started = time.perf_counter()
        logger.warning(
            "no controller heartbeat for %.2f s; installing the known-safe profile", silence
        )
        record: dict[str, Any] = {
            "fired_at": datetime.now(UTC).isoformat(),
            "trigger": "HEARTBEAT_TIMEOUT",
            "heartbeat_silence_seconds": round(silence, 3),
            "timeout_seconds": self.timeout_seconds,
            "replaced_policy_id": armed_by,
            "safe_download_mbps": download_mbps,
            "safe_upload_mbps": upload_mbps,
        }
        try:
            applied = enf.apply_policy(enf.known_safe_profile(download_mbps, upload_mbps))
            record["safe_profile_status"] = applied["status"]
            record["mismatches"] = applied.get("mismatches", [])
            if applied["status"] == "APPLIED":
                record["outcome"] = "SAFE_PROFILE_VERIFIED"
            else:
                record["outcome"] = self._clear_and_verify()
        except Exception as exc:  # noqa: BLE001 - the watchdog must not die
            logger.exception("safe profile could not be applied")
            record["safe_profile_status"] = "ERROR"
            record["error"] = str(exc)
            record["outcome"] = self._clear_and_verify()
        record["recovery_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        with self._lock:
            self._recoveries.append(record)
            del self._recoveries[:-20]
        logger.warning("watchdog recovery: %s", record["outcome"])
        return record

    @staticmethod
    def _clear_and_verify() -> str:
        try:
            enf.clear_shaping()
            upload = enf.read_state(IF_GW_WAN)
            download = enf.read_state(IF_IFB)
        except Exception:  # noqa: BLE001
            logger.exception("could not clear shaping")
            return "FAILED_UNVERIFIED"
        empty = not (upload.class_ceilings_mbps or download.class_ceilings_mbps)
        return "SHAPING_REMOVED_VERIFIED" if empty else "FAILED_UNVERIFIED"

    def reconcile_on_start(self) -> dict[str, Any] | None:
        """Remove shaping left behind by an earlier agent process.

        A policy found in the kernel at start-up was installed by a previous
        agent whose controller this agent has never heard from, so nothing is
        watching it. Returning to the unshaped baseline is the only state that
        does not depend on who installed it or why.
        """
        try:
            upload = enf.read_state(IF_GW_WAN)
            download = enf.read_state(IF_IFB)
        except Exception:  # noqa: BLE001 - no laboratory yet is fine
            return None
        if not (upload.class_ceilings_mbps or download.class_ceilings_mbps):
            return None
        started = time.perf_counter()
        record: dict[str, Any] = {
            "fired_at": datetime.now(UTC).isoformat(),
            "trigger": "AGENT_START_FOUND_UNWATCHED_SHAPING",
            "outcome": self._clear_and_verify(),
        }
        record["recovery_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        with self._lock:
            self._recoveries.append(record)
        logger.warning("start-up reconciliation: %s", record["outcome"])
        return record

    # -- thread ---------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.wait(CHECK_INTERVAL_SECONDS):
                try:
                    self.check()
                except Exception:  # noqa: BLE001 - keep watching
                    logger.exception("watchdog check failed")

        self._thread = threading.Thread(target=loop, name="enforcement-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self._thread = None

    # -- report ---------------------------------------------------------

    def describe(self) -> dict[str, Any]:
        with self._lock:
            return self._describe_locked()

    def _describe_locked(self) -> dict[str, Any]:
        age = (
            round(self._clock() - self._last_heartbeat, 3)
            if self._last_heartbeat is not None
            else None
        )
        return {
            "armed": self._armed,
            "armed_by_policy_id": self._armed_by,
            "timeout_seconds": self.timeout_seconds,
            "heartbeat_age_seconds": age,
            "running": self._thread is not None and self._thread.is_alive(),
            "recovery_count": len(self._recoveries),
            "last_recovery": self._recoveries[-1] if self._recoveries else None,
        }


WATCHDOG = EnforcementWatchdog()
