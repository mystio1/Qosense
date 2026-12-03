# Prior work: the AQoSE traffic classifier

`aqose_lgbm_v2/` is the LightGBM artifact from AQoSE, the team's own earlier
prototype, with its original `meta.json`. `aqose_features.py` is the adapter
QoSense used to feed it and to fold its seven classes onto QoSense's six.

## Why it is not Model 1

It was wired in as Model 1 on 1 November 2026 but never produced a prediction
in any run, for a structural reason rather than a missing setting:

- It expects a **packet-level** feature vector: the signed sizes of a flow's
  first eight packets and the seven gaps between them, plus port classes and
  nine windowed rates.
- QoSense's M1 observer produces **windowed aggregates** (`flow-features-v1`),
  and neither data mode captures individual packets. The laboratory measures
  per-flow byte and packet counters from the kernel, which cannot recover
  per-packet sizes or gaps.

So every call took the `NO_PACKET_RECORD` fallback. Model 1 is now trained on
the window schema QoSense actually produces; see `ml/train_model1.py` and
`docs/MODEL_1_REPORT.md`.

## What is kept and why

The artifact's `meta.json` records AQoSE's own held-out evaluation on its own
dataset (accuracy 0.972, macro-F1 0.801 over seven classes). Those numbers
describe AQoSE on AQoSE's data and are **not** a measurement of QoSense. They
are kept as a reference for anyone who later adds a packet-capture path, which
is the only way this artifact could be used.

Nothing under `ml/prior_work/` is imported by the API service.
