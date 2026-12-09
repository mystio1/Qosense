"""Packet-header second opinion, round 2: clean labels and the shipped Model 1.

Round 1 (``header_second_opinion.py``) labelled every connection by the
recording it came from, so most "streaming" connections were really small
page and advertising connections, and it used a counter model trained on the
same data as a stand-in for Model 1. This round fixes both:

* **Clean labels**: only connections whose application is clear, by the rules
  ``ml.real_dataset`` uses for its held-out test (recordings made without a
  VPN): Meet's UDP connections of at least 10 s, streaming connections that
  brought at least 5 MB down, browsing connections with at least 20 packets.
* **The real first opinion**: the shipped Model 1 (v2) as it runs in the
  controller, with its calibration and its 0.45 UNKNOWN threshold. Model 1
  never saw these recordings: it learned from simulation and from the VPN
  recordings.

The second opinion is a LightGBM model on Model 1's counters plus the first
20 packets' sizes, directions and gaps (no ports, no payload), scored by
five-fold cross-validation grouped by connection. The hybrid keeps Model 1's
answer and asks the second opinion only where Model 1 says UNKNOWN.

Limit: each application is one recording session, so connections in the same
fold can come from the same session; the second opinion's score may be
optimistic for that reason. Model 1's own score has no such issue.

Run (extraction needs ijson; evaluation uses one thread so it can run beside
a LIVE batch at low priority)::

    python -m ml.experiments.header_second_opinion_v2 extract DATASET.zip rows.csv
    python -m ml.experiments.header_second_opinion_v2 evaluate rows.csv \\
        evaluation/results/header_second_opinion_v2.json
"""

from __future__ import annotations

import argparse
import csv
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ml.experiments.header_second_opinion import (
    FIRST_PACKETS,
    HEADER_FEATURES,
    MODEL_1_FEATURES,
    connection_packets,
    counter_windows,
    header_features,
)

APPS = {"meet": "INTERACTIVE", "streaming": "STREAMING_LIKE", "non_streaming": "WEB_VOICE"}
# The same rules as ml.real_dataset's held-out test, repeated here so this
# script's extraction needs only ijson and the standard library.
MEET_MIN_SECONDS = 10
STREAM_MIN_DOWN_BYTES = 5_000_000
WEB_MIN_PACKETS = 20
WEB_MAX_CONNECTIONS = 1500


def _clean(app: str, flow: dict[str, Any], packets: list[tuple[float, int, bool]]) -> bool:
    seconds = packets[-1][0] - packets[0][0]
    if app == "meet":
        return flow["ip_proto"] == "udp" and seconds >= MEET_MIN_SECONDS
    if app == "streaming":
        return sum(b for _, b, from_server in packets if from_server) >= STREAM_MIN_DOWN_BYTES
    return flow["ip_proto"] in ("tcp", "udp") and len(packets) >= WEB_MIN_PACKETS


def extract(archive: Path, out: Path) -> None:
    import ijson

    columns = ["app", "label", "connection", *MODEL_1_FEATURES, *HEADER_FEATURES]
    with zipfile.ZipFile(archive) as z, out.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for app, label in APPS.items():
            kept = rows = 0
            with z.open(f"encrypted_vpn_dataset/Non VPN/{app}.json") as stream:
                for i, flow in enumerate(ijson.items(stream, "item")):
                    if app == "non_streaming" and kept >= WEB_MAX_CONNECTIONS:
                        break
                    if flow.get("ip_proto") not in ("tcp", "udp") or not flow.get("x_packets"):
                        continue
                    packets = connection_packets(flow)
                    if not _clean(app, flow, packets):
                        continue
                    is_udp = flow["ip_proto"] == "udp"
                    head = header_features(packets, is_udp, 0)
                    windows = [
                        w for up in (False, True) for w in counter_windows(packets, up, is_udp)
                    ]
                    if not windows:
                        continue
                    kept += 1
                    for w in windows:
                        writer.writerow(
                            {"app": app, "label": label, "connection": f"{app}/{i}", **w, **head}
                        )
                        rows += 1
            print(f"{app}: {kept} connections, {rows} windows", flush=True)


