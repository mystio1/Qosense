# QoSense

An adaptive, intent-aware home Quality of Service (QoS) engine.
**Problem statement:** Case Study 3.

## ▶ Try it now — https://tata-s4.onrender.com

**No installation. Opens on a phone or a laptop.** The dashboard is live; press
**▶ Start** on *Run a scenario* and watch the controller work. The first load may
take up to a minute, because the host sleeps when idle.

Prefer to read first? `docs/JUDGES.md` is a five-minute guide.

---

### The problem, measured

A greedy download against an emulated 100 Mbps link with an 18 ms base
round-trip time. Measured by `ping` and the Linux kernel's own queue counters,
not estimated:

| | round-trip time | added delay | jitter | queue |
|---|---|---|---|---|
| Idle | 18.34 ms | — | — | 0 packets |
| Download, no QoS | **311.09 ms** | +292.75 ms | 51.95 ms | 302 packets |
| Download, QoSense | **18.41 ms** | +0.07 ms | 0.25 ms | 10 packets |

That is a call or a game going from unusable to unaffected while a large
download runs. The queue did not vanish — it moved from the provider's buffer,
which the gateway cannot touch, into the gateway's own, where it can be kept
short. Reproduce it with `lab/scripts/demo_before_after.py`.

---

QoSense observes network flow behaviour without reading application content,
estimates how much of the link is usable, selects a bounded and fair policy,
applies it, and then measures whether the result actually improved anything.
If it did not, it puts the previous configuration back.

**What this repository currently is.** A working engineering prototype with
two data modes. `SIMULATION` runs a deterministic simulator entirely in
process. `LIVE` runs the same controller against an isolated Linux testbed of
network namespaces, applying **real traffic control** and confirming every
change by reading the kernel's own state back. The live dashboard above is
backed by that same laboratory, running on an Ubuntu host that builds its
testbed and starts its agent automatically at boot.

