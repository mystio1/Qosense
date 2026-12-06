"""Quality of Outcome (QoO) score, as defined in RFC 10084 (November 2026).

RFC 10084, "Quality of Outcome (QoO)", B. I. Teigen Monclair, M. Olden and
I. Kunze (Ed.), Informational. Section 3.3 defines the score:

    for each latency percentile i:
        m_i = clamp(0, 1 - (ML[i] - ROP[i]) / (CPUP[i] - ROP[i]), 1)
    QoO_latency    = min(m_i) * 100
    QoO_loss       = clamp(0, 1 - (M_Loss - ROP_Loss) / (CPUP_Loss - ROP_Loss), 1) * 100
    QoO_throughput = 100 if M_Throughput >= R_Throughput else 0
    QoO            = min(QoO_latency, QoO_loss, QoO_throughput)

ROP is "Requirements for Optimal Performance" (score 100) and CPUP "Conditions
at the Point of Unacceptable Performance" (score 0); between them the score is
linear. The RFC gives no universal thresholds: requirements are per
application and, in its words, subjective. The ones below are ours and are
stated next to every score.

Scoring only. The controller never sees this score.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Requirement:
    """One application's requirement, in the RFC's terms.

    Latency thresholds are keyed by percentile (50 = median). The RFC requires
    the same percentiles in ROP and CPUP. Loss is in percent. A throughput
    requirement of ``None`` leaves the throughput term out.
    """

    name: str
    rop_latency_ms: dict[float, float]
    cpup_latency_ms: dict[float, float]
    rop_loss_percent: float
    cpup_loss_percent: float
    min_throughput_mbps: float | None = None
    notes: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if set(self.rop_latency_ms) != set(self.cpup_latency_ms):
            raise ValueError(
                "ROP and CPUP must use the same latency percentiles (RFC 10084, 3.2.1)."
            )
        for p in self.rop_latency_ms:
            if self.cpup_latency_ms[p] <= self.rop_latency_ms[p]:
                raise ValueError(f"CPUP must be worse than ROP at percentile {p}.")
        if self.cpup_loss_percent <= self.rop_loss_percent:
            raise ValueError("CPUP loss must be worse than ROP loss.")


# Calls and games, on delay added by load (probe round trip above the idle
# path) and on call and game packet loss. Our choice, not the RFC's:
#   * ROP p95 30 ms is the Round 1 target for call delay; p50 10 ms keeps the
#     typical packet well inside it.
#   * CPUP p95 200 ms and the loss thresholds 0.1% / 2% are the RFC's own
#     illustration values (RFC 10084, Figure 1); p50 100 ms is half-way.
# Measured on added delay, not total latency: the emulated path's fixed
# round trip (18 ms) is the same in every mode, and the added part is what
# QoS controls. That is a deviation from the RFC's total-latency framing.
INTERACTIVE = Requirement(
    name="Calls and games",
    rop_latency_ms={50: 10.0, 95: 30.0},
    cpup_latency_ms={50: 100.0, 95: 200.0},
    rop_loss_percent=0.1,
    cpup_loss_percent=2.0,
    notes=[
        "Two-way delay added by load (round trip above the idle path), not one-way delay.",
        "Thresholds are QoSense's choice; RFC 10084 gives none for this application.",
    ],
)


def _linear(measured: float, rop: float, cpup: float) -> float:
    m = 1.0 - (measured - rop) / (cpup - rop)
    return min(1.0, max(0.0, m))


@dataclass(frozen=True)
class QoOScore:
    score: float
    latency: float
    loss: float | None
    throughput: float | None

    @property
    def limited_by(self) -> str:
        parts = {"latency": self.latency, "loss": self.loss, "throughput": self.throughput}
        return min((v, k) for k, v in parts.items() if v is not None)[1]


def qoo_score(
    requirement: Requirement,
    latency_ms: dict[float, float | None],
    loss_percent: float | None,
    throughput_mbps: float | None = None,
) -> QoOScore | None:
    """The RFC 10084 score (0 to 100), or ``None`` if a required input is missing.

    A missing latency percentile gives ``None``. A missing loss measurement
    leaves the loss term out, and the result says so (``loss is None``): it is
    not scored as perfect.
    """
    measured = {p: latency_ms.get(p) for p in requirement.rop_latency_ms}
    known = {p: v for p, v in measured.items() if v is not None}
    if len(known) != len(measured):
        return None
    latency = 100.0 * min(
        _linear(known[p], requirement.rop_latency_ms[p], requirement.cpup_latency_ms[p])
        for p in requirement.rop_latency_ms
    )
    loss = (
        100.0
        * _linear(loss_percent, requirement.rop_loss_percent, requirement.cpup_loss_percent)
        if loss_percent is not None
        else None
    )
    throughput: float | None = None
    if requirement.min_throughput_mbps is not None:
        if throughput_mbps is None:
            return None
        throughput = 100.0 if throughput_mbps >= requirement.min_throughput_mbps else 0.0
    score = min(v for v in (latency, loss, throughput) if v is not None)
    return QoOScore(
        score=round(score, 1),
        latency=round(latency, 1),
        loss=round(loss, 1) if loss is not None else None,
        throughput=throughput,
    )


def run_qoo(row: dict[str, Any], requirement: Requirement = INTERACTIVE) -> QoOScore | None:
    """Score one LIVE comparison run for calls and games."""
    return qoo_score(
        requirement,
        {50: row.get("added_delay_median_ms"), 95: row.get("added_delay_p95_ms")},
        row.get("delay_sensitive_loss_percent"),
    )
