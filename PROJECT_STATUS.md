# QoSense — Project Status

**Last updated:** 3 December 2026
**Competition:** Tata Elxsi TELIPORT Season 4, Case Study 3 (Adaptive QoS Engine for Mixed Home Broadband Traffic)
**Where we are:** Round 1 (idea presentation) is cleared. We are now building the working prototype for the next evaluation, competing against 12 teams for 1st or 2nd place.

This page is a plain summary. For details, see `docs/IMPLEMENTATION_STATUS.md` (full evidence), `docs/RESULTS.md` (measured numbers) and `ROUND_MAPPING.md` (what each round needs).

---

## 1. One-line status

The full QoS (Quality of Service) control loop works end to end, both in simulation and on a real Linux lab. The AI traffic classifier (Model 1) is trained, integrated and measurably beats the rule-based approach on real lab traffic. Still missing: watchdog fault-injection tests, replay mode, a public link and public repository, and Model 2 (Round 2).

---

## 2. What is done

### 2.1 Dashboard (frontend)
- React + TypeScript + Vite dashboard in the Deep Teal & Bronze design.
- 3D network topology (React Three Fiber) that animates real system events.
- Start, stop and reset controls connected to the backend.
- Every screen shows its data mode clearly: `SIMULATION` or `LIVE`.
- Live traffic table, decision trace, policy view and experiment results.
- Users can correct a wrongly classified flow; the correction is shown with a "Corrected" badge.
- Model 2 is shown as `PLANNED FOR ROUND 2`, not as working.

### 2.2 Backend and experiments
- FastAPI service with typed REST (Representational State Transfer) endpoints and a WebSocket event stream.
- Experiment runner with IDs, seeds, timestamps, event logs and report export.
- Three named scenarios from the case study:
  1. Large ISO (disc image) download during a work video call.
  2. Bandwidth drop from 100 Mbps to 20 Mbps.
  3. Three TVs streaming plus online gaming.
- A simulator with realistic queue physics (a gateway queue plus a provider queue).

### 2.3 Control loop (deterministic, explainable)
- **Capacity estimator:** measures usable bandwidth from delivered rate and delay. It backs off when delay rises and probes upward carefully. It never reads the hidden lab bottleneck setting.
- **Policy engine:** a rule-based state machine with named actions (protect, limit bulk, rebalance, keep current). It has priority floors, fairness limits and caps so that no single class can take everything.
- **Safety Guard:** blocks unsafe or too-fast changes, enforces hold times and checks that capacity data is fresh.
- **User intent:** a user can ask to prioritise a device for a limited time (a lease that expires automatically).

### 2.4 Real Linux lab (Ubuntu in WSL2)
- Isolated network namespaces, virtual Ethernet links and an emulated bottleneck (`netem`).
- Real shaping in both directions: HTB (Hierarchical Token Bucket) classes with FQ-CoDel (Fair Queuing with Controlled Delay) queues; download shaping through IFB (Intermediate Functional Block).
- A privileged lab agent that only accepts predefined, validated profiles. There is no shell or command path from the browser or API, and the agent uses token authentication, loopback-only binding and an audit log.
- Every change follows snapshot → apply → read back → roll back if mismatched. `APPLIED` is shown only after the kernel state is read back and matches.
- Realistic traffic generators: video streams download a few seconds at a time and then pause, and web traffic comes in short bursts of small packets.

### 2.5 Model 1 — AI traffic classifier (LightGBM)
- Trained on simulated households. It classifies flows into broad classes plus `unknown`; it does not claim exact app identification.
- Held-out evaluation with macro-F1, per-class precision/recall and a confusion matrix (`docs/MODEL_1_REPORT.md`).
- On real lab traffic it has never seen: **macro-F1 0.823 vs 0.587 for rules**.
- Calibration was tested; temperature scaling gave no gain, so none is applied.

### 2.6 Measured results (27 real-lab runs, medians of 3 repeats)

| Scenario | No QoS | Rules (Mode 2) | AI (Mode 3) |
|---|---|---|---|
| ISO during call: median added delay | 281 ms | 0.51 ms | **0.17 ms** |
| ISO during call: 95th-percentile delay | 353 ms | 12.6 ms | **4.4 ms** |
| Bandwidth drop: recovery time | never recovers | 21.0 s | **17.6 s** |
| Three TVs + gaming: median added delay | 82 ms | 2.6 ms | **0.40 ms** |
| Classification accuracy (per scenario) | — | 83% / 69% / 37% | **99% / 89% / 72%** |

**Costs, reported honestly:**
- QoS lowers the bulk download volume. In the ISO scenario: 1,010 MB with no QoS, 620 MB with rules and 328 MB with AI.
- In the three-TV scenario, streams get 72% (rules) and 64% (AI) of their planned rate, against 90% without QoS.

Other evidence:
- 135 paired simulation runs (`npm run compare:sim`).
- CPU (Central Processing Unit) overhead: 0.27% of one core for rules and 0.52% for Model 1.

