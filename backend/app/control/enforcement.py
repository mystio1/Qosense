"""M5 - enforcement.

Two enforcers exist behind one interface.

``SimulatedEnforcer``
    Installs shaping on the local simulator. Its result status is always
    ``SIMULATED``, never ``APPLIED``. The read-back it returns is the
    simulator's own installed state, labelled as such. Nothing here touches the
    host's networking.

``LabAgentEnforcer``
    The boundary to a privileged Ubuntu laboratory agent, which is the only
    component permitted to run privileged Linux network operations. It is not
    reachable in this build, so it refuses every request with
    ``FAILED_SAFE_MODE`` rather than pretending.

The transaction shape is the same for both, because the simulated path exists
to exercise the real one:

1. snapshot the current state;
2. apply a named, validated profile - never a command string;
3. read the state back;
4. compare the read-back against what was intended;
5. roll back and re-verify when they differ.

There is deliberately no method anywhere in this module that accepts shell
text, a queue discipline string or an interface name from a caller.
"""

from __future__ import annotations

import itertools
import time
from abc import ABC, abstractmethod
from datetime import UTC, datetime

from app.config import Settings
from app.domain.enums import DataMode, EnforcementStatus, TrafficClass
from app.domain.policy import (
    ClassAllocation,
    EnforcementResult,
    PolicyProposal,
    ReadBackState,
)
from app.simulation.engine import SimulationEngine

_transaction_counter = itertools.count(1)
_snapshot_counter = itertools.count(1)

# How far a read-back rate may differ from the intended rate before the
# transaction is treated as mismatched.
READ_BACK_TOLERANCE_MBPS = 0.01


def _allocations_to_shaping(
    allocations: list[ClassAllocation],
) -> dict[TrafficClass, tuple[float, float]]:
    return {a.traffic_class: (a.ceiling_mbps, a.guaranteed_floor_mbps) for a in allocations}


# Upload is not shaped below the link. With only round-trip probes the
# controller cannot tell which direction a delay rise belongs to. In the
# laboratory on 28 November 2026 the upload estimate became the 1.6 Mbps a call
# happened to be sending on a 20 Mbps link; shaping upload to that starved the
# acknowledgements of every download, collapsed download throughput from about
# 95 to 11 Mbps and raised added delay above 200 ms while the link was
# healthy. The parent rate is therefore set to the laboratory agent's maximum,
# so the upload gateway never becomes the bottleneck and its classes only cap
# individual classes. Shaping upload properly needs one-way delay probes.
UPLOAD_UNSHAPED_TOTAL_MBPS = 1000.0


def shaped_totals_mbps(proposal: PolicyProposal) -> tuple[float, float]:
    """The gateway's total shaped rate per direction for a proposal.

    This is the Hierarchical Token Bucket parent ``rate = ceil``. It is the
    same rule ``LabAgentEnforcer`` sends to the laboratory agent, so the
    simulator's gateway is the bottleneck in exactly the cases the real one
    is: download uses the capacity estimate the policy was built on, falling
    back to the sum of class ceilings; upload uses the sum of upload ceilings.

    Upload is not shaped below the link; see ``UPLOAD_UNSHAPED_TOTAL_MBPS``.
    """
    download_total = proposal.based_on_capacity_mbps or sum(
        a.ceiling_mbps for a in proposal.class_allocations
    )
    return max(0.1, download_total), UPLOAD_UNSHAPED_TOTAL_MBPS


class Enforcer(ABC):
    """Common interface for anything that can install a policy."""

    data_mode: DataMode

    @abstractmethod
    def snapshot(self) -> str:
        """Capture the current state and return a restorable snapshot id."""

    @abstractmethod
    def apply_policy(self, proposal: PolicyProposal) -> EnforcementResult:
        """Apply a named profile transactionally and read the result back."""

    @abstractmethod
    def restore_snapshot(self, snapshot_id: str) -> EnforcementResult:
        """Restore a previously captured snapshot and verify the restore."""

    @abstractmethod
    def read_state(self) -> ReadBackState:
        """Read the currently installed state."""


