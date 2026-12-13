<div align="center">

# QoSense

### Adaptive, intent-aware Quality of Service for home broadband

Keeps calls and games smooth when someone starts a large download — and proves it
with measurements taken from the Linux kernel, not from a slide.

**[▶ Open the live dashboard — tata-s4.onrender.com](https://tata-s4.onrender.com)**

<sub>No installation. Works on a phone or a laptop. The first load can take up to a minute, because the host sleeps when idle.</sub>

![Dashboard](docs/screenshots/home.png)

<sub>Tata Elxsi TELIPORT Season 4 · Case Study 3 · Adaptive QoS Engine for Mixed Home Broadband Traffic</sub>

</div>

---

## The result, in one table

A greedy download against an emulated 100 Mbps link with an 18 ms base round-trip
time. Measured by `ping` and the Linux kernel's own queue counters, not estimated.

| | Round-trip time | Added delay | Jitter | Queue |
|---|---:|---:|---:|---:|
| Idle | 18.34 ms | — | — | 0 packets |
| Download, no QoS | **311.09 ms** | +292.75 ms | 51.95 ms | 302 packets |
| Download, QoSense | **18.41 ms** | +0.07 ms | 0.25 ms | 10 packets |

That is a call going from unusable to unaffected while a large download runs.
The queue did not vanish — it **moved** out of the provider's buffer, which the
gateway cannot touch, into the gateway's own, where it can be kept short.

Reproduce it with `lab/scripts/demo_before_after.py`.

---

## Measured results

Every bar below is the median of **10 real laboratory runs**: real network
namespaces, real `tc` shaping, every change confirmed by reading the kernel's
state back.

![Measured results: extra delay and voice call quality](docs/benchmark.svg)

### Where the machine-learning model earns its place

On a steady link the deterministic rules are already good enough. On a **real 4G
trace whose speed changes every two seconds**, they are not — and Model 1 is:

| Fluctuating 4G link | No QoS | Fixed FQ-CoDel | Rules | **Model 1** |
|---|---:|---:|---:|---:|
| Added delay, 95th percentile | 488.2 ms | 46.2 ms | 93.4 ms | **9.2 ms** |
| Added delay, median | 255.3 ms | 1.0 ms | 61.6 ms | **0.3 ms** |
| Traffic sorted correctly | — | — | 72% | **90%** |
| Voice quality (MOS, 1–5) | 2.11 | 4.38 | 2.45 | **4.40** |

### Against what routers already ship

CAKE (Common Applications Kept Enhanced) and FQ-CoDel are the smart queues many
home routers already ship. Measured in the same interleaved batch, on a **steady**
link they beat QoSense on the worst-case percentile — fixed CAKE reaches 1.6 ms
at the 95th percentile against Mode 3's 10.4 ms. That is an honest loss.

Set once, though, they cannot follow the line. When it drops from 100 to 20 Mbps:

| Bottleneck drop, 10 runs | Fixed FQ-CoDel | Fixed CAKE | CAKE + cake-autorate | **QoSense** |
|---|---:|---:|---:|---:|
| Added delay, 95th percentile | 676.0 ms | 677.8 ms | 103.9 ms | **24.5 ms** |
| Runs that never recovered | 10 of 10 | 10 of 10 | 4 of 10 | **0 of 10** |
| Voice quality (MOS, 1–5) | 1.19 | 1.17 | 4.14 | **4.39** |

cake-autorate adapts too, and does so respectably; it ran with its shipped
defaults, which aim for about 30 ms rather than the 10 ms counted as recovered
here. It also cannot tell which direction is congested, so it cut the upload from
18 to about 2 Mbps while only the download was busy.

Full tables for every mode, scenario and baseline: **[docs/RESULTS.md](docs/RESULTS.md)**,
generated from the result files rather than typed in.

---

## Architecture

![QoSense architecture](docs/architecture.png)

The browser is untrusted and the API is not a privileged shell. All privileged
Linux networking lives behind a separate agent that accepts only authenticated,
allow-listed, typed operations — never a shell command, an interface name or a
`tc` string. A test asserts the published API surface contains none.

## The control loop

![The QoSense control loop](docs/control-loop.png)

Two design decisions worth calling out:

**The shaper follows the controller's class, not the generator's.** When the
classifier mislabels a flow, the data plane treats it as the wrong class and the
consequence is measured. If the simulator shaped by ground truth, a
misclassification would cost nothing, and comparing a rule set against a model
would measure nothing.

**Classification leads with packet size, not byte rate.** Byte rate is the obvious
discriminator and the wrong one to lean on, because the shaper controls it:
throttle a class and its measured rate falls, which can reclassify it downward,
which throttles it further. Packet size and duty cycle are set by the application
rather than by how much capacity it was granted, so they stay stable under shaping.

---

## Model performance

### Model 1 — traffic classifier (LightGBM, 85 trees, 12 features)

Classifies each flow's behaviour over a 2-second window into five broad classes
(`INTERACTIVE`, `GAMING_LIKE`, `STREAMING_LIKE`, `BULK`, `WEB_VOICE`) plus
`UNKNOWN` when the top-class probability falls below 0.45. Trained on simulated
households only; the LIVE row is the check on whether that transfers.

| Split | Model macro-F1 | Model accuracy | Rules macro-F1 | Rules accuracy |
|---|---:|---:|---:|---:|
| `test` (simulated, held-out runs) | 0.979 | 98.2% | 0.753 | 76.3% |
| `test_unseen_link` (link rates outside training) | 0.969 | 97.3% | 0.705 | 70.3% |
| `live_eval` (real Linux laboratory traffic) | 0.569 | 65.9% | 0.472 | 56.4% |

**Top features by importance (share of total gain):**
`max_packet_bytes` 24.2%, `min_packet_bytes` 23.0%, `active_time_ratio` 21.8%,
`mean_packet_bytes` 16.5%, `is_udp` 9.6%.

Packet size and duty cycle dominate, not byte rate — by design, because the
shaper controls byte rate. Accuracy under shaping (98.1%) is close to without it
(98.2%), confirming the feature choice holds.

Full per-class confusion matrices and calibration analysis:
**[docs/MODEL_1_REPORT.md](docs/MODEL_1_REPORT.md)**.

### Model 2 — congestion predictor (LightGBM, binary)

Predicts whether a congestion event starts within 5 s, from the gateway's own
measurements (probe delay, counters, queues, capacity estimate). Trained and
evaluated on real laboratory runs only.

| Model | PR-AUC | Events caught | False alarms / hr | Lead time (median) | Brier score |
|---|---:|---:|---:|---:|---:|
| B0, rule-based early warning | 0.055 | — | — | — | 0.141 |
| B1, logistic regression | 0.137 | 9 of 20 | 10.4 | 3.0 s | 0.152 |
| **Model 2, LightGBM (calibrated)** | **0.246** | **8 of 20** | **6.5** | **2.0 s** | **0.032** |

It passed all three offline acceptance tests (catches more events than B0,
higher PR-AUC, Brier score below the base rate). **However, Mode 4 (Models 1 + 2
together) did not beat Mode 3 (Model 1 alone) in the live laboratory comparison,
so Model 2 is not shipped.** It stays selectable and labelled with that verdict.

Full report: **[docs/MODEL_2_REPORT.md](docs/MODEL_2_REPORT.md)**.

---

## Safety and reliability

The Safety Guard runs 12 checks on every policy plan, every second. Hard limits
always win — floors on interactive capacity, ceilings on bulk, starvation
detection, fresh capacity required. Over 123 laboratory runs, it rejected **73
unsafe plans**, and none of the 73 left the link in a bad state.

| Mechanism | What it does | Measured result |
|---|---|---|
| Safety Guard rejections | Rejected plan → last known-safe stays | 73 rejects / 123 runs, 0 bad states |
| Kernel read-back | Every `tc` apply is read back from the kernel | Mismatch → restore snapshot, report degraded |
| Independent watchdog | Separate process; fires if the controller goes silent for 3 s | Killed controller mid-run → watchdog fired at 3.09 s, verified safe state at 2.45 s, leftover shaping cleared 22 ms after restart |
| Rollback on regression | M6 compares before vs after: delay, jitter, loss, speed | Worse or unsafe → roll back to the state that already worked |

---

## Real-world conditions

The same laboratory, with the link or traffic taken from public measurements
rather than our own scenarios. Every value is from real `tc` on real network
namespaces.

### Fluctuating 4G link (speed changes every 2 s)

This is where the ML model earns its place — the rules cannot keep up:

| Fluctuating 4G link | No QoS | Fixed FQ-CoDel | Rules | **Model 1** |
|---|---:|---:|---:|---:|
| Added delay, 95th percentile | 488.2 ms | 46.2 ms | 93.4 ms | **9.2 ms** |
| Added delay, median | 255.3 ms | 1.0 ms | 61.6 ms | **0.3 ms** |
| Traffic sorted correctly | — | — | 72% | **90%** |
| Voice quality (MOS, 1–5) | 2.11 | 4.38 | 2.45 | **4.40** |

### Indian connections (M-Lab speed tests)

| Typical Indian link (median) | No QoS | Fixed FQ-CoDel | Rules | **Model 1** |
|---|---:|---:|---:|---:|
| Added delay, 95th percentile | 402.9 ms | 6.8 ms | 7.7 ms | **8.8 ms** |
| Voice quality (MOS, 1–5) | 2.82 | 4.40 | 4.40 | **4.40** |

On a slower Indian link (8.3 Mbps down), the planned traffic exceeds the link
capacity and **every mode fails** — MOS 1.0 across the board. That is an honest
loss; a real video player would adapt its quality, but the laboratory generator
does not.

### US DSL home (FCC Measuring Broadband America)

| US DSL link | No QoS | Fixed FQ-CoDel | Rules | **Model 1** |
|---|---:|---:|---:|---:|
| Added delay, 95th percentile | 67.4 ms | 6.3 ms | 11.4 ms | **11.3 ms** |
| Voice quality (MOS, 1–5) | 4.34 | 4.40 | 4.39 | **4.40** |

### Voice call quality across all scenarios (MOS, ITU-T G.107 E-model)

| Scenario | No QoS | Fixed FQ-CoDel | Rules | **Model 1** |
|---|---:|---:|---:|---:|
| Disc image download during a work call | 2.84 | 4.40 | 4.40 | **4.40** |
| Bottleneck drop (100 → 20 Mbps) | 1.04 | 1.19 | 4.40 | **4.39** |
| Three TV streams + gaming | 4.31 | 4.40 | 4.39 | **4.39** |
| Fluctuating 4G | 2.11 | 4.38 | 2.45 | **4.40** |

72 real-world runs in total. Full tables for every link type:
**[docs/RESULTS.md](docs/RESULTS.md)**.

---

## Tested on a real router, not just the simulator

A phone routed through an Ubuntu gateway on a real home network. The gateway
shaped its own uplink with HTB + FQ-CoDel — the same technique QoSense uses.

| Condition | Round-trip time (p95) |
|---|---:|
| Idle | 5.2 ms |
| Six uploads, deep FIFO queue | **75.7 ms** |
| Six uploads, FQ-CoDel queue | **14.2 ms** |

FQ-CoDel improved the worst case in all five runs. When both directions were
saturated on a real cellular link, shaping removed **180 ms of added delay**,
finishing slightly below the idle figure.

### The gateway forwarding real traffic

A phone's traffic routed through the Ubuntu gateway — verified with iptables
FORWARD counters and live packet captures showing real HTTPS and QUIC traffic
flowing through the machine.

![Gateway forwarding proof](hw/proof/01-gateway-forwarding.png)

### Queue discipline comparison on a real link

Same HTB rate limit, two queue disciplines: a deep FIFO (the default) vs
FQ-CoDel. Five runs at a 5 Mbps bottleneck — FQ-CoDel cut round-trip time from
75.7 ms to 14.2 ms in every run.

![Queue comparison results](hw/proof/02-queue-comparison-results.png)

Full transcript and proof screenshots: **[hw/proof/](hw/proof/)** and
**[docs/REAL_ROUTER_TEST.md](docs/REAL_ROUTER_TEST.md)**.

---

## The dashboard

Every value carries a `SIMULATION`, `REPLAY` or `LIVE` badge. An unmeasured value
renders as an em dash, never as zero.

### Watch a run

A recorded laboratory run played back, with the live 3D topology, the decision
pipeline and the kernel read-back shown as they happened.

![A run in progress](docs/screenshots/run-live.png)

### Compare every mode

![Results page](docs/screenshots/results.png)

### Inspect the models

![Models page](docs/screenshots/under-the-hood-models.png)

### Run published datasets, not just our own scenarios

Four public datasets — 4G traces, M-Lab speed tests from India, the FCC's
Measuring Broadband America figures, and packet recordings of real applications —
each cited, each runnable.

![Real data page](docs/screenshots/real-data.png)

<div align="center">
<img src="docs/screenshots/mobile-home.png" width="300" alt="The dashboard on a phone">
<br><sub>Responsive down to 390 px</sub>
</div>

---

## Quick start

Requires Node.js 20+ and Python 3.11+ (developed against Node 22.17 and Python 3.12).

```bash
# Backend, in its own terminal
cd backend
python -m venv .venv
.venv/Scripts/activate        # Windows; use "source .venv/bin/activate" elsewhere
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# Frontend, in a second terminal
cd frontend
npm install
npm run dev
```

Then open <http://localhost:5173>.

With both set up, the root scripts run them together:

```bash
npm install            # the small root tooling only
npm run dev            # API and dashboard side by side
npm run check          # lint, type check and the full test suite
```

Copy `.env.example` to `.env` to change ports or bounds. The defaults need no
configuration.

### Reproduce the published numbers

With the laboratory agent running on Ubuntu, one scenario in every comparison
mode on real Linux traffic control:

```bash
QOSENSE_LAB_AGENT_TOKEN=... ./demo.sh iso_during_call
```

Every published number — all scenarios and modes, 10 repeats plus A/A noise runs,
then every report regenerated (about six hours):

```bash
QOSENSE_LAB_AGENT_TOKEN=... ./benchmark.sh
```

---

## Repository layout

```
backend/                FastAPI service, simulator and control plane
  app/domain/           Typed schemas shared by every layer
  app/control/          M1 observer, M2 classifier, M3A capacity, M3B predictor,
                        M4 policy engine, Safety Guard, M5 enforcement,
                        M6 verification and watchdog, intent leases
  app/runtime/          Event bus and experiment orchestration
  app/api/              REST and WebSocket surface
  evaluation/           Mode comparison, claims check, report generation
  ml/                   Model 1 and Model 2 training pipelines
  tests/                544 unit, integration and contract tests
frontend/               React, TypeScript and Vite dashboard
  src/scene/            Three-dimensional topology and its 2D fallback
  src/pages/            Home, Run, Real data, Results, Under the hood
  src/theme/            One palette, mirrored into CSS tokens
  src/test/             163 tests
lab/                    Isolated Linux testbed and the privileged agent
  agent/                Topology, enforcement, measurement, scenarios, service
  tests/                validation, interface and watchdog tests;
                        the kernel tests need root on Linux
docs/                   Specifications, measured results and model reports
```

The laboratory is documented separately in **[lab/README.md](lab/README.md)**,
including how to run it and the safety boundary it enforces.

---

## Honest status

This is the part worth reading before the dashboard is shown to anyone.

| Capability | Status | Evidence |
|---|---|---|
| Deterministic simulator | Implemented and tested | `backend/tests/test_simulation_engine.py` |
| M1 flow observer and feature windows | Implemented | `app/control/observer.py` |
| M2 classification, deterministic rules | Implemented and tested | `tests/test_control_plane.py::TestRuleClassifier` |
| M2 classification, **Model 1** | Implemented and tested, trained on simulation only | `tests/test_model1.py`, `docs/MODEL_1_REPORT.md` |
| M3A usable-capacity estimator | Implemented and tested | `tests/test_control_plane.py::TestCapacityEstimator` |
| M3B **Model 2** congestion predictor | Trained and tested; measured in the lab, **not shipped** (Mode 4 did not beat Mode 3) | `docs/MODEL_2_REPORT.md`, `docs/RESULTS.md` |
| M4 policy engine with scored candidates | Implemented and tested | `tests/test_control_plane.py::TestPolicyEngine` |
| Safety Guard | Implemented and tested | `tests/test_control_plane.py::TestSafetyGuard` |
| M5 enforcement, **simulated** | Implemented and tested | reported as `SIMULATED`, never `APPLIED` |
| M5 enforcement, **real Linux traffic control** | Implemented and tested | HTB + FQ-CoDel with IFB download path; `lab/tests/test_laboratory.py` |
| Isolated Linux testbed | Implemented and tested | four namespaces, netem bottleneck, resettable |
| Privileged laboratory agent | Implemented and tested | allow-listed operations, token authentication, audit log |
| M6 verification and rollback | Implemented and tested | `tests/test_control_plane.py::TestVerification` |
| Independent watchdog | Implemented and fault-injection tested | a killed controller is replaced by a verified safe profile in 2.45 s |
| Dashboard, 3D scene, five pages | Implemented and tested | `frontend/src/test/` |
| `LIVE` data mode | Implemented | offered only when an agent is reachable and enabled |
| `REPLAY` data mode | Implemented and tested | plays back a recorded LIVE run, read-only |
| Real-world conditions (4G traces, M-Lab India, FCC US DSL, recorded app traffic) | Measured LIVE, 72 runs | `docs/RESULTS.md`, `backend/tests/test_real_world_links.py` |
| Voice call quality (MOS, ITU-T G.107) | Implemented and tested | `backend/evaluation/mos.py` |
| Router-style marking (nftables + `tc fw` filters) | Implemented and tested; optional, off by default | `lab/agent/marking.py` |

**What the results do not show.** Model 1 classifies far better than the rules
(98% / 75% / 63% against 86% / 68% / 38%), but on a steady link **it does not
lower delay**: the rules had the lower 95th percentile on the disc-image download
and after the speed drop. Re-adapting within 5 s of a speed drop is just missed
(5.7–6.0 s). Mode 4 did not beat Mode 3, so Model 2 is not shipped — it stays
selectable and labelled with that verdict. These are laboratory emulations, **not
measurements of any real Internet service provider**.

Every claim in the Round 1 submission is checked against the prototype in
**[docs/ROUND1_CLAIMS_CHECK.md](docs/ROUND1_CLAIMS_CHECK.md)**, generated from the
measured results and the code's own constants.

### The rules the code enforces, not just documents

- A simulated policy application reports `SIMULATED`. `APPLIED` is returned only
  after a verified read-back of real Linux queue discipline state, and a test
  asserts the simulator never produces it.
- `LIVE` is refused with an explanation unless a laboratory agent is configured,
  reachable and enabled. In `REPLAY`, a recorded `APPLIED` is shown as recorded
  rather than applied now, and a replay cannot be changed.
- Model 1 reports calibrated probabilities; below a 0.45 top-class probability its
  decision is `UNKNOWN` and the flow is treated conservatively.
- A deterministic rule set produces a class, not a probability. The confidence
  column reads "rule-based" rather than showing a number nothing computed.
- A person can correct a flow's class. The correction is labelled
  `USER_CORRECTION`, and the model is never changed by it.
- The emulated bottleneck rate is never published as a measurement. The capacity
  estimator has to discover it from delivered rate and delay.

---

## Metric definitions

Defined once and used everywhere, because interchanging them quietly is how
performance claims stop meaning anything.

| Term | Definition |
|---|---|
| **Round-trip time** | Probe round-trip time. Not one-way application latency. |
| **Added delay under load** | Loaded round-trip time minus the idle baseline, same probe method. |
| **Jitter** | Packet delay variation: the exponentially weighted moving average of the absolute difference between consecutive probe round-trip times. |
| **Packet loss** | Dropped packets over offered packets for the interval. |
| **Throughput** | Measured delivered bits per second. |
| **Queue depth** | Read from the Linux queue discipline in `LIVE`; simulator queue state in `SIMULATION`, labelled as such. |
| **Jain's fairness index** | Computed across comparable flows only — same class, same service entitlement — over bytes delivered during the run. |

---

## Testing

707 tests run on any machine, plus the laboratory suite on Linux.

```bash
npm run check          # everything
npm run test:api       # 544 backend tests
npm run test:web       # 163 frontend tests
```

The laboratory has its own suite, on a Linux host:

```bash
cd lab
.venv/bin/python -m pytest -m "not laboratory"            # validation, interface, watchdog logic
sudo .venv/bin/python -m pytest tests/test_laboratory.py  # real kernel, including fault injection
```

The backend suite covers the simulator's physics and determinism, each control
component, the Safety Guard's rejections, verification and rollback, the
experiment lifecycle and the API contract. The laboratory suite injects real
faults on the real kernel: heartbeat silence, a read-back mismatch, a transient
and a persistent `tc` error part-way through an apply, and shaping left behind by
an earlier agent.

---

## Documentation

| | |
|---|---|
| Five-minute guide for judges | [docs/JUDGES.md](docs/JUDGES.md) |
| All measured results | [docs/RESULTS.md](docs/RESULTS.md) |
| Model 1 and Model 2 reports | [docs/MODEL_1_REPORT.md](docs/MODEL_1_REPORT.md), [docs/MODEL_2_REPORT.md](docs/MODEL_2_REPORT.md) |
| Measured on a **real** link, not the simulator | [docs/HARDWARE_RESULTS.md](docs/HARDWARE_RESULTS.md) |
| Real router test (gateway on a home network) | [docs/REAL_ROUTER_TEST.md](docs/REAL_ROUTER_TEST.md) |
| Architecture and packet flow | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| Safety and security boundary | [docs/SAFETY_SECURITY.md](docs/SAFETY_SECURITY.md) |
| Implementation status, honestly tracked | [docs/IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md) |
| Round 1 claims, checked against the code | [docs/ROUND1_CLAIMS_CHECK.md](docs/ROUND1_CLAIMS_CHECK.md) |
| Abbreviations spelled out | [docs/GLOSSARY.md](docs/GLOSSARY.md) |

---

<div align="center">

Released under the [MIT licence](LICENSE).
Third-party licences in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

**[▶ Open the live dashboard](https://tata-s4.onrender.com)**

</div>