### 2.7 Tests and documentation
- **Tests passing:** 232 backend, 40 frontend, 131 lab (113 without root + 18 with root on real Linux traffic control).
- **Documentation:** README, architecture diagram (`docs/architecture.svg`), generated results and Model 1 reports, lab guide, licence (MIT) and third-party notices.

---

## 3. Current state of the project

| Area | State |
|---|---|
| Simulation mode | Working and tested |
| Live mode on the real lab | Working and tested |
| Mode 1 (No QoS) | Working |
| Mode 2 (Rules) | Working |
| Mode 3 (Model 1 AI) | Working; better than rules on real traffic |
| Mode 4 (Model 1 + Model 2) | Not started (Round 2) |
| Git | Pushed to the team repository `github.com/mystio1/wifi-wala` (private) on 3 December 2026 |
| Deployment | **Not done, by decision.** Deploy only after the whole project is complete. |

---

## 4. What is remaining

### 4.1 Still needed for the Round 1 acceptance gate

| # | Item | Why it matters | Status |
|---|---|---|---|
| 1 | **Watchdog fault-injection tests** | The gate requires tested watchdog recovery. The watchdog is tested only on its own, not against a real failure. | Not started |
| 2 | **Replay mode** | The public site cannot reach the private lab, so judges need a clearly labelled `REPLAY` of real recorded runs. | Not started |
| 3 | **Public GitHub repository** | The gate requires public source code with setup steps. | Repository exists (`mystio1/wifi-wala`) but is private; make it public before submission |
| 4 | **Public dashboard URL** | The gate requires a link that opens from another network. | Parked until the project is complete |
| 5 | **Demo steps in the README** | A short, repeatable demo script for judges. | Partly done |

### 4.2 Round 2 work

| # | Item | Status |
|---|---|---|
| 1 | **Model 2: congestion predictor** (LightGBM binary). Define the congestion event and the prediction horizon, build the dataset without future-data leakage, then train, calibrate and evaluate it. | Not started |
| 2 | **Mode 4** (Model 1 + Model 2), and measuring Mode 3 vs Mode 4 | Not started |
| 3 | Expanded safety: partial-apply, failed read-back and heartbeat-loss tests; recovery-time measurement; stale prediction handling | Not started |
| 4 | Tune policy weights on held-out experiments | Not started |
| 5 | More scenarios, seeds and held-out combinations; uncertainty intervals | Partly done (3 scenarios × 3 repeats) |
| 6 | CAKE queue benchmark | Blocked: CAKE is not available on this WSL kernel |
| 7 | Hardening: API-to-agent encryption, rate limits, IPv6, deployment guide | Not started |

### 4.3 Additions from the Round 2 Technical Recommendation PDF

The PDF (`QoSense_Round2_Technical_Recommendation_Rev2.pdf`) agrees with our roadmap. It adds detail and one bug we had missed. Its packet-capture task is **not needed**: Model 1 already works on flow windows. Full text in `ROUND_MAPPING.md`.

| # | Item | Status |
|---|---|---|
| 1 | **Hidden-measurement bug:** in LIVE mode the controller sees the hidden lab queue, and "offered" is copied from "served" (`backend/app/lab/source.py`). Fix first. | Not started; confirmed in code on 3 December 2026 |
| 2 | Exact labelling recipe: congestion starts at the first bad second; everything after it is excluded | Not started |
| 3 | Two separate data tables: what the controller sees (inputs) and hidden lab measurements (labels only) | Not started |
| 4 | Simple rule-based early warning as the baseline Model 2 must beat | Not started |
| 5 | Choose the warning time from our measured reaction time (alarm → verified `APPLIED`) | Not started |
| 6 | Comparison rules: at least 10 seeds per scenario; drop Model 2 if Mode 4 does not beat Mode 3 | Not started |
| 7 | Two extra Safety Guard checks: `prediction_valid` and `preemptive_budget` | Not started |
| 8 | Align the Round 1 poster, docs and config values | Not started |

### 4.4 Known weaknesses to keep in mind
- Model 1 is trained only on simulation. Streaming is still often mistaken for bulk while a large download is running (recall 0.444).
- Policy weights are reasonable but not yet tuned on held-out data.
- QoS trades some bulk download volume for low delay.
- Only 3 repeats per scenario so far.
- The lab runs inside WSL2 on a laptop, not on a real home router.

Full list: "Known limitations and risks" in `docs/IMPLEMENTATION_STATUS.md`.

---

## 5. Suggested order for next work

1. Fix the hidden-measurement bug (PDF item 1); everything for Model 2 depends on it.
2. Watchdog fault-injection tests (closes a Round 1 gate item).
3. Align poster, docs and config (PDF item 8).
4. Replay mode (needed before any public link).
5. Model 2 and Mode 4 (Round 2), following PDF items 2–7.
6. When the project is complete: make the repository public and deploy.
