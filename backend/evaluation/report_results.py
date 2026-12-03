"""Render ``docs/RESULTS.md`` from the measured result files.

Every number comes from ``evaluation/results/*.json``. Nothing is typed in by
hand. Re-run the measurements, then this, to refresh the document.

Run from ``backend/`` with::

    python -m evaluation.report_results
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

RESULTS = Path("evaluation/results")
OUT = Path("../docs/RESULTS.md")
MODE_NAMES = {
    "NO_QOS": "Mode 1, no QoS",
    "TRADITIONAL_ADAPTIVE": "Mode 2, rules",
    "CLASSIFIER_ONLY": "Mode 3, Model 1",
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


CONTROLLER_SOURCES = [
    Path("app/control"),
    Path("app/runtime/experiment.py"),
]


def stale_warning(results_file: Path) -> list[str]:
    """Warn when controller code changed after these measurements were taken."""
    measured_at = results_file.stat().st_mtime
    changed = sorted(
        str(f).replace("\\", "/")
        for src in CONTROLLER_SOURCES
        for f in ([src] if src.is_file() else src.glob("*.py"))
        if f.stat().st_mtime > measured_at
    )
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
    n = len(runs)
    repeats = live.get("repeats_requested")
    out = [
        "## Real Linux laboratory (`LIVE`)",
        "",
        f"{n} real runs: each case-study scenario in each mode, {repeats} times, interleaved. "
        "Real `iperf3` traffic through real network namespaces; real `tc` shaping, every "
        "application confirmed by reading the kernel's state back. The broadband link itself is "
        "emulated with `netem` and is hidden from the controller. Values are medians with the "
        "[minimum–maximum] across repeats. Added delay is probe round-trip time above the idle "
        "baseline, measured after a 10 s warm-up.",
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
            ("Streams: delivered ÷ planned rate", "streaming_delivery", 100.0, 0, True),
            ("Bulk transferred (MB)", "bulk_transferred_megabytes", 1.0, 0, False),
            ("Classification accuracy", "classification_accuracy", 100.0, 1, True),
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
        out.append("")
    out += [
        "**Reading these honestly.**",
        "",
        "- Recovery means added delay below 10 ms for 5 s in a row after the drop at 45 s. "
        "The 95th percentile of a whole bottleneck-drop run is dominated by those seconds of "
        "detection, so recovery time is the better measure there.",
        "- Streams are scored against the rate the laboratory planned for them; a value above "
        "100% means the generator overshot its own target slightly.",
        "- Classification accuracy is low for everyone on this testbed because its `iperf3` "
        "generators make streaming and web flows indistinguishable from bulk transfers; see "
        "`docs/MODEL_1_REPORT.md`.",
        f"- {repeats} repeats per cell is enough to show consistency, not to make fine "
        "statistical claims between Mode 2 and Mode 3.",
        "",
    ]
    return out


HISTORY = [
    ("Original", "mode_comparison_live_before_spike_fix.json"),
    ("After spike fix", "mode_comparison_live_after_spike_fix.json"),
    ("After throughput fix", "mode_comparison_live_after_throughput_fix.json"),
]


def history_section(current: dict[str, Any]) -> list[str]:
    """The same 27-run LIVE design on each controller version, medians."""
    versions = [
        (label, json.loads((RESULTS / name).read_text(encoding="utf-8")))
        for label, name in HISTORY
        if (RESULTS / name).exists()
    ]
    if not versions:
        return []
    versions.append(("Current, realistic generators", current))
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
        "three repeats. Every column except the last used constant-rate laboratory generators; "
        "the last uses on/off streaming and bursty small-segment web traffic, so it differs in "
        "traffic as well as in code and is not a like-for-like controller comparison. The "
        "throughput-fix batch was interrupted after 21 runs; its last six ran later on unchanged "
        "code. " + "; ".join(f"{label}: {data['generated_at']}" for label, data in versions) + ".",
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
        *history_section(live),
        *sim_section(sim),
        *cpu_section(cpu),
        "## Reproduce",
        "",
        "From `backend/`, with the laboratory agent running for the LIVE step:",
        "",
        "```bash",
        "QOSENSE_LAB_AGENT_TOKEN=... python -m evaluation.compare_live --repeats 3",
        "python -m evaluation.compare_modes",
        "python -m evaluation.cpu_overhead",
        "python -m evaluation.report_results",
        "```",
        "",
    ]
    OUT.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