**Model 1 status.** A LightGBM classifier trained on QoSense's own window
features (simulated households only) runs in Modes 3 and 4, in SIMULATION and
LIVE alike. It beats the deterministic rules on held-out simulated data
(macro-F1 0.979 against 0.753) and on real laboratory windows it never saw
(0.823 against 0.587, on laboratory generators that behave like real
streaming and web traffic). Better
labels do not yet give uniformly better QoS: see `docs/RESULTS.md`. See
[Honest status](#honest-status) and `docs/MODEL_1_REPORT.md`.

**Model 2 status.** A LightGBM congestion predictor trained on 105 laboratory
runs passed its offline tests (`docs/MODEL_2_REPORT.md`). In the 10-seed
laboratory comparison, Mode 4 (Models 1 + 2) did not beat Mode 3 on the
worst-moment delay of calls and games, so by the rule agreed beforehand
QoSense ships Mode 3. Mode 4 stays selectable and replayable, labelled with
that verdict.

### Where the evidence is

Every number above is generated from the repository, not typed into it.

| | |
|---|---|
| Measured results, all modes | `docs/RESULTS.md` |
| What each claim does **not** cover | [Honest status](#honest-status) |
| Model 1 and Model 2 reports | `docs/MODEL_1_REPORT.md`, `docs/MODEL_2_REPORT.md` |
| Reproduce the headline result | `lab/scripts/demo_before_after.py` |
| Measured on a **real** link, not the simulator | `docs/HARDWARE_RESULTS.md` |
| Real public datasets replayed | **Real data** page in the dashboard |

Two of the four laboratory tests replay published datasets rather than invented
traffic: a 4G LTE trace and an encrypted application-traffic capture, both
CC BY 4.0 and cited on that page.

---

## Quick start

Requires Node.js 20 or newer and Python 3.11 or newer. The versions this was
developed against are Node 22.17 and Python 3.12.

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

Then open the address Vite prints, normally <http://localhost:5173>.

With both set up, the root scripts run them together:

```bash
npm install            # installs the small root tooling only
npm run dev            # starts the API and the dashboard side by side
npm run check          # lint, type check and the full test suite
```

Copy `.env.example` to `.env` to change ports or bounds. The defaults need no
configuration.

### What to do first

Judges and first-time visitors: start with `docs/JUDGES.md`, a five-minute guide.

1. Open the dashboard on **Start here**. It shows the measured laboratory
   result and two buttons: **The problem** (a recorded run without QoS) and
   **QoSense fixes it** (the same test with QoSense). Both are real laboratory
   runs played back, labelled `REPLAY`.
2. Open **Results** to compare every mode in each scenario, with a replay for
   each.
3. To run something yourself, go to **Run a scenario**, keep the default
   scenario (*Disc image download during a work call*), choose a mode and press
   **▶ Start**. Without a laboratory it runs on the simulator,
   labelled `SIMULATION`.
4. Watch the **Network Overview**. For the first twenty seconds the link is
   quiet. Then the bulk transfer starts, the queue beside the gateway fills and
   round-trip time climbs past 100 ms. The controller picks a profile, the
   Safety Guard checks it, shaping is installed and the queue drains. The
   verification step shows the before-and-after measurement that justified
   keeping it.
5. Run the same scenario in **Mode 1 · No QoS** and compare. That difference
   is the point of the project, and it is measured rather than asserted.

With the laboratory agent running, one command runs a case-study scenario in
every comparison mode on real Linux traffic control and prints the measured
medians:

```bash
QOSENSE_LAB_AGENT_TOKEN=... ./demo.sh iso_during_call   # or bottleneck_drop, three_streams_gaming
```

To reproduce every published number in one command (all scenarios and modes,
10 repeats plus A/A noise runs, then every report regenerated; about six
hours):

```bash
QOSENSE_LAB_AGENT_TOKEN=... ./benchmark.sh
```

---

## Repository layout

```
backend/                FastAPI service, simulator and control plane
  app/domain/           Typed schemas shared by every layer
  app/simulation/       Deterministic scenario simulator
  app/control/          M1 observer, M2 classifier, M3A capacity, M3B predictor,
                        M4 policy engine, Safety Guard, M5 enforcement,
                        M6 verification and watchdog, intent leases
  app/runtime/          Event bus and experiment orchestration
  app/api/              REST and WebSocket surface
  tests/                unit, integration and contract tests
frontend/               React, TypeScript and Vite dashboard
  src/scene/            Three-dimensional topology and its 2D fallback
  src/panels/           The engineering panels of the decision pipeline
  src/pages/            The eight pages
  src/store/            Normalised event and metric state
lab/                    Isolated Linux testbed and the privileged agent
  agent/                Topology, enforcement, measurement, scenarios, service
  tests/                129 tests (18 need root on Linux)
docs/                   Specifications (read these before changing behaviour)
references/             Case study, proposal and the approved visual reference
```

The laboratory is documented separately in [lab/README.md](lab/README.md),
including how to run it and the safety boundary it enforces.

---

## How it works

![QoSense architecture: devices, edge gateway, emulated network, privileged laboratory agent, control and analytics, data and user interface](docs/architecture.svg)

QoSense is released under the [MIT licence](LICENSE). Third-party licences are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

**Measured results** (real laboratory, repeated, and simulation) are in [docs/RESULTS.md](docs/RESULTS.md), generated from the result files.

### The decision path

```
flows ─▶ M1 observer ─▶ feature window ─▶ M2 classifier ─┐
                                                          ├─▶ M4 policy engine
link measurements ─▶ M3A capacity estimator ──────────────┤        │
                  └▶ M3B congestion predictor (advisory) ─┘        ▼
                                                            Safety Guard
                                                                   │
                                                     ┌─────────────┴────────────┐
                                                 rejected                   accepted
                                                     │                          ▼
                                            keep safe state            M5 enforcement
                                                                       (snapshot, apply,
                                                                        read back)
                                                                                │
                                                                                ▼
                                                                        M6 verification
                                                                                │
                                                              ┌─────────────────┴────────┐
                                                          acceptable                 degraded
                                                              │                          ▼
                                                        keep policy                  rollback
```

### The simulator is one coupled model

Every number in `SIMULATION` mode comes out of a single per-tick state update,
so the charts, the panels and the three-dimensional scene cannot contradict
each other. Queue growth is offered load minus service rate, queueing delay is
backlog divided by link rate, and round-trip time is the idle path delay plus
the queueing delay of both directions. Greedy flows are congestion controlled,
which is what makes a bulk transfer fill an unmanaged buffer and produce the
bufferbloat the project exists to address.

The same scenario, parameters and seed always produce the same run, regardless
of wall-clock timing or animation frame rate.

### Two things worth knowing about the design

**The shaper follows the controller's class, not the generator's.** When the
classifier mislabels a flow, the data plane treats it as the wrong class and
the consequence is measured. If the simulator shaped by ground truth, a
misclassification would cost nothing and comparing a rule set against a model
would measure nothing.

**Classification leads with packet size, not byte rate.** Byte rate is the
obvious discriminator and the wrong one to lean on, because the shaper controls
it: throttle a class and its measured rate falls, which can reclassify it
downward, which throttles it further. Packet size and duty cycle are set by the
application rather than by how much capacity it was granted, so they stay
stable under shaping.

---

## Honest status

This is the part worth reading carefully before the dashboard is shown to
anyone.

| Capability | Status | Evidence |
|---|---|---|
| Deterministic simulator | Implemented and tested | `backend/tests/test_simulation_engine.py` |
| M1 flow observer and feature windows | Implemented (simulation) | `app/control/observer.py` |
| M2 classification, deterministic rules | Implemented and tested | `tests/test_control_plane.py::TestRuleClassifier` |
| M2 classification, **Model 1** | Implemented and tested, trained on simulation only | `tests/test_model1.py`, `docs/MODEL_1_REPORT.md` |
| M3A usable-capacity estimator | Implemented and tested | `tests/test_control_plane.py::TestCapacityEstimator` |
| M3B **Model 2** congestion predictor | Trained and tested; measured in the lab, **not kept** (Mode 4 did not beat Mode 3) | `docs/MODEL_2_REPORT.md`, `docs/RESULTS.md`, `tests/test_model2_integration.py` |
| M4 policy engine with scored candidates | Implemented and tested | `tests/test_control_plane.py::TestPolicyEngine` |
| Safety Guard | Implemented and tested | `tests/test_control_plane.py::TestSafetyGuard` |
| M5 enforcement, **simulated** | Implemented and tested | reported as `SIMULATED`, never `APPLIED` |
| M5 enforcement, **real Linux traffic control** | Implemented and tested | HTB + FQ-CoDel with IFB download path; `lab/tests/test_laboratory.py` |
| Isolated Linux testbed | Implemented and tested | four namespaces, netem bottleneck, resettable |
| Privileged laboratory agent | Implemented and tested | allow-listed operations, token authentication, audit log |
| M6 verification and rollback | Implemented and tested | `tests/test_control_plane.py::TestVerification` |
| Independent watchdog | Implemented and fault-injection tested | in the laboratory agent (`lab/agent/watchdog.py`); a killed controller is replaced by a verified safe profile, see `docs/RESULTS.md` |
| Temporary intent leases | Implemented and tested | server-side expiry |
| Dashboard, 3D scene, eight pages | Implemented and tested | `frontend/src/test/` |
| `LIVE` data mode | Implemented | offered only when an agent is reachable and enabled |
| `REPLAY` data mode | Implemented and tested | plays back a recorded LIVE run, read-only; `tests/test_replay.py` |
| Real-world conditions (4G traces, M-Lab India, FCC US DSL, recorded app traffic) | Measured LIVE, 72 runs | `docs/RESULTS.md` (real-world section), `backend/tests/test_real_world_links.py`, `lab/tests/test_packet_replay.py` |
| Voice call quality (MOS, ITU-T G.107 E-model) | Implemented and tested; computed for every LIVE run | `backend/evaluation/mos.py`, `tests/test_mos.py` |
| Router-style marking (nftables connection marks + `tc` `fw` filters) | Implemented and tested; optional, off by default | `lab/agent/marking.py`, `lab/tests/test_marking.py`, `backend/evaluation/results/marking_smoke.json` |
| Packet-header second opinion, Model 1 version 2, capacity-estimator floor | Tested, **not shipped**: none improved on the shipped version | `docs/IMPLEMENTATION_STATUS.md` |

Every claim and target in the Round 1 submission is checked against the
prototype in [docs/ROUND1_CLAIMS_CHECK.md](docs/ROUND1_CLAIMS_CHECK.md),
generated from the measured results and the code's own constants.

The rules the code actually enforces, not just documents:

- A simulated policy application reports `SIMULATED`. `APPLIED` is returned
  only after a verified read-back of real Linux queue discipline state, and a
  test asserts the simulator never produces it.
- `LIVE` is refused with an explanation unless a laboratory agent is
  configured, reachable and enabled. `REPLAY` plays back a recorded laboratory
  run: every value is relabelled `REPLAY`, a recorded `APPLIED` is shown as
  recorded rather than applied now, and a replay cannot be changed.
- Model 1 reports calibrated probabilities; below a 0.45 top-class
  probability its decision is `UNKNOWN` and the flow is treated
  conservatively. Model 2 reports `NOT_CONFIGURED` and Mode 4 is marked
  degraded.
- A person can correct a flow's class. The correction is labelled
  `USER_CORRECTION`, the classifier's own answers are kept beside it as review
  labels, and the model is never changed by it.
- A deterministic rule set produces a class, not a probability. The confidence
  column reads "rule-based" rather than showing a number nothing computed.
- An unmeasured value renders as an em dash, never as zero.
- The emulated bottleneck rate is never published as a measurement. The
  capacity estimator has to discover it from delivered rate and delay, which is
  what makes the bottleneck-drop scenario a real test of it.

### Measured results

**Real Linux laboratory.** A greedy download against a 100 Mbps emulated link
with an 18 ms base round-trip time, measured by `ping` and the kernel's own
queue counters:

| | round-trip time | added delay | jitter | bottleneck queue |
|---|---|---|---|---|
| Idle | 18.34 ms | - | - | 0 packets |
| Bulk download, no shaping | 311.09 ms | +292.75 ms | 51.95 ms | 302 packets |
| Bulk download, shaped | 18.41 ms | +0.07 ms | 0.25 ms | 10 packets |

The queue did not disappear; it moved out of the provider's buffer, which the
gateway cannot manage, into the gateway's own Fair Queuing Controlled Delay
queue, which it can. Reproduce with
`sudo .venv/bin/python lab/scripts/demo_before_after.py`.

**Repeated, all three case-study scenarios.** The final batch (7 December
2026) is 240 real laboratory runs in one interleaved session on the final code:
3 scenarios × 7 arms (no QoS, fixed FQ-CoDel, rules, Model 1, Model 1 + 2,
fixed CAKE, CAKE + cake-autorate) × 10 seeds, plus 30 repeat runs that measure
the testbed's own noise. Medians and ranges are in
[docs/RESULTS.md](docs/RESULTS.md), generated from the result files; 135 paired
simulation runs are there too. Every QoS arm cuts median added delay by more
than 95% against no QoS on a steady link. On a steady link, fixed CAKE and fixed
FQ-CoDel have the lowest 95th-percentile delay; they never recover from the
100 to 20 Mbps drop, while QoSense recovers in every run (about 6 s, 95th
percentile 24.5 ms, against 104 ms for CAKE + cake-autorate). Model 1 classifies
far better than the rules (98% / 75% / 63% against 86% / 68% / 38%), but **it
does not lower delay**: the rules had the lower 95th percentile on the
disc-image download and after the drop. Re-adapting within 5 s of a speed drop
is just missed (5.7–6.0 s). Each result file records the controller code it
measured, and [docs/ROUND1_CLAIMS_CHECK.md](docs/ROUND1_CLAIMS_CHECK.md)
computes every verdict from it.

**Fault injection.** A LIVE controller process killed mid-run is replaced by a
verified known-safe profile within 2.5 s by the laboratory agent's watchdog;
an agent restarted with a policy installed removes it at start-up. See
`docs/RESULTS.md`.

Delay-sensitive traffic is protected and the bulk transfer still makes
progress. These are laboratory emulations, not measurements of a real Internet
service provider connection.

---

## Metric definitions

Defined once and used everywhere, because interchanging them quietly is how
performance claims stop meaning anything.

- **Round-trip time** — probe round-trip time. Not one-way application latency.
- **Added delay under load** — loaded round-trip time minus the idle baseline,
  measured with the same probe method.
- **Jitter** — packet delay variation: the exponentially weighted moving
  average of the absolute difference between consecutive probe round-trip
  times.
- **Packet loss** — dropped packets over offered packets for the interval.
- **Throughput** — measured delivered bits per second.
- **Queue depth** — simulator queue state here, clearly labelled; read from the
  Linux queue discipline once a laboratory agent is connected.
- **Jain's fairness index** — computed across comparable flows only, meaning
  flows in the same class with the same service entitlement, over bytes
  delivered during the run.

---

## Safety boundary

The browser is untrusted and the API is not a privileged shell. There is no
endpoint that accepts a shell command, a queue discipline string or an
interface name, and a test asserts the published API surface contains none.

Privileged Linux networking lives behind a separate agent, reachable only
through authenticated, allow-listed, typed operations. The `LabAgentEnforcer`
in `app/control/lab_enforcer.py` is that boundary. It refuses every request
unless an agent URL, a token and the live-enforcement flag are all configured
and the agent answers. `docs/SAFETY_SECURITY.md` has the full model.

---

## Testing

```bash
npm run check          # everything
npm run test:api       # backend tests
npm run test:web       # frontend tests
```

The laboratory has its own suite, on a Linux host:

```bash
cd lab
.venv/bin/python -m pytest -m "not laboratory"          # validation, interface, watchdog logic
sudo .venv/bin/python -m pytest tests/test_laboratory.py  # real kernel, including fault injection
```

The backend suite covers the simulator's physics and determinism, each control
component, the Safety Guard's rejections, verification and rollback, the
experiment lifecycle and the API contract. The frontend suite covers the store
reducer, the formatting rules, particle aggregation, the panels and a
whole-application smoke test that walks every page.

---

## Next phases

Phases 2 to 7 are described in `docs/IMPLEMENTATION_PLAN.md`, and the Round 1
and Round 2 split is in `docs/ROUND_BOUNDARY.md`. In short:

1. **Phase 2** — Ubuntu namespace laboratory, real measurements. **Done.**
2. **Phase 3** — real traffic control enforcement, snapshot, read-back,
   rollback and an independent watchdog. **Done**, including fault injection
   with real processes.
3. **Phase 4** — train and integrate Model 1, then compare Mode 2 with Mode 3.
   **Done** in simulation and on the laboratory; see `docs/RESULTS.md`.
4. **Phase 5** — define the congestion event and horizon, train Model 2, then
   compare Mode 3 with Mode 4.
5. **Phases 6 and 7** — the full experiment matrix and deployment. Replay mode
   is **done**.
