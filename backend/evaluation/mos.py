"""Estimated voice-call quality: Mean Opinion Score (MOS) from the E-model.

An addition to the RFC 10084 Quality of Outcome score (see ``qoo.py``), not a
replacement. QoO says whether the network met a stated requirement; MOS says
how a voice call on that network would probably sound, on the 1-to-5 scale
people know from call-quality ratings.

Method: ITU-T Recommendation G.107, "The E-model: a computational model for
use in transmission planning", with every input other than delay and loss
left at its default value. With those defaults the formula reduces to:

    R      = 93.2 - Id - Ie_eff
    Id     = 0.024 d + 0.11 (d - 177.3) H(d - 177.3)      (d: one-way delay, ms;
                                                          H: 1 if d > 177.3, else 0)
    Ie_eff = Ie + (95 - Ie) * Ppl / (Ppl / BurstR + Bpl)  (Ppl: packet loss, %)
    MOS    = 1 + 0.035 R + 7e-6 R (R - 60) (100 - R)      (R clamped to 0..100)

Codec: G.711 with packet-loss concealment, Ie = 0, Bpl = 25.1 (ITU-T G.113
Appendix I), random loss (BurstR = 1). The simplified Id form is the
approximation widely used in VoIP monitoring (Cole and Rosenbluth, 2001).

This is an **estimate from network measurements**, not a listening test. Our
assumptions, stated next to every score:

* One-way delay ``d`` = half the idle round trip + the 95th-percentile delay
  added by load + a jitter buffer of twice the median jitter. All the added
  delay is put on one direction, because load queues form on one direction
  (the busy one), and the probe measures round trips.
* Loss is the measured call and game packet loss, not each call's own.
* No codec, packetisation or handset delay is added: this scores the network.

Scoring only. The controller never sees this score.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

R_DEFAULT = 93.2
IE_G711 = 0.0
BPL_G711_PLC = 25.1
BURST_RATIO = 1.0
DELAY_KNEE_MS = 177.3
JITTER_BUFFER_FACTOR = 2.0

ASSUMPTIONS = [
    "Estimate from network measurements (ITU-T G.107 E-model), not a listening test.",
    "Voice codec G.711 with packet-loss concealment; random loss.",
    "One-way delay = half the idle round trip + 95th-percentile added delay "
    "+ a jitter buffer of twice the median jitter.",
    "Loss is the measured call and game packet loss on the shared link.",
]


def delay_impairment(one_way_delay_ms: float) -> float:
    d = max(0.0, one_way_delay_ms)
    over = d - DELAY_KNEE_MS
    return 0.024 * d + (0.11 * over if over > 0 else 0.0)


def loss_impairment(loss_percent: float) -> float:
    ppl = min(100.0, max(0.0, loss_percent))
    return IE_G711 + (95.0 - IE_G711) * ppl / (ppl / BURST_RATIO + BPL_G711_PLC)


def mos_from_r(r: float) -> float:
    if r <= 0:
        return 1.0
    if r >= 100:
        return 4.5
    # The cubic dips just under 1 for R below about 6.5; 1 is the scale's floor.
    return max(1.0, 1.0 + 0.035 * r + 7e-6 * r * (r - 60.0) * (100.0 - r))


@dataclass(frozen=True)
class MosScore:
    mos: float
    r_factor: float
    one_way_delay_ms: float
    loss_percent: float


def voice_mos(one_way_delay_ms: float, loss_percent: float) -> MosScore:
    r = R_DEFAULT - delay_impairment(one_way_delay_ms) - loss_impairment(loss_percent)
    return MosScore(
        mos=round(mos_from_r(r), 2),
        r_factor=round(r, 1),
        one_way_delay_ms=round(one_way_delay_ms, 1),
        loss_percent=round(loss_percent, 3),
    )


def run_mos(row: dict[str, Any]) -> MosScore | None:
    """Estimated voice-call MOS for one LIVE comparison run, or ``None``.

    ``None`` when the idle round trip, the 95th-percentile added delay or the
    call and game loss is missing: a missing loss is not scored as zero.
    Missing jitter counts as zero jitter buffer.
    """
    base = row.get("base_rtt_ms")
    added = row.get("added_delay_p95_ms")
    loss = row.get("delay_sensitive_loss_percent")
    if base is None or added is None or loss is None:
        return None
    jitter = row.get("jitter_median_ms") or 0.0
    one_way = base / 2.0 + max(0.0, added) + JITTER_BUFFER_FACTOR * max(0.0, jitter)
    return voice_mos(one_way, loss)