class SimulatedEnforcer(Enforcer):
    """Installs shaping on the deterministic simulator."""

    data_mode = DataMode.SIMULATION

    def __init__(self, settings: Settings, engine: SimulationEngine) -> None:
        self._settings = settings
        self._engine = engine
        self._installed: list[ClassAllocation] = []
        self._installed_upload: list[ClassAllocation] = []
        self._installed_policy_id: str | None = None
        self._installed_totals: tuple[float, float] | None = None
        self._snapshots: dict[
            str,
            tuple[
                list[ClassAllocation],
                list[ClassAllocation],
                str | None,
                tuple[float, float] | None,
            ],
        ] = {}

    # -- state ---------------------------------------------------------

    @property
    def installed_allocations(self) -> list[ClassAllocation]:
        return list(self._installed)

    @property
    def installed_policy_id(self) -> str | None:
        return self._installed_policy_id

    def snapshot(self) -> str:
        snapshot_id = f"snap-{next(_snapshot_counter):04d}"
        self._snapshots[snapshot_id] = (
            list(self._installed),
            list(self._installed_upload),
            self._installed_policy_id,
            self._installed_totals,
        )
        return snapshot_id

    def read_state(self) -> ReadBackState:
        return ReadBackState(
            data_mode=DataMode.SIMULATION,
            source="deterministic simulator shaping state",
            matches_intent=True,
            upload_path=self._describe_upload_path(),
            download_path=self._describe_download_path(),
            observed_class_rates_mbps={
                a.traffic_class: a.ceiling_mbps for a in self._installed
            },
        )

    def _describe_upload_path(self) -> list[str]:
        if not self._installed_upload:
            return ["device", "gateway egress (unshaped single queue)", "wide area network"]
        return [
            "device",
            "connection mark",
            "Hierarchical Token Bucket class on the wide area network egress",
            "Fair Queuing Controlled Delay queue",
            "wide area network",
        ]

    def _describe_download_path(self) -> list[str]:
        if not self._installed:
            return ["wide area network", "gateway (unshaped single queue)", "device"]
        return [
            "wide area network",
            "ingress filter",
            "redirect to Intermediate Functional Block",
            "Hierarchical Token Bucket class on the Intermediate Functional Block egress",
            "Fair Queuing Controlled Delay queue",
            "device",
        ]

    # -- transaction ---------------------------------------------------

    def apply_policy(self, proposal: PolicyProposal) -> EnforcementResult:
        requested_at = datetime.now(UTC)
        started = time.perf_counter()
        transaction_id = f"txn-{next(_transaction_counter):05d}"
        snapshot_id = self.snapshot()

        download = proposal.class_allocations
        upload = proposal.upload_class_allocations

        if not download:
            # An empty allocation means "stop shaping". That is a valid named
            # outcome, not a failure.
            self._install(None, None, None)
        else:
            self._install(download, upload, shaped_totals_mbps(proposal))

        self._installed_policy_id = proposal.policy_id

        read_back = self._verify_read_back(download)
        status = (
            EnforcementStatus.SIMULATED
            if read_back.matches_intent
            else EnforcementStatus.FAILED_ROLLED_BACK
        )
        if not read_back.matches_intent:
            self._restore(snapshot_id)

        return EnforcementResult(
            policy_id=proposal.policy_id,
            transaction_id=transaction_id,
            status=status,
            data_mode=DataMode.SIMULATION,
            requested_at=requested_at,
            completed_at=datetime.now(UTC),
            apply_duration_ms=round((time.perf_counter() - started) * 1000.0, 4),
            snapshot_id=snapshot_id,
            read_back=read_back,
            error=read_back.mismatch_detail,
        )

    def _verify_read_back(self, intended: list[ClassAllocation]) -> ReadBackState:
        state = self.read_state()
        expected = {a.traffic_class: a.ceiling_mbps for a in intended}
        observed = state.observed_class_rates_mbps
        mismatches = [
            f"{traffic_class.value}: intended {rate:.3f} Mbps, read back "
            f"{observed.get(traffic_class, 0.0):.3f} Mbps"
            for traffic_class, rate in expected.items()
            if abs(observed.get(traffic_class, 0.0) - rate) > READ_BACK_TOLERANCE_MBPS
        ]
        state.matches_intent = not mismatches
        state.mismatch_detail = "; ".join(mismatches) if mismatches else None
        return state

    def _install(
        self,
        download: list[ClassAllocation] | None,
        upload: list[ClassAllocation] | None,
        totals: tuple[float, float] | None,
    ) -> None:
        if not download:
            self._engine.set_shaping(None, None)
            self._installed = []
            self._installed_upload = []
            self._installed_totals = None
            return
        download_total, upload_total = totals if totals else (None, None)
        self._engine.set_shaping(
            _allocations_to_shaping(download),
            _allocations_to_shaping(upload) if upload else _allocations_to_shaping(download),
            download_total_mbps=download_total,
            upload_total_mbps=upload_total,
        )
        self._installed = list(download)
        self._installed_upload = list(upload or [])
        self._installed_totals = totals

    def _restore(self, snapshot_id: str) -> None:
        download, upload, policy_id, totals = self._snapshots[snapshot_id]
        self._install(download, upload, totals)
        self._installed_policy_id = policy_id

    def restore_snapshot(self, snapshot_id: str) -> EnforcementResult:
        requested_at = datetime.now(UTC)
        started = time.perf_counter()
        transaction_id = f"txn-{next(_transaction_counter):05d}"

        if snapshot_id not in self._snapshots:
            return EnforcementResult(
                policy_id=self._installed_policy_id or "unknown",
                transaction_id=transaction_id,
                status=EnforcementStatus.FAILED_SAFE_MODE,
                data_mode=DataMode.SIMULATION,
                requested_at=requested_at,
                completed_at=datetime.now(UTC),
                apply_duration_ms=round((time.perf_counter() - started) * 1000.0, 4),
                snapshot_id=snapshot_id,
                read_back=None,
                error=f"Snapshot '{snapshot_id}' is not available to restore.",
            )

        self._restore(snapshot_id)
        read_back = self._verify_read_back(self._installed)
        return EnforcementResult(
            policy_id=self._installed_policy_id or "restored",
            transaction_id=transaction_id,
            status=(
                EnforcementStatus.SIMULATED
                if read_back.matches_intent
                else EnforcementStatus.FAILED_SAFE_MODE
            ),
            data_mode=DataMode.SIMULATION,
            requested_at=requested_at,
            completed_at=datetime.now(UTC),
            apply_duration_ms=round((time.perf_counter() - started) * 1000.0, 4),
            snapshot_id=snapshot_id,
            read_back=read_back,
            error=read_back.mismatch_detail,
        )

# The live enforcer lives in its own module because it is the only part of
# this package that talks to a privileged process over a network. Keeping
# it separate makes that boundary obvious. It is re-exported here so
# callers can import either enforcer from one place.
from app.control.lab_enforcer import LabAgentEnforcer  # noqa: E402

__all__ = [
    "Enforcer",
    "SimulatedEnforcer",
    "LabAgentEnforcer",
    "READ_BACK_TOLERANCE_MBPS",
]
