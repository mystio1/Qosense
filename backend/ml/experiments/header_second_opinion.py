"""Offline experiment: packet-header features as a second opinion behind Model 1.

Question
--------
Model 1 decides a flow's class from per-second byte and packet counters. When
it is unsure (top probability below 0.45, which the controller reports as
UNKNOWN), would a second look at the connection's first packets (their sizes,
directions and gaps, read from packet headers only) decide those flows
correctly more often?

Data
----
Encrypted VPN dataset, Naas and Fesl, Data in Brief 51 (2023) 108945,
doi 10.1016/j.dib.2023.108945, Zenodo 7301756, licence CC BY 4.0. Per-packet
size, direction and time of real recorded traffic; no payload. Used here:
Google Meet calls (INTERACTIVE), video streaming (STREAMING_LIKE) and web
browsing (WEB_VOICE), without a VPN (main result) and through six VPN
protocols (where every application shares one tunnel, a separate check).

Method
------
* Counter features: Model 1's own 12 features, computed the way the live
  observer computes them: 1-second ticks, 2-second windows, one row per
  connection direction and window.
* Header features: for the connection's first 20 packets, each packet's size
  signed by direction (+ from the server, - to it) and the gap before it, plus
  the transport protocol. Server ports are left out of the main result,
  because Model 1 deliberately never sees ports; a variant with them is
  reported separately.
* Three LightGBM models trained per fold on this dataset: counters only (a
  stand-in for Model 1 trained on the same data; the shipped Model 1 was
  trained on simulation and is not re-trained here), counters + headers,
  and the hybrid: the counter model's answer, replaced by the counters +
  headers model's answer only where the counter model is below 0.45.
* Five-fold cross-validation grouped by connection, so no connection has
  windows on both sides of a split.

Run (ijson is needed only to stream the multi-gigabyte JSON files)::

    pip install ijson==3.3.0
    python -m ml.experiments.header_second_opinion extract DATASET.zip rows.csv
    python -m ml.experiments.header_second_opinion evaluate rows.csv \
        evaluation/results/header_second_opinion.json

Scoring only: nothing here changes the controller or the shipped Model 1.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MODEL_1_FEATURES = [
    "mean_packet_bytes",
    "std_packet_bytes",
    "min_packet_bytes",
    "max_packet_bytes",
    "mean_interarrival_ms",
    "std_interarrival_ms",
    "packets_per_second",
    "bytes_per_second",
    "burst_count",
    "active_time_ratio",
    "is_upload",
    "is_udp",
]
FIRST_PACKETS = 20
HEADER_FEATURES = (
    [f"size_{i}" for i in range(FIRST_PACKETS)]
    + [f"gap_ms_{i}" for i in range(1, FIRST_PACKETS)]
    + ["header_is_udp"]
)
PORT_FEATURES = ["server_port"]

CLASSES = {"meet": "INTERACTIVE", "streaming": "STREAMING_LIKE", "non_streaming": "WEB_VOICE"}
SETS = ["Non VPN", "OpenVPN", "WireGuard", "SSTP", "PPTP", "L2TP", "L2TP IPsec"]
TICK_SECONDS = 1.0
TICKS_PER_WINDOW = 2
ACTIVITY_EWMA_ALPHA = 0.35  # the live observer's value
UNSURE_BELOW = 0.45  # the controller's UNKNOWN threshold
MIN_PACKETS = 20
DEFAULT_FLOWS_PER_FILE = 1500


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


def _ts(text: str) -> float:
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=UTC).timestamp()


def connection_packets(flow: dict[str, Any]) -> list[tuple[float, int, bool]]:
    """(time, IP bytes, from_server) per packet, in time order.

    The server is the end with the lower port. Positive bytes were sent by
    the ``port_src`` end. A record covering several packets is split equally.
    """
    server_is_src = int(flow["port_src"]) < int(flow["port_dst"])
    out: list[tuple[float, int, bool]] = []
    for record in flow["x_packets"]:
        signed = int(record["bytes"])
        count = max(1, int(record.get("packets") or 1))
        from_server = (signed > 0) == server_is_src
        size = abs(signed) // count
        start = _ts(record["timestamp_start"])
        for _ in range(count):
            out.append((start, size, from_server))
    out.sort(key=lambda p: p[0])
    return out


def counter_windows(
    packets: list[tuple[float, int, bool]], upload: bool, is_udp: bool
) -> list[dict[str, float]]:
    """Model 1's 12 features per 2-second window, as the live observer builds them."""
    mine = [(t, b) for t, b, from_server in packets if from_server != upload]
    if not mine:
        return []
    start = packets[0][0]
    end = packets[-1][0]
    ticks = int((end - start) // TICK_SECONDS) + 1
    tick_bytes = [0.0] * ticks
    tick_packets = [0] * ticks
    for t, b in mine:
        i = min(ticks - 1, int((t - start) // TICK_SECONDS))
        tick_bytes[i] += b
        tick_packets[i] += 1
    return windows_from_ticks(tick_bytes, tick_packets, upload, is_udp)


def windows_from_ticks(
    tick_bytes: list[float], tick_packets: list[int], upload: bool, is_udp: bool
) -> list[dict[str, float]]:
    """Model 1's 12 features per window from 1-second byte and packet counts."""
    ticks = len(tick_bytes)
    rows: list[dict[str, float]] = []
    long_run: float | None = None
    for w in range(ticks // TICKS_PER_WINDOW):
        idx = range(w * TICKS_PER_WINDOW, (w + 1) * TICKS_PER_WINDOW)
        rates = [tick_bytes[i] * 8 / TICK_SECONDS for i in idx]
        pps = [tick_packets[i] / TICK_SECONDS for i in idx]
        sizes = [tick_bytes[i] / tick_packets[i] for i in idx if tick_packets[i] > 0]
        total_packets = sum(tick_packets[i] for i in idx)
        total_bytes = sum(tick_bytes[i] for i in idx)
        active = sum(1 for r in rates if r > 0) / len(rates)
        long_run = active if long_run is None else long_run + ACTIVITY_EWMA_ALPHA * (
            active - long_run
        )
        if total_packets == 0:
            continue  # the observer emits no window for a silent flow
        bursts, above_before, seen = 0, False, []
        for r in rates:
            seen.append(r)
            above = r > statistics.fmean(seen) * 1.2 and r > 0
            if above and not above_before:
                bursts += 1
            above_before = above
        seconds = TICKS_PER_WINDOW * TICK_SECONDS
        packets_per_second = total_packets / seconds
        gaps = [1000.0 / p for p in pps if p > 0]
        rows.append(
            {
                "mean_packet_bytes": statistics.fmean(sizes),
                "std_packet_bytes": statistics.pstdev(sizes) if len(sizes) > 1 else 0.0,
                "min_packet_bytes": min(sizes),
                "max_packet_bytes": max(sizes),
                "mean_interarrival_ms": 1000.0 / packets_per_second,
                "std_interarrival_ms": statistics.pstdev(gaps) if len(gaps) > 1 else 0.0,
                "packets_per_second": packets_per_second,
                "bytes_per_second": total_bytes / seconds,
                "burst_count": bursts,
                "active_time_ratio": long_run,
                "is_upload": float(upload),
                "is_udp": float(is_udp),
                "window": w,
            }
        )
    return rows


def header_features(
    packets: list[tuple[float, int, bool]], is_udp: bool, server_port: int
) -> dict[str, float]:
    """First packets only: signed size and gap. No payload, no addresses."""
    first = packets[:FIRST_PACKETS]
    row: dict[str, float] = {"header_is_udp": float(is_udp), "server_port": float(server_port)}
    for i in range(FIRST_PACKETS):
        if i < len(first):
            _, size, from_server = first[i]
            row[f"size_{i}"] = float(size if from_server else -size)
        else:
            row[f"size_{i}"] = 0.0
        if i >= 1:
            row[f"gap_ms_{i}"] = (
                (first[i][0] - first[i - 1][0]) * 1000.0 if i < len(first) else -1.0
            )
    return row


def extract(archive: Path, out: Path, flows_per_file: int) -> None:
    import ijson  # only this step needs it

    columns = ["set", "app", "label", "connection", *MODEL_1_FEATURES, "window",
               *HEADER_FEATURES, *PORT_FEATURES]
    with zipfile.ZipFile(archive) as z, out.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for vpn_set in SETS:
            for app, label in CLASSES.items():
                folder = vpn_set if vpn_set == "Non VPN" else f"VPN/{vpn_set}"
                member = f"encrypted_vpn_dataset/{folder}/{app}.json"
                kept = rows = 0
                with z.open(member) as stream:
                    for i, flow in enumerate(ijson.items(stream, "item")):
                        if kept >= flows_per_file:
                            break
                        if flow.get("ip_proto") not in ("tcp", "udp"):
                            continue
                        if len(flow.get("x_packets") or []) < MIN_PACKETS:
                            continue
                        packets = connection_packets(flow)
                        is_udp = flow["ip_proto"] == "udp"
                        port = min(int(flow["port_src"]), int(flow["port_dst"]))
                        head = header_features(packets, is_udp, port)
                        windows = [
                            w
                            for upload in (False, True)
                            for w in counter_windows(packets, upload, is_udp)
                        ]
                        if not windows:
                            continue
                        kept += 1
                        for w in windows:
                            writer.writerow(
                                {"set": vpn_set, "app": app, "label": label,
                                 "connection": f"{vpn_set}/{app}/{i}", **w, **head}
                            )
                            rows += 1
                print(f"{member}: {kept} connections, {rows} windows", flush=True)


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


def _macro_f1(truth: list[str], predicted: list[str]) -> float:
    from sklearn.metrics import f1_score

    return float(f1_score(truth, predicted, average="macro", labels=sorted(set(truth))))


def evaluate(rows_csv: Path, out: Path, seed: int = 2026) -> dict[str, Any]:
    import lightgbm as lgb
    import numpy as np
    from sklearn.model_selection import GroupKFold

    with rows_csv.open(newline="") as f:
        records = list(csv.DictReader(f))
    numeric = MODEL_1_FEATURES + HEADER_FEATURES + PORT_FEATURES
    params = {
        "objective": "multiclass",
        "n_estimators": 200,
        "learning_rate": 0.05,
        "num_leaves": 31,
        "min_child_samples": 20,
        "subsample": 0.8,
        "subsample_freq": 1,
        "colsample_bytree": 0.8,
        "random_state": seed,
        "verbose": -1,
    }

    def run(frame: list[dict[str, str]]) -> dict[str, Any]:
        label_of = [r["label"] for r in frame]
        labels = sorted(set(label_of))
        y = np.array([labels.index(c) for c in label_of])
        groups = np.array([r["connection"] for r in frame])
        x = np.array([[float(r[c]) for c in numeric] for r in frame])
        column = {c: i for i, c in enumerate(numeric)}
        sets = {
            "counters": MODEL_1_FEATURES,
            "counters_headers": MODEL_1_FEATURES + HEADER_FEATURES,
            "counters_headers_ports": MODEL_1_FEATURES + HEADER_FEATURES + PORT_FEATURES,
            "headers": HEADER_FEATURES,
        }
        proba = {name: np.zeros((len(frame), len(labels))) for name in sets}
        for train, test in GroupKFold(n_splits=5).split(x, y, groups):
            for name, cols in sets.items():
                model = lgb.LGBMClassifier(**params)
                idx = [column[c] for c in cols]
                model.fit(x[np.ix_(train, idx)], y[train])
                proba[name][test] = model.predict_proba(x[np.ix_(test, idx)])
        truth = [labels[i] for i in y]

        def names(p: np.ndarray) -> list[str]:
            return [labels[i] for i in p.argmax(axis=1)]

        counters = proba["counters"]
        unsure = counters.max(axis=1) < UNSURE_BELOW
        result: dict[str, Any] = {
            "windows": len(frame),
            "connections": len(set(groups)),
            "connections_per_class": {
                c: len({r["connection"] for r in frame if r["label"] == c}) for c in labels
            },
            "windows_per_class": {c: label_of.count(c) for c in labels},
            "macro_f1": {name: round(_macro_f1(truth, names(p)), 4) for name, p in proba.items()},
            "counter_model_unsure_share": round(float(unsure.mean()), 4),
        }
        for second in ("counters_headers", "counters_headers_ports"):
            hybrid = np.where(unsure[:, None], proba[second], counters)
            result["macro_f1"][f"hybrid_{second}"] = round(_macro_f1(truth, names(hybrid)), 4)
        if unsure.any():
            idx = np.flatnonzero(unsure)
            sub_truth = np.array([truth[i] for i in idx])

            def accuracy(p: np.ndarray) -> float:
                return round(float(np.mean(sub_truth == np.array(names(p[idx])))), 4)

            result["unsure_windows"] = {
                "count": int(unsure.sum()),
                "accuracy_counters": accuracy(counters),
                "accuracy_counters_headers": accuracy(proba["counters_headers"]),
                "accuracy_counters_headers_ports": accuracy(proba["counters_headers_ports"]),
            }
        return result

    report = {
        "experiment": "Packet-header features as a second opinion behind Model 1 (offline)",
        "generated_at": datetime.now(UTC).isoformat(),
        "data_mode": "REPLAY",
        "dataset": {
            "name": "Encrypted VPN dataset",
            "authors": "Naas and Fesl",
            "doi": "10.1016/j.dib.2023.108945",
            "data_doi": "10.5281/zenodo.7301756",
            "licence": "CC BY 4.0",
            "classes": CLASSES,
        },
        "method": {
            "counter_features": MODEL_1_FEATURES,
            "header_features": f"first {FIRST_PACKETS} packets: size signed by direction, gap",
            "tick_seconds": TICK_SECONDS,
            "window_seconds": TICK_SECONDS * TICKS_PER_WINDOW,
            "unsure_below": UNSURE_BELOW,
            "cross_validation": "5-fold, grouped by connection",
            "model": {k: v for k, v in params.items() if k != "verbose"},
            "caveat": (
                "The counter model is trained on this dataset as a stand-in for Model 1; "
                "the shipped Model 1 was trained on simulation and is unchanged."
            ),
        },
        "without_vpn": run([r for r in records if r["set"] == "Non VPN"]),
        "through_vpn": run([r for r in records if r["set"] != "Non VPN"]),
    }
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    e = sub.add_parser("extract")
    e.add_argument("archive", type=Path)
    e.add_argument("rows", type=Path)
    e.add_argument("--flows-per-file", type=int, default=DEFAULT_FLOWS_PER_FILE)
    v = sub.add_parser("evaluate")
    v.add_argument("rows", type=Path)
    v.add_argument("out", type=Path)
    args = parser.parse_args(argv)
    if args.command == "extract":
        extract(args.archive, args.rows, args.flows_per_file)
    else:
        report = evaluate(args.rows, args.out)
        json.dump({k: report[k] for k in ("without_vpn", "through_vpn")}, sys.stdout, indent=2)


if __name__ == "__main__":
    main()
