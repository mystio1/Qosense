"""Check the Round 1 submission's claims against the prototype as it is now.

Writes ``docs/ROUND1_CLAIMS_CHECK.md``. The claims and targets are transcribed
from ``references/QoSense_V3_Submission.pdf``. Every verdict on a numeric
target is computed here from the measured result files, and every threshold
in the canonical-values table is read from the code, so the document cannot
drift from either. Re-run after each measurement batch::

    python -m evaluation.report_claims
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.config import Settings
from app.control import capacity, classifier, policy_engine, safety_guard, verification
from app.control.safety_guard import SafetyGuard
from app.runtime import experiment
from evaluation.code_fingerprint import changed_since

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
RESULTS = BACKEND / "evaluation/results"
OUT = ROOT / "docs/ROUND1_CLAIMS_CHECK.md"
SUBMISSION = "references/QoSense_V3_Submission.pdf"

QOS_MODES = (("TRADITIONAL_ADAPTIVE", "Mode 2, rules"), ("CLASSIFIER_ONLY", "Mode 3, Model 1"))
SCENARIOS = {
    "iso_during_call": "disc image during call",
    "bottleneck_drop": "100→20 Mbps drop",
    "three_streams_gaming": "three TVs + game",
}


def _load(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _median(live: dict[str, Any], scenario: str, mode: str, key: str) -> float | None:
    cell = live["summary"][scenario][mode].get(key)
    return None if cell is None else cell["median"]


def _worst(live: dict[str, Any], scenario: str, mode: str, key: str) -> float | None:
    cell = live["summary"][scenario][mode].get(key)
    return None if cell is None else cell["max"]


def _fmt(value: float | None, unit: str = "", digits: int = 1) -> str:
    return "not measured" if value is None else f"{value:.{digits}f}{unit}"


# -- numeric targets ----------------------------------------------------------


def _per_scenario_target(
    live: dict[str, Any],
    *,
    key: str,
    limit: float,
    unit: str,
    digits: int,
    scenarios: tuple[str, ...] = tuple(SCENARIOS),
    use_worst: bool = False,
    lower_is_better: bool = True,
) -> tuple[list[str], list[str]]:
    """Per QoS mode: one value per scenario, and a verdict across them."""
    cells: list[str] = []
    verdicts: list[str] = []
    for mode, _ in QOS_MODES:
        values = {
            s: (_worst if use_worst else _median)(live, s, mode, key) for s in scenarios
        }
        cells.append(
            "<br>".join(f"{SCENARIOS[s]}: {_fmt(v, unit, digits)}" for s, v in values.items())
        )
        measured = {s: v for s, v in values.items() if v is not None}
        if not measured:
            verdicts.append("**Not measured yet**")
            continue
        met = [
            s for s, v in measured.items() if (v <= limit if lower_is_better else v >= limit)
        ]
        if len(met) == len(scenarios):
            verdicts.append("**Met**")
        elif not met:
            verdicts.append("**Not met**")
        else:
            missed = ", ".join(SCENARIOS[s] for s in measured if s not in met)
            verdicts.append(f"**Met in {len(met)} of {len(scenarios)}**; not in {missed}")
        if len(measured) < len(scenarios):
            verdicts[-1] += " (some scenarios not measured)"
    return cells, verdicts


def targets_section(live: dict[str, Any]) -> list[str]:
    out = [
        "## Targets the submission set",
        "",
        "The submission listed these as *targets, not results*. Values below are LIVE medians "
        "across repeats from `docs/RESULTS.md` (the stall row uses the worst run). Each "
        "verdict is computed, not judged.",
        "",
        "| Target | How it is measured here | "
        + " | ".join(label for _, label in QOS_MODES)
        + " |",
        "|---|---|" + "---|" * len(QOS_MODES),
    ]

    def row(target: str, how: str, cells: list[str], verdicts: list[str]) -> None:
        out.append(
            f"| {target} | {how} | "
            + " | ".join(f"{v}<br>{c}" for c, v in zip(cells, verdicts, strict=True))
            + " |"
        )

    row(
        "≤ 30 ms extra call delay under load",
        "Round-trip probe delay above idle, 95th percentile. The probe is unclassified "
        "traffic, so this is not the call's own delay; there is no per-flow delay "
        "measurement. In the drop scenario the percentile includes the seconds before the "
        "controller detects the drop.",
        *_per_scenario_target(live, key="added_delay_p95_ms", limit=30.0, unit=" ms", digits=1),
    )
    row(
        "≤ 10 ms jitter",
        "Probe round-trip variation, median",
        *_per_scenario_target(live, key="jitter_median_ms", limit=10.0, unit=" ms", digits=2),
    )
    row(
        "< 1% lost call packets",
        "Call and game packets lost, counted by the receiving generator (download flows)",
        *_per_scenario_target(
            live, key="delay_sensitive_loss_percent", limit=1.0, unit="%", digits=2
        ),
    )
    row(
        "0 s download stalled",
        "Seconds a running bulk transfer delivered under 0.1 Mbps, worst run",
        *_per_scenario_target(
            live,
            key="bulk_stalled_seconds",
            limit=0.0,
            unit=" s",
            digits=0,
            scenarios=("iso_during_call", "bottleneck_drop"),
            use_worst=True,
        ),
    )
    row(
        "≥ 0.9 fair share across 3 TVs",
        "Jain's index over each stream's delivered ÷ planned rate, while all three run",
        *_per_scenario_target(
            live,
            key="stream_fairness_jain",
            limit=0.9,
            unit="",
            digits=3,
            scenarios=("three_streams_gaming",),
            lower_is_better=False,
        ),
    )
    row(
        "≤ 5 s re-adapt after speed drop",
        "Seconds from the drop until probe delay stays under 10 ms for 5 s",
        *_per_scenario_target(
            live,
            key="recovery_seconds_after_drop",
            limit=5.0,
            unit=" s",
            digits=1,
            scenarios=("bottleneck_drop",),
        ),
    )
    out.append("")
    return out


def classifier_and_cost_section(
    model1: dict[str, Any] | None, sim: dict[str, Any] | None, cpu: dict[str, Any] | None
) -> list[str]:
    out = [
        "| Target | Measured | Verdict |",
        "|---|---|---|",
    ]
    live = (model1 or {}).get("live_eval_generators_v2")
    sim_acc: dict[str, float] = {}
    if sim:
        for mode in ("TRADITIONAL_ADAPTIVE", "CLASSIFIER_ONLY"):
            cell = sim["groups"]["households"]["by_mode"][mode].get("classification_accuracy")
            if cell:
                sim_acc[mode] = cell["median"]
    if live and len(sim_acc) == 2:
        model_f1 = live["model"]["top1"]["macro_f1"]
        rules_f1 = live["deterministic_rules"]["macro_f1"]
        better = (
            model_f1 > rules_f1
            and sim_acc["CLASSIFIER_ONLY"] > sim_acc["TRADITIONAL_ADAPTIVE"]
        )
        out.append(
            "| AI > rules classifier on unseen runs | Real laboratory traffic never used for "
            f"training ({live['dataset']['windows']} windows, {live['dataset']['runs']} runs): "
            f"macro-F1 {model_f1:.3f} Model 1 against {rules_f1:.3f} rules. Simulated "
            "households from unseen seeds: accuracy "
            f"{sim_acc['CLASSIFIER_ONLY'] * 100:.1f}% against "
            f"{sim_acc['TRADITIONAL_ADAPTIVE'] * 100:.1f}% | "
            + ("**Met**" if better else "**Not met**")
            + " |"
        )
    else:
        out.append("| AI > rules classifier on unseen runs | — | **Not measured** |")
    if cpu:
        parts = []
        for run in cpu["runs"]:
            comp = run["components"]
            parts.append(
                f"{dict(QOS_MODES).get(run['mode'], run['mode'])}: "
                f"{run['controller_cpu_percent_of_one_core']:.2f}% of one core, "
                f"{comp['classify_window']['median_us']:.0f} µs per classification, "
                f"{comp['policy_evaluate']['median_us']:.0f} µs per decision"
            )
        out.append(
            "| Measured CPU + AI decision time | "
            + "; ".join(parts)
            + " (development laptop, not router hardware) | **Met** (measured) |"
        )
    out.append("")
    return out


def protocol_section(live: dict[str, Any], sim: dict[str, Any] | None) -> list[str]:
    repeats = live.get("repeats_requested")
    sim_runs = f"simulation: {len(sim['runs'])} paired runs" if sim else "no simulation runs"
    seeds: dict[str, set[tuple[str, int]]] = {}
    for run in live["runs"]:
        seeds.setdefault(run["mode"], set()).add((run["scenario_id"], run["seed"]))
    shared = len({frozenset(v) for v in seeds.values()}) == 1
    return [
        "### The test protocol the submission described",
        "",
        "| Promised | Now | Verdict |",
        "|---|---|---|",
        f"| 10 runs per mode | {repeats} repeats per scenario and mode in the laboratory "
        f"({sim_runs}) | "
        + ("**Met**" if repeats and repeats >= 10 else "**Not met** (Round 2 item P0-12)")
        + " |",
        "| Same seeds | Every mode ran the same scenario and seed list | "
        + ("**Met**" if shared else "**Not met**")
        + " |",
        "| Held-out runs with new speeds, delays and random ports | Simulation: randomised "
        "households from seeds never used in training. Laboratory: the three named scenarios "
        "only. Ports are not a classifier input, so randomising them would not change a "
        "decision | **Partly met** |",
        "| Median + 95% range | Median with the minimum–maximum across repeats; too few "
        "repeats for a 95% interval | **Partly met** |",
        "",
    ]


# -- behaviour and architecture claims ---------------------------------------

# (claim as written, status, what the prototype does, where to check)
CLAIMS: list[tuple[str, str, str, str]] = [
    (
        "Observe traffic: size, timing, direction and rate of each flow (M1, eBPF, no payload)",
        "Changed",
        "Kernel traffic-control counters and a round-trip probe, not eBPF. Packet sizes come "
        "from per-flow byte and packet counters. No payload is read.",
        "`lab/agent/measurement.py`, `app/control/observer.py`",
    ),
    (
        "The AI sees packet sizes, timing, direction, rate and duration of each flow",
        "Partly",
        "Twelve features per observation window: packet-size statistics, inter-arrival "
        "statistics, rates, burst count, active-time ratio, direction and protocol. There is "
        "no whole-flow duration feature.",
        "`app/models/window_features.py`",
    ),
    (
        "Predict traffic type (call, game, video, bulk, web) plus confidence, with LightGBM",
        "Implemented",
        "Model 1, LightGBM multiclass over five broad classes plus `UNKNOWN`, with the class "
        "probability as its confidence. Temperature calibration was tested and did not "
        "improve the probabilities, so they are used as the model gives them; their "
        "calibration error is reported.",
        "`docs/MODEL_1_REPORT.md`",
    ),
    (
        "If unsure: safe best-effort class; the case is logged and can be corrected",
        "Implemented",
        "Below the confidence threshold the decision is `UNKNOWN`, which the data path treats "
        "as the default best-effort class, and the decision is logged as a safe fallback. "
        "A user can correct a flow's class from the dashboard; corrections are "
        "recorded and override the classifier for that flow.",
        "`app/control/classifier.py`, `POST /experiments/{id}/flows/{flow_id}/correction`",
    ),
    (
        "Shows which features mattered",
        "Implemented",
        "Feature importance (share of gain) is published with the model report.",
        "`docs/MODEL_1_REPORT.md`",
    ),
    (
        "Estimate usable speed from live speed and delay trend",
        "Implemented",
        "Deterministic estimator from delivered rate and probe delay, with backoff and "
        "bounded upward probing. It never reads the emulated link's configured rate.",
        "`app/control/capacity.py`",
    ),
    (
        "Decide bandwidth with fixed rules: shares, download floor, small safe steps",
        "Implemented",
        "Named candidate profiles with priority floors, a bulk minimum and bounded increases. "
        "Decreases apply at once: tightening toward a lower capacity is the safe direction.",
        "`app/control/policy_engine.py`, `app/control/safety_guard.py`",
    ),
    (
        "Apply with Linux: class mark → HTB → FQ-CoDel; download via IFB",
        "Changed",
        "HTB classes with FQ-CoDel queues in both directions, download through IFB, as "
        "described. Flows reach their class through per-flow `tc` filters chosen from the "
        "controller's classification, not through packet or connection marks.",
        "`lab/agent/enforcement.py`",
    ),
    (
        "Check results (delay, jitter, loss, download speed, fairness): keep or roll back",
        "Partly",
        "Every change is verified by reading the kernel state back, then judged on added "
        "delay, packet loss and bulk goodput, and rolled back if worse. Jitter and fairness "
        "are measured and reported but are not part of the keep-or-roll-back rule.",
        "`app/control/verification.py`",
    ),
    (
        "Safe fallback: model or controller fails → known-safe setup",
        "Implemented",
        "Model unavailable or unsure: the rules or the default class. Controller silent for "
        "longer than the watchdog timeout: the laboratory agent installs a one-class "
        "known-safe profile and verifies it. Measured with a real process kill.",
        "`lab/agent/watchdog.py`, `docs/RESULTS.md` (fault injection)",
    ),
    (
        "Temporary priority (\"my work call, 60 min\") that expires on its own",
        "Implemented",
        "Intent leases with server-side expiry, capped so an intent cannot take the whole "
        "link while other delay-sensitive traffic is active.",
        "`app/control/intent.py`",
    ),
    (
        "Downloads always keep a minimum share",
        "Implemented",
        "The Safety Guard refuses any proposal that leaves active bulk traffic below its "
        "minimum service floor.",
        "`app/control/safety_guard.py`",
    ),
    (
        "Small, limited changes; no flip-flopping",
        "Implemented",
        "Hold time between changes, a limit on increases per step, a material-change "
        "threshold, and classification hysteresis.",
        "`app/runtime/experiment.py`, `app/control/safety_guard.py`",
    ),
    (
        "Only the classifier differs between Mode 2 and Mode 3",
        "Implemented",
        "Both modes run the same observer, estimator, policy engine, Safety Guard, enforcer "
        "and verifier; only the classifier is swapped.",
        "`app/runtime/experiment.py`",
    ),
    (
        "Dashboard + decision trace: live delay, jitter, loss, why each choice was made",
        "Implemented",
        "React dashboard over REST and WebSocket; every event carries its data mode.",
        "`frontend/`",
    ),
    (
        "Experiment runner + logs; one command per scenario: `./demo.sh iso_during_call`; "
        "auto report",
        "Implemented",
        "`./demo.sh <scenario>` runs Modes 1, 2 and 3 on the laboratory and prints measured "
        "medians; the full comparison and its report are generated from result files.",
        "`demo.sh`, `backend/evaluation/`",
    ),
    (
        "Round 1 plan: working lab, rule baseline, LightGBM, real Linux enforcement, "
        "before/after report, dashboard",
        "Implemented",
        "All six are in place.",
        "`docs/IMPLEMENTATION_STATUS.md`",
    ),
    (
        "Prototype on an Ubuntu VM, isolated lab, emulated link",
        "Implemented",
        "Ubuntu 24.04 under the Windows Subsystem for Linux version 2 (a lightweight virtual "
        "machine), network namespaces, `netem` link.",
        "`lab/README.md`",
    ),
    (
        "Links: GitHub and live demo \"to be added\"",
        "Partly",
        "A private team repository exists. No public demo yet: deployment waits until the "
        "project is complete.",
        "`PROJECT_STATUS.md`",
    ),
]


def claims_section() -> list[str]:
    out = [
        "## What the submission said the system does",
        "",
        "Status: **Implemented** as described; **Changed**: delivered differently from the "
        "description; **Partly**: some of it; **Not built**.",
        "",
        "| Claim in the submission | Status | What the prototype does | Where |",
        "|---|---|---|---|",
    ]
    for claim, status, now, where in CLAIMS:
        out.append(f"| {claim} | **{status}** | {now} | {where} |")
    out.append("")
    return out


# -- canonical values ---------------------------------------------------------


def _watchdog_timeout() -> str:
    source = (ROOT / "lab/agent/watchdog.py").read_text(encoding="utf-8")
    match = re.search(r"^DEFAULT_TIMEOUT_SECONDS = ([\d.]+)", source, re.MULTILINE)
    return f"{float(match.group(1)):g} s" if match else "unknown"


def canonical_section() -> list[str]:
    settings = Settings()
    checks = sorted(name for name in dir(SafetyGuard) if name.startswith("_check_"))
    rows = [
        ("Safety Guard checks", f"{len(checks)} named checks", "`app/control/safety_guard.py`"),
        ("Largest single-class increase per change",
         f"{settings.max_policy_rate_step_percent:g}% of the usable rate; decreases unlimited",
         "`Settings.max_policy_rate_step_percent`"),
        ("Largest rise of the total shaped rate per change",
         f"{policy_engine.MAX_TOTAL_RISE_FRACTION:.0%}",
         "`policy_engine.MAX_TOTAL_RISE_FRACTION`"),
        ("Hold time between policy changes",
         f"{settings.policy_min_hold_seconds:g} s (tightening exempt)",
         "`Settings.policy_min_hold_seconds`"),
        ("Cooldown", f"{settings.policy_cooldown_seconds:g} s",
         "`Settings.policy_cooldown_seconds`"),
        ("Bulk minimum service",
         f"{settings.bulk_minimum_floor_mbps:g} Mbps ceiling floor (Safety Guard); bulk "
         f"guarantee up to {policy_engine.BULK_MINIMUM_SHARE:.0%} of the floor budget",
         "`Settings.bulk_minimum_floor_mbps`, `policy_engine.BULK_MINIMUM_SHARE`"),
        ("Added-delay target", f"{settings.added_delay_target_ms:g} ms",
         "`Settings.added_delay_target_ms`"),
        ("Measurement freshness limit", f"{safety_guard.MAX_MEASUREMENT_AGE_SECONDS:g} s",
         "`safety_guard.MAX_MEASUREMENT_AGE_SECONDS`"),
        ("Verification window", f"{settings.verification_window_seconds:g} s",
         "`Settings.verification_window_seconds`"),
        ("Roll back when",
         f"added delay worse by > {verification.MAX_ADDED_DELAY_REGRESSION_MS:g} ms, loss worse "
         f"by > {verification.MAX_LOSS_REGRESSION_PERCENT:g} percentage points, or bulk "
         f"goodput below {verification.MIN_BULK_GOODPUT_RETENTION:.0%} of before",
         "`app/control/verification.py`"),
        ("Model 1 confidence threshold", f"{classifier.MODEL_CONFIDENCE_THRESHOLD:g}",
         "`classifier.MODEL_CONFIDENCE_THRESHOLD`"),
        ("Class hysteresis", f"{experiment.CLASS_HOLD_WINDOWS} windows",
         "`experiment.CLASS_HOLD_WINDOWS`"),
        ("Longest priority lease", f"{settings.max_intent_duration_seconds / 60:g} min",
         "`Settings.max_intent_duration_seconds`"),
        ("Intent share cap while others need priority",
         f"{policy_engine.INTENT_MAX_BUDGET_SHARE:.0%} of the floor budget",
         "`policy_engine.INTENT_MAX_BUDGET_SHARE`"),
        ("Capacity saturation evidence",
         f"added delay ≥ {capacity.SATURATION_ADDED_DELAY_MS:g} ms",
         "`capacity.SATURATION_ADDED_DELAY_MS`"),
        ("Watchdog heartbeat timeout", _watchdog_timeout(), "`lab/agent/watchdog.py`"),
    ]
    out = [
        "## Canonical values (read from the code)",
        "",
        "When the submission, a slide or a document gives a different number, these are the "
        "values the prototype runs with. This table is generated from the code each time.",
        "",
        "| Setting | Value | Source |",
        "|---|---|---|",
    ]
    out += [f"| {a} | {b} | {c} |" for a, b, c in rows]
    out += [
        "",
        "### Values quoted elsewhere that do not match",
        "",
        "The Round 2 Technical Recommendation (Rev. 2, risk R10) quotes these from a Round 1 "
        f"poster. Only eBPF appears in `{SUBMISSION}`, the version in this repository; the "
        "others do not. If the poster actually submitted differs from that file, compare it "
        "with this list.",
        "",
        "| Quoted | Now |",
        "|---|---|",
        "| eBPF observation | Not built: kernel `tc` counters and a probe |",
        "| Benchmarked against plain CAKE and cake-autorate | Not built: CAKE is not "
        "available on the laboratory kernel. Round 2 item, on a native VM |",
        f"| 7 checks | {len(checks)} named Safety Guard checks |",
        f"| Step ≤ 10% | Increases ≤ {settings.max_policy_rate_step_percent:g}% per class, "
        f"total rise ≤ {policy_engine.MAX_TOTAL_RISE_FRACTION:.0%}; decreases unlimited |",
        f"| Hold ≥ 5 s | {settings.policy_min_hold_seconds:g} s |",
        f"| Download ≥ 10% | Bulk floor {settings.bulk_minimum_floor_mbps:g} Mbps; bulk "
        f"guarantee up to {policy_engine.BULK_MINIMUM_SHARE:.0%} of the floor budget |",
        f"| Watchdog 2 s | {_watchdog_timeout()} |",
        "",
    ]
    return out


def main() -> None:
    live_path = RESULTS / "mode_comparison_live.json"
    live = _load(live_path)
    if live is None:
        raise SystemExit("No LIVE results yet: run evaluation.compare_live first.")
    model1 = _load(BACKEND / "ml/reports/model1_evaluation.json")
    sim = _load(RESULTS / "mode_comparison_sim.json")
    cpu = _load(RESULTS / "cpu_overhead.json")

    recorded = live.get("controller_code")
    changed = changed_since(recorded) if recorded else None
    warning = []
    if changed is None or changed:
        warning = [
            "> **The LIVE results used below were measured on different controller code"
            + (f" (changed since: {', '.join(f'`{c}`' for c in changed)})" if changed else "")
            + ".** Re-run `evaluation.compare_live` and this script before relying on the "
            "verdicts.",
            "",
        ]

    lines = [
        "# Round 1 submission against the prototype",
        "",
        "Generated by `backend/evaluation/report_claims.py`. Do not edit by hand. Claims are "
        f"transcribed from `{SUBMISSION}`; numeric verdicts are computed from "
        f"`backend/evaluation/results/` (LIVE results generated {live['generated_at']}); "
        "thresholds are read from the code.",
        "",
        "All laboratory results come from an isolated Linux testbed with an emulated "
        "broadband link, not from a real Internet service provider connection.",
        "",
        *warning,
        *targets_section(live),
        *classifier_and_cost_section(model1, sim, cpu),
        *protocol_section(live, sim),
        *claims_section(),
        *canonical_section(),
    ]
    OUT.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
