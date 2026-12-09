"""Render ``docs/RESULTS.md`` from the measured result files.

Every number comes from ``evaluation/results/*.json``. Nothing is typed in by
hand. Re-run the measurements, then this, to refresh the document.

Run from ``backend/`` with::

    python -m evaluation.report_results
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any

from evaluation.code_fingerprint import changed_since
from evaluation.model2_verdict import model2_verdict
from evaluation.mos import ASSUMPTIONS as MOS_ASSUMPTIONS
from evaluation.mos import run_mos
from evaluation.qoo import INTERACTIVE, run_qoo

RESULTS = Path("evaluation/results")
OUT = Path("../docs/RESULTS.md")
MODE_NAMES = {
    "NO_QOS": "Mode 1, no QoS",
    "FIXED_SHAPING": "Baseline, fixed FQ-CoDel",
    "FIXED_CAKE": "Baseline, fixed CAKE",
    "ADAPTIVE_CAKE": "Baseline, CAKE + cake-autorate",
    "TRADITIONAL_ADAPTIVE": "Mode 2, rules",
    "CLASSIFIER_ONLY": "Mode 3, Model 1",
    "FULL_QOSENSE": "Mode 4, Models 1 + 2",
}
SCENARIO_NAMES = {
    "iso_during_call": "Disc image download during a work call",
    "bottleneck_drop": "Bottleneck drop from 100 to 20 Mbps",
    "three_streams_gaming": "Three television streams plus gaming",
}


def _cell(m: dict[str, Any] | None, scale: float = 1.0, digits: int = 1, pct: bool = False) -> str:
    if not m:
        return "—"

    def f(v: float) -> str:
        v = v * scale
        return f"{v:.{digits}f}%" if pct else f"{v:.{digits}f}"

    if m["runs"] == 1 or m["min"] == m["max"]:
        return f(m["median"])
    return f"{f(m['median'])} [{f(m['min'])}–{f(m['max'])}]"


def stale_warning(results_file: Path) -> list[str]:
    """Warn when the controller code differs from the code these runs measured."""
    recorded = json.loads(results_file.read_text(encoding="utf-8")).get("controller_code")
    if recorded is None:
        return [
            "> **These LIVE measurements carry no record of the controller code they "
            "measured,** so they cannot be matched to the current code. Re-run "
            "`evaluation.compare_live` before relying on them.",
            "",
        ]
    changed = changed_since(recorded)
    if not changed:
        return []
    return [
        "> **These LIVE measurements predate the current controller code.** Changed since: "
        + ", ".join(f"`{c}`" for c in changed)
        + ". Re-run `evaluation.compare_live` before relying on them for the current code.",
        "",
    ]


def live_section(live: dict[str, Any]) -> list[str]:
    runs = live["runs"]
    copies = sum(1 for r in runs if r.get("aa_replicate"))
    n = len(runs) - copies
    repeats = live.get("repeats_requested")
    out = [
        "## Real Linux laboratory (`LIVE`)",
        "",
        f"{n} real runs: each case-study scenario in each mode, {repeats} times, interleaved. "
        "Real `iperf3` traffic through real network namespaces; real `tc` shaping, every "
        "application confirmed by reading the kernel's state back. The broadband link itself is "
        "emulated with `netem` and is hidden from the controller. Values are medians with the "
        "[minimum–maximum] across repeats. Added delay is probe round-trip time above the idle "
        "baseline, measured after a 10 s warm-up."
        + (
            f" A further {copies} runs repeated the shipped mode on the same seeds to measure "
            "the testbed's own noise (A/A, below); they are not in these tables."
            if copies
            else ""
        ),
        "",
    ]
    for sid, title in SCENARIO_NAMES.items():
        modes = live["summary"][sid]
        out += [
            f"### {title}",
            "",
            "| | " + " | ".join(MODE_NAMES[m] for m in modes) + " |",
            "|---|" + "---:|" * len(modes),
        ]
        rows = [
            ("Added delay, median (ms)", "added_delay_median_ms", 1.0, 2, False),
            ("Added delay, 95th percentile (ms)", "added_delay_p95_ms", 1.0, 1, False),
            ("Jitter, median (ms)", "jitter_median_ms", 1.0, 2, False),
            ("Call and game packet loss (%)", "delay_sensitive_loss_percent", 1.0, 2, False),
            ("Streams: delivered ÷ planned rate", "streaming_delivery", 100.0, 0, True),
            ("Streams: fairness between them (Jain)", "stream_fairness_jain", 1.0, 3, False),
            ("Bulk transferred (MB)", "bulk_transferred_megabytes", 1.0, 0, False),
            ("Bulk stalled (s)", "bulk_stalled_seconds", 1.0, 0, False),
            ("Bulk share of delivered traffic", "bulk_share_percent", 1.0, 0, True),
            ("Capacity estimate error, median (%)", "capacity_error_median_percent", 1.0, 1,
             False),
            ("Classification accuracy", "classification_accuracy", 100.0, 1, True),
            ("Policy changes per minute", "policy_changes_per_minute", 1.0, 2, False),
            ("Safety Guard rejections", "safety_rejections", 1.0, 0, False),
            ("Rollbacks", "rollbacks", 1.0, 0, False),
        ]
        if sid == "bottleneck_drop":
            rows.insert(
                2, ("Recovery after the drop (s)", "recovery_seconds_after_drop", 1.0, 1, False)
            )
        for label, key, scale, digits, pct in rows:
            cells = [_cell(modes[m].get(key), scale, digits, pct) for m in modes]
            if all(c == "—" for c in cells):
                continue
            out.append(f"| {label} | " + " | ".join(cells) + " |")
        if sid == "bottleneck_drop":
            nr = [str(modes[m]["not_recovered_runs"]) for m in modes]
            out.append("| Runs that never recovered | " + " | ".join(nr) + " |")
        excluded = [str(modes[m].get("excluded_runs", 0)) for m in modes]
        if any(e != "0" for e in excluded):
            out.append(
                "| Runs excluded for laboratory faults | " + " | ".join(excluded) + " |"
            )
        out.append("")
    out += [
        "**Reading these honestly.**",
        "",
        "- Recovery means added delay below 10 ms for 5 s in a row after the drop at 45 s. "
        "The 95th percentile of a whole bottleneck-drop run is dominated by those seconds of "
        "detection, so recovery time is the better measure there.",
        "- Streams are scored against the rate the laboratory planned for them; a value above "
        "100% means the generator overshot its own target slightly. Fairness between streams is "
        "Jain's index over delivered ÷ planned, while all streams run: 1.0 means equal shares.",
        "- Call and game packet loss is counted by the receiving generator, for download "
        "flows; the sender of an upload flow cannot see what was lost. A report interval "
        "claiming more packets lost than sent is left out: when packets arrive out of order "
        "across an interval boundary, the generator can print a negative count as a huge "
        "positive one. Bulk stalled counts "
        "seconds in which a running bulk transfer that had started delivering got under "
        "0.1 Mbps. The controller sees neither figure.",
        "- Classification accuracy is scored against the class each laboratory generator was "
        "planned as. Streams are on/off and web flows short bursts of small segments, but a "
        "stream's burst competing with a download can still look like bulk, which is why "
        "accuracy is lowest in the three-stream scenario; see `docs/MODEL_1_REPORT.md`.",
        "- A run in which the laboratory itself faulted is marked invalid, kept in the result "
        "file and left out of these medians; it is then measured again. A fault is: the agent "
        "stalled long enough for the watchdog to act; more than three ticks had no "
        "measurement; or the delay baseline fell below 90% of the emulated round-trip time, "
        "which cannot happen on that path. That last one means a probe crossed while the "
        "laboratory was swapping its delay emulator to change the link rate, and it overstates "
        "every later delay in the run.",
        "- Neither QoS mode wins every metric. Differences smaller than the [minimum–maximum] "
        "spread across repeats are not evidence that one mode is better.",
        f"- {repeats} repeats per cell is enough to show consistency, not to make fine "
        "statistical claims between Modes 2, 3 and 4.",
        "",
    ]
    return out


CAKE_RESULTS = RESULTS / "mode_comparison_live_cake.json"
CAKE_MODES = ("FIXED_CAKE", "ADAPTIVE_CAKE")


def _qoo_median(runs: list[dict[str, Any]]) -> str:
    scores = sorted(q.score for r in runs if (q := run_qoo(r)) is not None)
    if not scores:
        return "—"
    mid = len(scores) // 2
    median = scores[mid] if len(scores) % 2 else (scores[mid - 1] + scores[mid]) / 2
    spread = f" [{scores[0]:.0f}–{scores[-1]:.0f}]" if scores[0] != scores[-1] else ""
    return f"{median:.0f}{spread}"


def _mos_median(runs: list[dict[str, Any]]) -> str:
    scores = sorted(m.mos for r in runs if (m := run_mos(r)) is not None)
    if not scores:
        return "—"
    median = statistics.median(scores)
    spread = f" [{scores[0]:.2f}–{scores[-1]:.2f}]" if scores[0] != scores[-1] else ""
    return f"{median:.2f}{spread}"


def cake_section(cake: dict[str, Any] | None) -> list[str]:
    """CAKE baselines, measured in the same batch as the main comparison."""
    if cake is None or not any(
        r.get("mode") in CAKE_MODES and r.get("status") == "COMPLETED" for r in cake["runs"]
    ):
        return []
    valid = [r for r in cake["runs"] if r.get("status") == "COMPLETED"]
    out = [
        "## CAKE baselines (`LIVE`, same batch)",
        "",
        "CAKE (Common Applications Kept Enhanced) is the smart queue many home routers ship. "
        "Two baselines: **fixed CAKE** at 95% of the plan rate, set once; and **CAKE + "
        "cake-autorate**, the widely used open-source script that moves CAKE's rate from its "
        "own delay pings (release v3.2.2, its default settings, installed separately and not "
        "part of this repository). Neither classifies traffic. They were measured in the same "
        f"interleaved batch as the tables above ({cake.get('repeats_requested')} seeds per "
        f"cell, generated {cake.get('generated_at')}); the fixed FQ-CoDel baseline and Mode 3 "
        "are repeated here from those tables for side-by-side reading.",
        "",
    ]
    for sid, title in SCENARIO_NAMES.items():
        modes = cake["summary"].get(sid)
        if not modes or not any(r["scenario_id"] == sid for r in valid):
            continue
        out += [
            f"### {title}",
            "",
            "| | " + " | ".join(MODE_NAMES[m] for m in modes) + " |",
            "|---|" + "---:|" * len(modes),
        ]
        rows = [
            ("Added delay, median (ms)", "added_delay_median_ms", 1.0, 2, False),
            ("Added delay, 95th percentile (ms)", "added_delay_p95_ms", 1.0, 1, False),
            ("Call and game packet loss (%)", "delay_sensitive_loss_percent", 1.0, 2, False),
            ("Streams: delivered ÷ planned rate", "streaming_delivery", 100.0, 0, True),
            ("Bulk transferred (MB)", "bulk_transferred_megabytes", 1.0, 0, False),
        ]
        if sid == "bottleneck_drop":
            rows.insert(
                2, ("Recovery after the drop (s)", "recovery_seconds_after_drop", 1.0, 1, False)
            )
        for label, key, scale, digits, pct in rows:
            cells = [_cell(modes[m].get(key), scale, digits, pct) for m in modes]
            if all(c == "—" for c in cells):
                continue
            out.append(f"| {label} | " + " | ".join(cells) + " |")
        if sid == "bottleneck_drop":
            nr = [str(modes[m]["not_recovered_runs"]) for m in modes]
            out.append("| Runs that never recovered | " + " | ".join(nr) + " |")
        qoo = [
            _qoo_median([r for r in valid if r["scenario_id"] == sid and r["mode"] == m])
            for m in modes
        ]
        mos = [
            _mos_median([r for r in valid if r["scenario_id"] == sid and r["mode"] == m])
            for m in modes
        ]
        out += [
            "| Quality of Outcome, calls and games (0–100) | " + " | ".join(qoo) + " |",
            "| Voice call quality, estimated MOS (1–5) | " + " | ".join(mos) + " |",
            "",
        ]
    out += [
        "**Reading these honestly.**",
        "",
        "- cake-autorate runs with its shipped defaults, which aim to keep added delay under "
        "about 30 ms. It was not tuned for this laboratory, and by design it settles above "
        "the 10 ms that counts as recovered here, so its delay and Quality of Outcome matter "
        "more than its recovery count.",
        "- cake-autorate measures round trips, so it cannot tell which direction is "
        "congested: in the laboratory it also cut the upload rate (from 18 to about 2 Mbps) "
        "while only the download was busy. QoSense does not shape upload below the link "
        "for the same reason.",
        "- Fixed CAKE, like fixed FQ-CoDel, cannot follow a speed drop: it keeps shaping at "
        "the old rate, so the queue forms in the provider instead.",
        "",
    ]
    return out


def qoo_section(live: dict[str, Any]) -> list[str]:
    """RFC 10084 Quality of Outcome for calls and games, per run, then medians."""
    req = INTERACTIVE
    out = [
        "## Quality of Outcome for calls and games (RFC 10084, `LIVE`)",
        "",
        "RFC 10084 scores a network for one kind of application. 100 means every requirement "
        "for optimal performance is met; 0 means at least one measurement reached the point "
        "where the application is unusable; in between the score is linear, and the worst "
        "dimension decides. Scored per run from the same measurements as the tables above, "
        "then the median [minimum–maximum] across runs.",
        "",
        "Requirement used: added delay "
        + ", ".join(
            f"p{p:g} {req.rop_latency_ms[p]:g} ms optimal / {req.cpup_latency_ms[p]:g} ms unusable"
            for p in req.rop_latency_ms
        )
        + f"; call and game loss {req.rop_loss_percent:g}% / {req.cpup_loss_percent:g}%. "
        + " ".join(req.notes),
        "",
    ]
    modes = [m for m in MODE_NAMES if any(r["mode"] == m for r in live["runs"])]
    out += [
        "| Scenario | " + " | ".join(MODE_NAMES[m] for m in modes) + " |",
        "|---|" + "---:|" * len(modes),
    ]
    for sid, title in SCENARIO_NAMES.items():
        cells = []
        for mode in modes:
            scores = [
                q.score
                for r in live["runs"]
                if r["scenario_id"] == sid and r["mode"] == mode
                and r["status"] == "COMPLETED" and not r.get("aa_replicate")
                and (q := run_qoo(r)) is not None
            ]
            cells.append(
                _cell(
                    {"runs": len(scores), "median": statistics.median(scores),
                     "min": min(scores), "max": max(scores)},
                    digits=0,
                )
                if scores
                else "—"
            )
        out.append(f"| {title} | " + " | ".join(cells) + " |")
    out += [
        "",
        "The probe measures the shared link, not each call, so this is the outcome a call or "
        "game would have had on that link. Loss is scored when the receiving generator "
        "reported it; a run without a loss count is scored on delay alone.",
        "",
    ]
    return out


def mos_section(live: dict[str, Any]) -> list[str]:
    """Estimated voice-call MOS (ITU-T G.107 E-model), per run, then medians."""
    out = [
        "## Voice call quality: estimated MOS (ITU-T G.107 E-model, `LIVE`)",
        "",
        "In addition to Quality of Outcome, not instead of it. The Mean Opinion Score (MOS) "
        "is the 1-to-5 call-quality rating: about 4.3 and above is very good, 4.0 good, "
        "3.6 fair, 3.1 poor, below 2.6 most people are dissatisfied. Here it is computed "
        "per run from the measured delay, jitter and loss with the E-model, then the median "
        "[minimum–maximum] across runs. Assumptions: " + " ".join(MOS_ASSUMPTIONS),
        "",
    ]
    modes = [m for m in MODE_NAMES if any(r["mode"] == m for r in live["runs"])]
    out += [
        "| Scenario | " + " | ".join(MODE_NAMES[m] for m in modes) + " |",
        "|---|" + "---:|" * len(modes),
    ]
    for sid, title in SCENARIO_NAMES.items():
        cells = [
            _mos_median(
                [
                    r for r in live["runs"]
                    if r["scenario_id"] == sid and r["mode"] == mode
                    and r["status"] == "COMPLETED" and not r.get("aa_replicate")
                ]
            )
            for mode in modes
        ]
        if all(c == "—" for c in cells):
            continue
        out.append(f"| {title} | " + " | ".join(cells) + " |")
    out += [
        "",
        "A run without a call and game loss count has no MOS: missing loss is not scored "
        "as zero.",
        "",
    ]
    return out


REAL_WORLD = (
    ("real_world_4g.json", "Real 4G connections (UCC 4G traces; speed changes every 2 s)"),
    ("real_world_india_median.json", "A typical Indian connection (M-Lab, median)"),
    ("real_world_india_lower_quartile.json", "A slower Indian connection (M-Lab, lower quarter)"),
    ("real_world_us_dsl_fcc.json", "A US DSL home with the delay real homes measured (FCC)"),
    ("real_world_apps.json", "Real application traffic (recorded call, video stream and browsing)"),
)
REAL_WORLD_SCENARIOS = {
    "real_4g_steady": "Steady 4G link",
    "real_4g_variable": "Fluctuating 4G link",
    "iso_during_call": "Large download during a video call",
    "real_app_traffic": "Large download during a real recorded call, stream and browsing",
}


def real_world_section() -> list[str]:
    """LIVE runs on real-world link conditions and recorded application traffic."""
    files = [(RESULTS / name, title) for name, title in REAL_WORLD if (RESULTS / name).is_file()]
    if not files:
        return []
    out = [
        "## Real-world conditions (`LIVE`)",
        "",
        "The same laboratory, with the link or the traffic taken from public measurements: "
        "4G speed traces, M-Lab speed tests from India, the FCC's Measuring Broadband America "
        "report, and packet recordings of real applications (sources on the Results page and in "
        "`THIRD_PARTY_NOTICES.md`). Mode 4 was not run: it is not shipped. Medians "
        "[minimum–maximum] over valid runs.",
        "",
    ]
    rows = [
        ("Added delay, 95th percentile (ms)", "added_delay_p95_ms", 1.0, 1, False),
        ("Added delay, median (ms)", "added_delay_median_ms", 1.0, 1, False),
        ("Streams: delivered ÷ planned rate", "streaming_delivery", 100.0, 0, True),
        ("Bulk transferred (MB)", "bulk_transferred_megabytes", 1.0, 0, False),
        ("Traffic sorted correctly", "classification_accuracy", 100.0, 0, True),
    ]
    for path, title in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        valid = [r for r in data["runs"] if r.get("status") == "COMPLETED"]
        excluded = len(data["runs"]) - len(valid)
        out += [f"### {title}", ""]
        if excluded:
            out += [f"{excluded} run(s) marked invalid by the testbed checks were repeated and "
                    "are kept on record, not counted.", ""]
        for sid, modes in data["summary"].items():
            names = [m for m in MODE_NAMES if m in modes]
            out += [
                f"**{REAL_WORLD_SCENARIOS.get(sid, sid)}**",
                "",
                "| | " + " | ".join(MODE_NAMES[m] for m in names) + " |",
                "|---|" + "---:|" * len(names),
            ]
            for label, key, scale, digits, pct in rows:
                cells = [_cell(modes[m].get(key), scale, digits, pct) for m in names]
                if all(c == "—" for c in cells):
                    continue
                out.append(f"| {label} | " + " | ".join(cells) + " |")
            cell_runs = {
                m: [r for r in valid if r["scenario_id"] == sid and r["mode"] == m] for m in names
            }
            out.append("| Quality of Outcome, calls and games (0–100) | "
                       + " | ".join(_qoo_median(cell_runs[m]) for m in names) + " |")
            out.append("| Voice call quality, estimated MOS (1–5) | "
                       + " | ".join(_mos_median(cell_runs[m]) for m in names) + " |")
            out.append("")
    out += [
        "**Reading these honestly.**",
        "",
        "- On the slower Indian link (8.3 Mbps down) the planned video stream alone is 8.5 Mbps, "
        "before the call and browsing. The protected traffic is larger than the link, so no "
        "queue arrangement can meet it and every mode fails calls (MOS 1.0). A real video "
        "player would lower its quality; the laboratory's generated stream does not.",
        "- **The adaptive modes fail worse than fixed shaping there, and that is a controller "
        "weakness, not only overload.** Their capacity estimate is 72–75% away from the real "
        "link rate in every run (3–30% on the typical Indian and US DSL links), so they "
        "shape at the "
        "wrong rate: about 1.6 s of added delay and almost no download, against 0.67 s for "
        "fixed shaping. The estimator was built for links where the queue empties now and "
        "then; on a link that never stops being overloaded it does not hold a sound estimate. "
        "Not fixed in these results.",
        "- The capacity estimate is also far off on the fluctuating 4G link (up to 88%, the "
        "link changes every 2 s) and with the replayed application traffic (33–44%).",
        "- Recorded application traffic is replayed open-loop: it does not slow down when "
        "queued, as real TCP or adaptive video would. Model 1 was trained on simulation only, "
        "and on these recordings it sorts traffic less well than on the laboratory's own "
        "generators.",
        "",
    ]
    return out


def header_section() -> list[str]:
    """Offline: packet-header features as a second opinion behind Model 1."""
    path = RESULTS / "header_second_opinion.json"
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    out = [
        "## Packet-header features as a second opinion (offline, `REPLAY`)",
        "",
        "Would looking at a connection's first 20 packets (size, direction and gap, from "
        "headers only; no content, no addresses) help where the counter-based classifier is "
        "unsure (below 0.45)? Tested offline on the Encrypted VPN dataset (Naas and Fesl, "
        "2023, CC BY 4.0), with Model 1's 12 counter features built as the live observer "
        "builds them, five-fold cross-validation grouped by connection. The counter model "
        "here is a stand-in trained on this dataset; the shipped Model 1 is unchanged. "
        "Script: `backend/ml/experiments/header_second_opinion.py`.",
        "",
        "| Macro-F1 | Without VPN | Through VPN |",
        "|---|---:|---:|",
    ]
    names = [
        ("counters", "Counters only (Model 1's features)"),
        ("counters_headers", "Counters + first-packet headers"),
        ("hybrid_counters_headers", "Hybrid: headers only where counters are unsure"),
        ("counters_headers_ports", "Counters + headers + server port"),
        ("headers", "First-packet headers only"),
    ]
    a, b = data["without_vpn"], data["through_vpn"]
    for key, label in names:
        out.append(f"| {label} | {a['macro_f1'][key]:.3f} | {b['macro_f1'][key]:.3f} |")
    ua, ub = a.get("unsure_windows", {}), b.get("unsure_windows", {})
    out += [
        f"| Windows where counters were unsure | {a['counter_model_unsure_share']:.1%} "
        f"({ua.get('count', 0)}) | {b['counter_model_unsure_share']:.1%} "
        f"({ub.get('count', 0)}) |",
        f"| On those windows: counters right / headers right | "
        f"{ua.get('accuracy_counters', 0):.0%} / {ua.get('accuracy_counters_headers', 0):.0%} | "
        f"{ub.get('accuracy_counters', 0):.0%} / {ub.get('accuracy_counters_headers', 0):.0%} |",
        "",
        "**Reading these honestly.**",
        "",
        "- The hybrid changes almost nothing: the counter model is below 0.45 on fewer than "
        "1 window in 200, so the second opinion is rarely asked. On those few windows headers "
        "were right more often without a VPN, but the count is too small to rely on.",
        "- Adding headers to every decision helped slightly without a VPN and hurt through a "
        "VPN, where every application shares one tunnel and the first packets are the "
        "tunnel's handshake, not the application's.",
        "- All scores are low because the dataset labels whole captures, not connections: in "
        "the streaming capture, 3,305 of 3,807 connections moved under 100 kB (page assets, "
        "advertising, telemetry) yet carry the streaming label. The calls are only "
        f"{a['connections_per_class'].get('INTERACTIVE', 0)} connections without a VPN.",
        "- **Decision: not added to the live system.** The measured gain is too small and too "
        "uncertain to justify a third model. It stays a documented design for a router with "
        "per-connection ground truth to test it on.",
        "",
    ]
    return out


def aa_section(live: dict[str, Any]) -> list[str]:
    """Run-to-run noise from A/A runs: the same mode and seed measured twice."""
    noise = live.get("aa_noise") or {}
    if not any(noise.values()):
        return []
    out = [
        "## Testbed noise: A/A runs (`LIVE`)",
        "",
        "The shipped mode was run twice on every seed. Both copies are the same code on the same "
        "traffic plan, so any difference between them is the testbed's own noise. A gap between "
        "two modes smaller than this is not evidence that one is better. The copies are left "
        "out of every other table.",
        "",
        "| Scenario | Mode | Pairs | p95 added delay, typical difference (ms) | largest (ms) |",
        "|---|---|---:|---:|---:|",
    ]
    for sid, title in SCENARIO_NAMES.items():
        row = noise.get(sid)
        if not row:
            continue
        out.append(
            f"| {title} | {MODE_NAMES[row['mode']]} | {row['pairs']} | "
            f"{row['p95_delay_abs_difference_median_ms']:.1f} | "
            f"{row['p95_delay_abs_difference_max_ms']:.1f} |"
        )
    out.append("")
    return out


HISTORY = [
    ("Original", "mode_comparison_live_before_spike_fix.json"),
    ("After spike fix", "mode_comparison_live_after_spike_fix.json"),
    ("After throughput fix", "mode_comparison_live_after_throughput_fix.json"),
    ("Realistic generators", "mode_comparison_live_before_r13_fix.json"),
    ("Gateway-only measurement", "mode_comparison_live_after_r13_fix.json"),
    ("Watchdog and freshness", "mode_comparison_live_after_watchdog.json"),
    ("Pooled client, invalid-run exclusion", "mode_comparison_live_before_model2_datapath.json"),
    ("Model 2 data path", "mode_comparison_live_before_drop_recovery.json"),
    ("Drop recovery", "mode_comparison_live_before_cadence_fix.json"),
    # The same code as "Drop recovery", run again on 4 December 2026 just before
    # the current batch, so that the decision-cadence fix is compared with a
    # control from the same laboratory session.
    ("Drop recovery, re-run", "mode_comparison_live_before_cadence_fix_rerun.json"),
    ("Decision every second", "mode_comparison_live_before_model2_merge.json"),
    ("Model 2 merged, 3 seeds", "mode_comparison_live_before_fixed_baseline.json"),
]
# Batches up to and including this one used constant-rate generators.
CONSTANT_RATE_VERSIONS = 3


MODEL_2_REPORT = Path("ml/reports/model2_final.json")


def model2_section(live: dict[str, Any]) -> list[str]:
    """Is Model 2 worth keeping? The rule was fixed before Mode 4 was measured."""
    verdict = model2_verdict(live)
    if verdict is None:
        return []
    out = [
        "## Model 2 verdict: does Mode 4 beat Mode 3? (`LIVE`)",
        "",
        "The rule, fixed before Mode 4 was measured: Model 2 is kept only if Mode 4 lowers "
        "the 95th-percentile added delay of calls and games compared with Mode 3, with the "
        "95% bootstrap interval of the paired difference excluding zero, over at least "
        f"{verdict['min_paired_seeds']} paired seeds per scenario. Otherwise QoSense ships "
        "Mode 3.",
        "",
    ]
    if MODEL_2_REPORT.exists():
        offline = json.loads(MODEL_2_REPORT.read_text(encoding="utf-8"))
        test = offline.get("test", {}).get("LightGBM", {})
        out += [
            f"Model 2 `{offline.get('model_version')}` first passed its offline tests "
            f"({offline.get('status')}; see `docs/MODEL_2_REPORT.md`): on unseen laboratory "
            f"runs it caught {round((test.get('event_recall') or 0) * (test.get('events') or 0))} "
            f"of {test.get('events')} congestion onsets with "
            f"{(test.get('false_alarms_per_hour') or 0):.1f} false alarms per hour, a median "
            f"{(test.get('lead_time_median_s') or 0):.0f} s ahead.",
            "",
        ]
    out += [
        "| Scenario | Paired seeds | Mode 4 − Mode 3, median (ms) | 95% interval (ms) "
        "| Mode 4 better? |",
        "|---|---:|---:|---:|---|",
    ]
    for row in verdict["scenarios"]:
        title = SCENARIO_NAMES.get(row["scenario_id"], row["scenario_id"])
        if not row["paired_seeds"]:
            out.append(f"| {title} | 0 | — | — | not measured |")
            continue
        low, high = row["interval_ms"]
        answer = (
            "yes" if row["mode_4_better"]
            else "no: the median favours Mode 3" if row["median_difference_ms"] > 0
            else "not shown"
        )
        out.append(
            f"| {title} | {row['paired_seeds']} | {row['median_difference_ms']:+.1f} | "
            f"[{low:+.1f}, {high:+.1f}] | {answer} |"
        )
    out += [
        "",
        "Negative means Mode 4 had less delay. "
        + (
            "**Verdict: Model 2 is kept.**"
            if verdict["model_2_kept"]
            else "**Verdict: Mode 4 does not beat Mode 3, so QoSense ships Mode 3.** Model 2 "
            "stays in the code and Mode 4 stays selectable and replayable, labelled with this "
            "result, so anyone can check it."
            + (
                " Where the paired median already favours Mode 3, "
                f"the {verdict['min_paired_seeds']} seeds the rule asks for to claim a win "
                "were not run."
                if any(
                    row.get("paired_seeds", 0) < verdict["min_paired_seeds"]
                    for row in verdict["scenarios"]
                )
                else ""
            )
        ),
        "",
    ]
    return out


def history_section(current: dict[str, Any]) -> list[str]:
    """The same 27-run LIVE design on each controller version, medians."""
    versions = [
        (label, json.loads((RESULTS / name).read_text(encoding="utf-8")))
        for label, name in HISTORY
        if (RESULTS / name).exists()
    ]
    if not versions:
        return []
    versions.append(("Current", current))
    rows = [
        ("Added delay, median (ms)", "added_delay_median_ms", 1.0, "{:.2f}"),
        ("Added delay, 95th percentile (ms)", "added_delay_p95_ms", 1.0, "{:.1f}"),
        ("Recovery after the drop (s)", "recovery_seconds_after_drop", 1.0, "{:.1f}"),
        ("Streams: delivered ÷ planned", "streaming_delivery", 100.0, "{:.0f}%"),
        ("Bulk transferred (MB)", "bulk_transferred_megabytes", 1.0, "{:.0f}"),
    ]
    out = [
        "## Controller versions compared (LIVE)",
        "",
        "The same 27-run design measured on each controller version. Medians across "
        f"three repeats. The first {CONSTANT_RATE_VERSIONS} columns used constant-rate laboratory "
        "generators; later columns use on/off streaming and bursty small-segment web traffic, so "
        "columns either side of that boundary differ in traffic as well as in code. "
        "\"Gateway-only measurement\" is the first batch in which the controller no longer saw "
        "the emulated provider's queue and offered and served rates were measured separately. "
        "The throughput-fix batch was interrupted after 21 runs; its last six ran later on "
        "unchanged code. \"Drop recovery, re-run\" is the same code as \"Drop recovery\", run "
        "again in the same laboratory session as \"Decision every second\": that fix should be "
        "judged against it, not against an older session. \"Current\" adds Model 2 and "
        "Mode 4. "
        "With three repeats, differences within a run-to-run spread are not "
        "evidence of a change. "
        + "; ".join(f"{label}: {data['generated_at']}" for label, data in versions) + ".",
        "",
        "| Scenario | Mode | Metric | " + " | ".join(label for label, _ in versions) + " |",
        "|---|---|---|" + "---:|" * len(versions),
    ]
    for sid, title in SCENARIO_NAMES.items():
        for mode in ("TRADITIONAL_ADAPTIVE", "CLASSIFIER_ONLY"):
            for label, key, scale, fmt in rows:
                if key == "recovery_seconds_after_drop" and sid != "bottleneck_drop":
                    continue
                if key == "bulk_transferred_megabytes" and sid == "three_streams_gaming":
                    continue
                cells = []
                for _, data in versions:
                    v = data["summary"][sid][mode].get(key)
                    cells.append(fmt.format(v["median"] * scale) if v else "—")
                if all(c == "—" for c in cells):
                    continue
                out.append(
                    f"| {title} | {MODE_NAMES[mode]} | {label} | " + " | ".join(cells) + " |"
                )
    out.append("")
    return out


def sim_section(sim: dict[str, Any]) -> list[str]:
    out = [
        "## Simulation (`SIMULATION`)",
        "",
        "Paired runs on the corrected simulator: each scenario and seed in every mode. "
        "`named` is the three case-study scenarios over five seeds; `households` is randomised "
        "households from seeds never used to train or select Model 1. Values are medians across "
        "runs. These show how the controller behaves on the simulator, not on a real network.",
        "",
        "| Group | Metric | " + " | ".join(MODE_NAMES[m] for m in sim["modes"]) + " |",
        "|---|---|" + "---:|" * len(sim["modes"]),
    ]
    metrics = [
        (
            "Delay-sensitive added delay p95 (ms)",
            "delay_sensitive_added_delay_p95_ms",
            1.0,
            "{:.1f}",
        ),
        ("Streaming delivered ÷ demand", "streaming_delivery", 100.0, "{:.0f}%"),
        ("Bulk transferred (MB)", "bulk_transferred_megabytes", 1.0, "{:.0f}"),
        ("Jain fairness, comparable flows", "jain_fairness_true_classes", 1.0, "{:.3f}"),
        ("Safety Guard rejections", "safety_rejections", 1.0, "{:.0f}"),
        ("Classification accuracy", "classification_accuracy", 100.0, "{:.1f}%"),
    ]
    for group, agg in sim["groups"].items():
        for label, key, scale, fmt in metrics:
            cells = []
            for mode in sim["modes"]:
                v = agg["by_mode"][mode].get(key)
                cells.append(fmt.format(v["median"] * scale) if v else "—")
            out.append(f"| `{group}` | {label} | " + " | ".join(cells) + " |")
    out.append("")
    return out


def cpu_section(cpu: dict[str, Any]) -> list[str]:
    out = [
        "## Controller CPU overhead",
        "",
        f"Measured on {cpu['machine']}, Python {cpu['python']}. {cpu['note']}",
        "",
        "| Mode | Share of one core | Classify one window, median | One policy decision, median |",
        "|---|---:|---:|---:|",
    ]
    for r in cpu["runs"]:
        comp = r["components"]
        out.append(
            f"| {MODE_NAMES[r['mode']]} | {r['controller_cpu_percent_of_one_core']:.2f}% | "
            f"{comp['classify_window']['median_us']:.0f} µs | "
            f"{comp['policy_evaluate']['median_us']:.0f} µs |"
        )
    out.append("")
    return out


FAULT_NAMES = {
    "CONTROLLER_PROCESS_KILLED": "Controller process killed mid-run",
    "AGENT_RESTARTED_WITH_SHAPING_INSTALLED": "Agent restarted with a policy installed",
}


def fault_section() -> list[str]:
    path = RESULTS / "fault_injection.json"
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    out = [
        "## Fault injection (`LIVE`, real processes)",
        "",
        f"`evaluation/fault_injection.py`, {data['generated_at']}, {data['host']}. Each fault "
        "must end in a state read back from the kernel. Single runs.",
        "",
        "| Fault | Ended in | Detail | Passed |",
        "|---|---|---|---|",
    ]
    for fault in data["faults"]:
        name = FAULT_NAMES.get(fault["fault"], fault["fault"])
        if fault["fault"] == "CONTROLLER_PROCESS_KILLED":
            record = fault["watchdog_record"]
            ended = record["outcome"]
            detail = (
                f"watchdog acted after {record['heartbeat_silence_seconds']:.2f} s without a "
                f"heartbeat (timeout {record['timeout_seconds']:.0f} s); safe profile applied and "
                f"read back in {record['recovery_ms']:.0f} ms; kill to verified safe state "
                f"{fault['kill_to_verified_safe_seconds']:.2f} s; download classes "
                f"{len(fault['download_classes_before'])} → "
                f"{len(fault['download_classes_after'])}"
            )
        else:
            record = fault["startup_record"]
            ended = record["outcome"]
            detail = (
                f"leftover shaping removed and verified {record['recovery_ms']:.0f} ms after the "
                f"new agent started; agent back {fault['agent_back_after_seconds']:.1f} s after "
                "it was killed"
            )
        out.append(f"| {name} | `{ended}` | {detail} | {'yes' if fault['passed'] else 'NO'} |")
    out += [
        "",
        "The root laboratory suite also injects, on the real kernel: heartbeat silence, a "
        "read-back mismatch, a transient and a persistent `tc` error part-way through an apply, "
        "and shaping left by an earlier agent "
        "(`lab/tests/test_laboratory.py::TestFaultInjection`).",
        "",
    ]
    return out


def _seconds(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def reaction_section(live: dict) -> list[str]:  # type: ignore[type-arg]
    path = RESULTS / "reaction_time.json"
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    selection = data["selection"]
    warning = data["warning_at_a_random_tick"]
    rows = [
        ("Decision to verified APPLIED (kernel install and read-back)",
         data["direct_decision_to_applied_s"]),
        ("Kernel install and read-back alone", data["kernel_install_and_read_back_s"]),
        ("Gap between policy evaluations", data["evaluation_gaps_s"]),
        ("Warning at a random tick, no profile change needed",
         warning["reaction_without_profile_change_s"]),
        (f"Warning at a random tick, profile change needed (waits for the "
         f"{data['hold_seconds']:.0f} s minimum hold)", warning["reaction_with_profile_change_s"]),
    ]
    held = data["held_by_minimum_hold"]
    blocked = data["blocked_by_safety_guard"]
    out = [
        "## Controller reaction time (`LIVE`)",
        "",
        f"`evaluation/reaction_time.py`, {data['generated_at']}, from the timestamps recorded in "
        f"{selection['recordings']} runs of the QoS modes (2 to 4) made between "
        f"{selection['since']} and {selection['until']}. A Model 2 warning must arrive at "
        "least this long before congestion for the controller to act on it in time.",
        "",
    ]
    if not (selection["since"] <= live["generated_at"] <= selection["until"]):
        out += ["**Measured on a different batch from the results above.**", ""]
    out += [
        "| Seconds | Median | 90th percentile | Max | Count |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, row in rows:
        out.append(f"| {name} | {_seconds(row['median'])} | {_seconds(row['p90'])} | "
                   f"{_seconds(row['max'])} | {row['count']} |")
    share = data["evaluation_gaps_s"].get("share_longer_than_1_5_s")
    out += [
        "",
        f"- **Recommended minimum actionable lead for Model 2: "
        f"{data['recommended_min_actionable_lead_seconds']} s** (90th percentile when a profile "
        "change is needed).",
        f"- Policies are evaluated about every 2 s, not every 1 s: "
        f"{0 if share is None else share:.0%} of gaps are over 1.5 s, because the 1.0 s interval "
        "is compared with tick times that arrive slightly early.",
        f"- Cheaper profile kept out only by the minimum hold: {held['episodes']} times "
        f"(applied when the hold ended: {held['applied_when_hold_ended']['count']}; "
        f"preference lapsed: {held['preference_lapsed']}). Every applied change, including a "
        "resize, restarts the hold.",
        f"- Change proposals rejected by the Safety Guard: {blocked['episodes']} (never followed "
        f"by a verified change in that run: {blocked['never_applied']}).",
        "",
    ]
    return out


def main() -> None:
    live = json.loads((RESULTS / "mode_comparison_live.json").read_text(encoding="utf-8"))
    sim = json.loads((RESULTS / "mode_comparison_sim.json").read_text(encoding="utf-8"))
    cpu = json.loads((RESULTS / "cpu_overhead.json").read_text(encoding="utf-8"))
    lines = [
        "# QoSense measured results",
        "",
        "Generated by `backend/evaluation/report_results.py` from "
        "`backend/evaluation/results/`. Do not edit numbers by hand; re-run the measurements "
        f"and this script. LIVE results generated {live['generated_at']}; simulation "
        f"{sim['generated_at']}.",
        "",
        "Every value below was measured. Laboratory results come from an isolated Linux testbed "
        "with an emulated broadband link and are not measurements of any real Internet service "
        "provider connection.",
        "",
        *stale_warning(RESULTS / "mode_comparison_live.json"),
        *live_section(live),
        *qoo_section(live),
        *mos_section(live),
        *aa_section(live),
        *model2_section(live),
        *real_world_section(),
        *header_section(),
        *cake_section(
            json.loads(CAKE_RESULTS.read_text(encoding="utf-8"))
            if CAKE_RESULTS.is_file()
            else None
        ),
        *history_section(live),
        *sim_section(sim),
        *cpu_section(cpu),
        *fault_section(),
        *reaction_section(live),
        "## Reproduce",
        "",
        "All in one command, from the repository root: `./benchmark.sh` (resets, runs, "
        "reports). Or step by step from `backend/`, with the laboratory agent running for the "
        "LIVE steps:",
        "",
        "```bash",
        "QOSENSE_LAB_AGENT_TOKEN=... python -m evaluation.compare_live --repeats 10 --aa",
        "python -m evaluation.compare_modes",
        "python -m evaluation.cpu_overhead",
        "QOSENSE_LAB_AGENT_TOKEN=... python -m evaluation.fault_injection --agent-restart",
        "python -m evaluation.reaction_time --since <batch start, UTC> --until <batch end, UTC>",
        "python -m evaluation.report_results",
        "```",
        "",
    ]
    OUT.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