def evaluate(rows_csv: Path, out: Path, seed: int = 2026) -> dict[str, Any]:
    import lightgbm as lgb
    import numpy as np
    from sklearn.metrics import f1_score
    from sklearn.model_selection import GroupKFold

    from app.control.classifier import MODEL_CONFIDENCE_THRESHOLD
    from app.models.window_features import MODEL_CLASSES, softmax_with_temperature

    artifact = Path("app/models/artifacts/traffic_classifier_window")
    meta = json.loads((artifact / "meta.json").read_text(encoding="utf-8"))
    model1 = lgb.Booster(model_file=str(artifact / "model.txt"))
    temperature = float(meta["calibration"]["temperature"])
    class_names = [c.value for c in MODEL_CLASSES]

    with rows_csv.open(newline="") as f:
        records = list(csv.DictReader(f))
    truth = np.array([r["label"] for r in records])
    groups = np.array([r["connection"] for r in records])
    counters = np.array([[float(r[c]) for c in MODEL_1_FEATURES] for r in records])
    both = np.array(
        [[float(r[c]) for c in MODEL_1_FEATURES + HEADER_FEATURES] for r in records]
    )

    probs = softmax_with_temperature(model1.predict(counters, raw_score=True), temperature)
    top = np.array([class_names[i] for i in probs.argmax(axis=1)])
    unsure = probs.max(axis=1) < MODEL_CONFIDENCE_THRESHOLD
    model1_says = np.where(unsure, "UNKNOWN", top)

    labels = sorted(set(truth))
    y = np.array([labels.index(t) for t in truth])
    second = np.empty(len(records), dtype=object)
    params = {
        "objective": "multiclass", "n_estimators": 200, "learning_rate": 0.05,
        "num_leaves": 31, "min_child_samples": 20, "subsample": 0.8, "subsample_freq": 1,
        "colsample_bytree": 0.8, "random_state": seed, "n_jobs": 1, "verbose": -1,
    }
    for train, test in GroupKFold(n_splits=5).split(both, y, groups):
        model = lgb.LGBMClassifier(**params).fit(both[train], y[train])
        second[test] = [labels[i] for i in model.predict(both[test])]
    hybrid = np.where(unsure, second, model1_says)

    def score(pred: np.ndarray, mask: np.ndarray | None = None) -> dict[str, Any]:
        m = np.ones(len(truth), bool) if mask is None else mask
        t, p = truth[m], pred[m]
        if len(t) == 0:
            return {"windows": 0}
        return {
            "windows": int(len(t)),
            "accuracy": round(float((t == p).mean()), 4),
            "macro_f1_present_classes": round(
                float(f1_score(t, p, labels=labels, average="macro", zero_division=0)), 4
            ),
            "recall": {
                c: round(float((p[t == c] == c).mean()), 4) for c in labels if (t == c).any()
            },
        }

    report = {
        "experiment": "Packet-header second opinion, round 2 (clean labels, shipped Model 1)",
        "generated_at": datetime.now(UTC).isoformat(),
        "data_mode": "REPLAY",
        "dataset": (
            "Encrypted VPN dataset (Naas and Fesl 2023, CC BY 4.0), recordings without a VPN"
        ),
        "model_1_version": meta["model_version"],
        "unsure_below": MODEL_CONFIDENCE_THRESHOLD,
        "first_packets": FIRST_PACKETS,
        "connections_per_class": {c: len({g for g, t in zip(groups, truth, strict=True) if t == c})
                                  for c in labels},
        "model_1_unsure_share": round(float(unsure.mean()), 4),
        "model_1_as_shipped": score(model1_says),
        "model_1_top_class_even_when_unsure": score(top),
        "hybrid_second_opinion_when_unsure": score(hybrid),
        "headers_on_every_window": score(second),
        "on_unsure_windows": {
            "model_1_top_class": score(top, unsure),
            "second_opinion": score(second, unsure),
        },
        "caveat": (
            "Each application is one recording session, so the second opinion's "
            "cross-validation can be optimistic; Model 1 never saw these recordings."
        ),
    }
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    e = sub.add_parser("extract")
    e.add_argument("archive", type=Path)
    e.add_argument("rows", type=Path)
    v = sub.add_parser("evaluate")
    v.add_argument("rows", type=Path)
    v.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.command == "extract":
        extract(args.archive, args.rows)
    else:
        print(json.dumps(evaluate(args.rows, args.out), indent=2))


if __name__ == "__main__":
    main()
