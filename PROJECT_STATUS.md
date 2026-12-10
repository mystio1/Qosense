# QoSense — Project Status

**Last updated:** 9 December 2026
**Competition:** Tata Elxsi TELIPORT Season 4, Case Study 3 (Adaptive QoS Engine for Mixed Home Broadband Traffic)
**Where we are:** Round 1 (idea presentation) is cleared. We are now building the working prototype for the next evaluation, competing against 12 teams for 1st or 2nd place.

This page is a plain summary. For details, see `docs/IMPLEMENTATION_STATUS.md` (full evidence), `docs/RESULTS.md` (measured numbers) and `ROUND_MAPPING.md` (what each round needs).

---

## 1. One-line status

The full QoS (Quality of Service) control loop works end to end, both in simulation and on a real Linux lab. The AI traffic classifier (Model 1) is trained, integrated and classifies real lab traffic far better than the rule-based approach (98% against 86% on the call scenario); on delay the rules do as well or better, and the Results page says so. Watchdog fault injection and replay mode are done. Model 2 (the congestion predictor) is trained on 105 lab runs and passed its offline tests, but in the 10-seed lab comparison Mode 4 did not beat Mode 3, so by our agreed rule QoSense ships Mode 3 and says so on the Results page. A fixed FQ-CoDel baseline beats every adaptive mode on a steady link but never recovers from a speed drop; that trade-off is now measured and shown. CAKE, the queue many home routers ship, is now measured too (fixed, and with the open-source cake-autorate): it also wins on a steady link, but on the speed drop QoSense keeps calls and games far better (95th-percentile delay 24.5 ms against 104 ms, recovered in 10 of 10 runs against 6 of 10; final batch of 7 Dec 2026, all modes on the shipped code). Since then: real-world LIVE runs, a voice call quality score and optional router-style marking (section 2.8). Still missing: a public link.

---

## 2. What is done

### 2.1 Dashboard (frontend)
- React + TypeScript + Vite dashboard, in the visual direction recorded in
  `docs/design/DESIGN_REFERENCE.md` and specified in `docs/UI_SPEC.md`. Four
  routed pages with working back-button, reload and shareable links.
- 3D network topology (React Three Fiber) that animates real system events.
- Start, stop and reset controls connected to the backend.
- Every screen shows its data mode clearly: `SIMULATION`, `LIVE` or `REPLAY`.
- Live traffic table, decision trace, policy view and experiment results.
- Users can correct a wrongly classified flow; the correction is shown with a "Corrected" badge.
- Start here and Results pages show the measured lab results and one-click replays of real lab runs; Model 2's verdict is shown in plain words.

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

### 2.6 Measured results (final batch, 7 Dec 2026: 210 real-lab runs = 3 scenarios × 7 arms × 10 seeds, plus 30 A/A noise runs; one interleaved batch on the shipped code; medians)

| Scenario | No QoS (Mode 1) | Fixed FQ-CoDel (baseline) | Rules (Mode 2) | AI (Mode 3, shipped) | AI + Model 2 (Mode 4) |
|---|---|---|---|---|---|
| ISO during call: median added delay | 282 ms | 1.26 ms | **0.33 ms** | 1.40 ms | 1.38 ms |
| ISO during call: 95th-percentile delay | 351 ms | **2.8 ms** | 6.1 ms | 10.4 ms | 7.9 ms |
| Bandwidth drop: median added delay | 436 ms | 358 ms | **0.53 ms** | 1.23 ms | 1.10 ms |
| Bandwidth drop: 95th-percentile delay | 701 ms | 676 ms | **8.5 ms** | 24.5 ms | 24.4 ms |
| Bandwidth drop: recovery time | never (10 of 10) | never (10 of 10) | **5.7 s** | 6.0 s | 5.7 s |
| Three TVs + gaming: median added delay | 80 ms | 2.3 ms | 2.5 ms | **0.48 ms** | 0.56 ms |
| Three TVs + gaming: 95th-percentile delay | 126 ms | **5.4 ms** | 19.0 ms | 18.9 ms | 17.3 ms |
| Call and game packet loss (drop scenario) | 0.99% | 0.49% | **0.02%** | 0.03% | **0.02%** |
| Classification accuracy (ISO / drop / three TVs) | — | — | 86% / 68% / 38% | **98%** / **75%** / **63%** | 98% / 72% / 63% |
| ISO bulk download volume | 1,084 MB | 803 MB | 537 MB | 748 MB | 662 MB |
| Voice call quality, MOS 1–5 (ISO / drop) | 2.84 / 1.04 | 4.40 / 1.19 | 4.40 / 4.40 | 4.40 / 4.39 | 4.40 / 4.39 |

**Testbed noise (A/A):** Mode 3 run twice on the same seed differs in 95th-percentile delay by a median of 1.9 ms (ISO), 10.0 ms (drop) and 6.3 ms (three TVs); the largest differences were 3.4, 24.5 and 27.4 ms. Gaps smaller than that are noise.

**What this shows, honestly:**
- Every QoS arm cuts median added delay by more than 95% against no QoS while the link is steady.
- **The fixed FQ-CoDel baseline is the one to beat on a steady link.** It has the lowest 95th-percentile delay in both steady scenarios (2.8 ms and 5.4 ms). QoSense's adaptive modes pay for probing the link: the capacity estimator probes a little above the real rate, and Mode 3 changes policy about 8–10 times a minute. A fix that capped probing was tried in its own batch and reverted (section 4.5).
- **Only the adaptive modes survive a speed drop.** The fixed baseline keeps shaping at 95 Mbps after the link falls to 20 Mbps and never recovers (676 ms). Modes 2–4 recover in every run, in about 6 s, and keep voice quality at MOS 4.4 against 1.2 for the fixed baseline.
- **AI against rules (Model 1 against Mode 2).** Model 1 classifies far better (98% / 75% / 63% against 86% / 68% / 38%). It does not give lower delay: the rules have the lower 95th-percentile delay on ISO (6.1 against 10.4 ms, beyond the typical noise) and after the drop (8.5 against 24.5 ms, beyond the typical noise); on three TVs they tie. Model 1 keeps more bulk download volume on ISO (748 against 537 MB) and gives streams slightly more after the drop (71% against 67% of plan), but less with three TVs (67% against 74%). So the measured gain from AI is classification accuracy, not delay.
- **Model 2 verdict, 10 paired seeds:** Mode 4 does not beat Mode 3 (no scenario's 95% interval excludes zero in Mode 4's favour), so Model 2 is not kept and QoSense ships Mode 3 (`docs/RESULTS.md`, Results page).
- Quality of Outcome for calls and games (RFC 10084, 0–100): 100 for every QoS arm on the steady scenarios; on the drop, 100 for Modes 2–4 and 0 for the fixed baseline and no QoS.
- Lab reliability: 1 of 241 runs was marked invalid (laboratory fault) and was measured again. Invalid runs are kept on record and excluded.

**CAKE baselines (same final batch).** CAKE (Common Applications Kept Enhanced) is the smart queue many home routers ship. It was measured fixed at 95% of plan, and with cake-autorate (an open-source script that moves CAKE's rate from its own delay pings; v3.2.2, default settings, installed separately). Because everything ran in one interleaved batch, these columns compare directly with the table above.

| Scenario | Fixed FQ-CoDel | AI (Mode 3) | Fixed CAKE | CAKE + cake-autorate |
|---|---|---|---|---|
| ISO during call: 95th-percentile delay | 2.8 ms | 10.4 ms | **1.6 ms** | 56.6 ms |
| Bandwidth drop: 95th-percentile delay | 676 ms | **24.5 ms** | 678 ms | 104 ms |
| Bandwidth drop: runs that recovered | 0 of 10 | **10 of 10** (6.0 s) | 0 of 10 | 6 of 10 |
| Bandwidth drop: call and game loss | 0.49% | **0.03%** | 0.60% | 1.95% |
| Bandwidth drop: Quality of Outcome (0–100) | 0 | **100** | 0 | 5 |
| Bandwidth drop: voice call quality (MOS 1–5) | 1.19 | **4.39** | 1.17 | 4.14 |
| Three TVs + gaming: 95th-percentile delay | 5.4 ms | 18.9 ms | 2.6 ms | **2.4 ms** |

- On a steady link CAKE is the best queue here, and QoSense's probing costs it 95th-percentile delay (the same gap as with fixed FQ-CoDel).
- On the speed drop QoSense is clearly better than both: fixed CAKE never adapts, and cake-autorate, with its defaults, settles around its own 30 ms delay target and also cut the upload rate (it measures round trips, so it cannot tell which direction is busy).
- cake-autorate was not tuned for this lab; tuned thresholds could do better. Full tables: `docs/RESULTS.md`, "CAKE baselines", and the Results page.
- Earlier batches (5 and 6 December) are kept as `mode_comparison_live_10seed.json` and `mode_comparison_live_cake_6dec.json`; their 95th-percentile medians agree with this batch within the testbed noise ; cake-autorate recovered from the drop in 1 of 10 runs then and 6 of 10 now.

**Fault injection (real processes):** a killed controller is replaced by a verified safe profile in 2.45 s; a restarted agent removes leftover shaping at start-up. Both pass.

Other evidence:
- 135 paired simulation runs (`npm run compare:sim`).
- CPU (Central Processing Unit) overhead: 0.27% of one core for rules and 0.52% for Model 1.

### 2.7 Tests and documentation
- **Tests passing (9 Dec 2026):** 543 backend, 81 frontend, 265 lab (run as root in WSL, including the tests on real Linux traffic control, CAKE, IPv6, packet replay and connection marking).

### 2.8 Added 7 to 9 December 2026
- **Real-world conditions, LIVE:** 72 runs on links and traffic taken from public data: UCC 4G traces (steady and fluctuating), M-Lab speed tests from India (median and lower quarter), the FCC's Measuring Broadband America DSL figures, and real recorded app traffic (Encrypted VPN dataset, replayed packet by packet). Results in `docs/RESULTS.md` and on the Results page.
- **Voice call quality (MOS, Mean Opinion Score):** every LIVE run is also scored 1 to 5 with the ITU-T G.107 E-model (`backend/evaluation/mos.py`), next to the RFC 10084 Quality of Outcome score.
- **Router-style marking (optional lab setting):** nftables connection marks with `tc` `fw` filters, as home-router firmware does (`lab/agent/marking.py`). Off by default; port filters stay the default. Kernel read-back covers the nftables rules, filters and `connmark` action.
- **Tested and not shipped:** a packet-header second opinion for `UNKNOWN` traffic (offline, two rounds), Model 1 version 2 (retrained with real recordings) and a capacity-estimator floor. Each was measured; none improved on the shipped 7 December version, so none ships. Details in `docs/IMPLEMENTATION_STATUS.md`.
- **Documentation:** README, architecture diagram (`docs/architecture.svg`), generated results and Model 1 reports, lab guide, licence (MIT) and third-party notices.

---

## 3. Current state of the project

| Area | State |
|---|---|
| Simulation mode | Working and tested |
| Live mode on the real lab | Working and tested |
| Mode 1 (No QoS) | Working |
| Baseline: fixed FQ-CoDel | Measured 5 Dec 2026 (10 seeds): best 95th-percentile delay on a steady link; never recovers from the speed drop |
| Baselines: fixed CAKE, CAKE + cake-autorate | Measured again in the final batch, 7 Dec 2026 (10 seeds): best on a steady link; on the speed drop fixed CAKE never recovers and cake-autorate holds about 100 ms at the 95th percentile, against 24.5 ms for Mode 3 |
| Mode 2 (Rules) | Working |
| Watchdog | Working in the lab agent; fault-injection tested |
| Mode 3 (Model 1 AI) | Working; classifies far better than rules; delay results mixed (see 2.6) |
| Replay | Working: 12 curated recorded lab runs in `backend/replays/` (every scenario × mode) |
| Mode 4 (Model 1 + Model 2) | Working and measured on 10 seeds (5 Dec 2026); did not beat Mode 3, so not the shipped mode |
| Git | Pushed to the team repository `github.com/mystio1/wifi-wala` (private); last push 7 December 2026 |
| Deployment | **Not done, by decision.** Deploy only after the whole project is complete. |

---

## 4. What is remaining

### 4.1 Still needed for the Round 1 acceptance gate

| # | Item | Why it matters | Status |
|---|---|---|---|
| 1 | **Watchdog fault-injection tests** | The gate requires tested watchdog recovery. | **Done 3 Dec 2026.** Watchdog moved into the lab agent; a killed controller is replaced by a verified safe profile in 2.45 s; see `docs/RESULTS.md` |
| 2 | **Replay mode** | The public site cannot reach the private lab, so judges need a clearly labelled `REPLAY` of real recorded runs. | **Done 3 Dec 2026.** Every LIVE run is recorded; the dashboard plays one back, labelled `REPLAY`, read-only |
| 3 | **Public GitHub repository** | The gate requires public source code with setup steps. | Repository exists (`mystio1/wifi-wala`) but is private; make it public before submission |
| 4 | **Public dashboard URL** | The gate requires a link that opens from another network. | Parked until the project is complete |
| 5 | **Demo steps in the README** | A short, repeatable demo script for judges. | **Done 3 Dec 2026.** README "What to do first", replay steps, and `./demo.sh <scenario>` |

### 4.2 Round 2 work

| # | Item | Status |
|---|---|---|
| 1 | **Model 2: congestion predictor** (LightGBM binary). Define the congestion event and the prediction horizon, build the dataset without future-data leakage, then train, calibrate and evaluate it. | **Done 4 Dec 2026.** Trained on 105 lab runs; passed its three offline tests once on held-out runs (`docs/MODEL_2_REPORT.md`): 8 of 20 onsets caught at 6.5 false alarms per hour, a median 2 s ahead |
| 2 | **Mode 4** (Model 1 + Model 2), and measuring Mode 3 vs Mode 4 | **Done 5 Dec 2026**: 10-seed lab comparison; Mode 4 did not beat Mode 3 (see item 6 below) |
| 3 | Expanded safety: partial-apply, failed read-back and heartbeat-loss tests; recovery-time measurement; stale prediction handling | **Done**: stale predictions are refused by the Safety Guard's `prediction_valid` check |
| 4 | Tune policy weights on held-out experiments | Not started |
| 5 | More scenarios, seeds and held-out combinations; uncertainty intervals | Partly done: 3 scenarios × 10 seeds published with A/A noise runs and bootstrap intervals for the Model 2 verdict (5 Dec 2026); more scenarios still to come |
| 6 | CAKE queue benchmark | **Done 6 Dec 2026**: fixed CAKE and CAKE + cake-autorate measured on 10 seeds in the real lab (see 2.6); the WSL kernel's CAKE module was built from Microsoft's kernel source (`lab/scripts/build-cake-module-wsl.sh`) |
| 7 | Hardening: API-to-agent encryption, rate limits, IPv6, deployment guide | IPv6 **done 7 Dec 2026** (see 4.4 item 8); the rest not started |

### 4.3 Additions from the Round 2 Technical Recommendation PDF

The PDF (`QoSense_Round2_Technical_Recommendation_Rev2.pdf`) agrees with our roadmap. It adds detail and one bug we had missed. Its packet-capture task is **not needed**: Model 1 already works on flow windows. Full text in `ROUND_MAPPING.md`.

| # | Item | Status |
|---|---|---|
| 1 | **Hidden-measurement bug:** in LIVE mode the controller saw the hidden lab queue, and "offered" was copied from "served" (`backend/app/lab/source.py`). | **Fixed 3 Dec 2026**: gateway-only queue, offered and served measured separately, hidden queues kept as "emulator truth" for labels only |
| 2 | Exact labelling recipe: congestion starts at the first bad second; everything after it is excluded | **Done** (`ml/model2/labels.py`, tested) |
| 3 | Two separate data tables: what the controller sees (inputs) and hidden lab measurements (labels only) | **Done 4 Dec 2026**: every LIVE run saves a private side file of hidden lab values per tick, used only for labels and never served |
| 4 | Simple rule-based early warning as the baseline Model 2 must beat | **Done** (`ml/model2/baseline.py`, tested) |
| 5 | Choose the warning time from our measured reaction time (alarm → verified `APPLIED`) | **Measured 4 Dec 2026** (`backend/evaluation/reaction_time.py`, from recorded LIVE runs): decision → verified `APPLIED` takes 0.15 s (median), but a warning that needs a profile switch takes up to 4.0 s (90th percentile), mostly waiting for the 4 s hold. So Model 2 must warn at least 4.0 s ahead: H = 5 s is the shortest pilot horizon that clears it, and the pilot report shows the share of warnings early enough to act on. The controller now decides every 1 s (was about every 2 s; the lead needed fell from 4.8 s to 4.0 s in a same-session test). Remaining proposals: `docs/proposals/CONTROLLER_TIMING.md` |
| 6 | Comparison rules: at least 10 seeds per scenario; drop Model 2 if Mode 4 does not beat Mode 3 | **Applied 5 Dec 2026**: the rule is computed in `backend/evaluation/model2_verdict.py` and shown in `docs/RESULTS.md` and on the Results page. On 10 paired seeds Mode 4 did not beat Mode 3 in any scenario (no 95% bootstrap interval excludes zero in Mode 4's favour), so Model 2 is not kept and QoSense ships Mode 3 |
| 7 | Two extra Safety Guard checks: `prediction_valid` and `preemptive_budget` | **Done 4 Dec 2026** (`backend/app/control/safety_guard.py`, tested in `tests/test_model2_integration.py`) |
| 8 | Align the Round 1 poster, docs and config values | **Done 3 Dec 2026**: `docs/ROUND1_CLAIMS_CHECK.md` checks every claim and target against the prototype, with canonical values read from the code |

### 4.4 Additions from the research and audit brief (5 Dec 2026)

Two internal team documents (a reference-link list and a research and audit brief) reviewed other public projects for this case study and recent research. Full list and reasons: `ROUND_MAPPING.md`, "Additions from the research and audit brief". Ideas only; no code is copied and no other project is named here.

| # | Item | Status |
|---|---|---|
| 1 | Fixed-shaping baseline arm (one FQ-CoDel queue at 95% of plan rate, never adapted) | **Done 5 Dec 2026** (`FIXED_SHAPING` mode, `backend/tests/test_fixed_shaping.py`); measured on 10 seeds, see 2.6 |
| 2 | CAKE arm (`FIXED_CAKE`) | **Done 6 Dec 2026**: agent read-back, 3 real-kernel tests, backend LIVE-only mode; measured on 10 seeds with fixed FQ-CoDel and Mode 3 as same-session controls (120 runs); in `docs/RESULTS.md` and on the Results page. Best steady-link delay; never recovers from the drop |
| 3 | Adaptive CAKE baseline (`ADAPTIVE_CAKE`, `cake-autorate` installed externally) | **Done 6 Dec 2026**: cake-autorate v3.2.2 installed outside the repository, default settings; same batch. It adapts, but on the drop its 95th-percentile delay is 104 ms against 24.5 ms for Mode 3, and it recovered in 6 of 10 runs (final batch, 7 Dec 2026) |
| 4 | At least 10 paired seeds, bootstrap intervals | **Done 5 Dec 2026**: 10 seeds per scenario; bootstrap intervals in the Model 2 verdict |
| 5 | A/A noise runs | **Done 5 Dec 2026**: 30 A/A runs; noise shown in `docs/RESULTS.md` and on the Results page |
| 6 | One command: reset → run → report | **Written 5 Dec 2026** (`./benchmark.sh`); not yet run end to end |
| 7 | One-hour soak test | **Passed 6 Dec 2026** (`backend/evaluation/soak.py`, results in `backend/evaluation/results/soak.json`): 30 back-to-back LIVE runs in 61 minutes, 0 invalid; no memory growth, no leftover shaping, processes or leases, no watchdog recoveries. The first attempt **found a real fault**: the backend kept every finished run in memory, about 6.5 MB per LIVE run, without limit. Fixed (`backend/app/runtime/retention.py`: the 20 most recent finished runs are kept; recordings stay on disk). It also showed the agent keeping every snapshot (about 0.2 MB per run), now capped at 64. Failed attempts are kept on record |
| 8 | IPv6 / dual-stack, Flent `rrul46` | **IPv6 done 7 Dec 2026**: every lab link is dual-stack (private `fd00:200::/40` addresses); class filters, flow counters and traffic generators work on both IPv4 and IPv6. New LIVE-only scenario `dual_stack_call` puts the call, web browsing and the big download on IPv6. Two real-kernel tests show IPv6 flows landing in their own classes. Same-session LIVE batch (4 modes × 5 seeds × IPv4 and dual-stack, `backend/evaluation/results/dual_stack.json`): delay is the same within noise for every mode (call p95: fixed FQ-CoDel 2.9 vs 3.0 ms, rules 7.9 vs 6.8 ms, Mode 3 12.4 vs 9.8 ms, no QoS 374 vs 380 ms). Open question: in this session Mode 3 delivered too little TV video in 2 of 5 IPv4 runs and 3 of 5 dual-stack runs (the TV streams are on IPv4 in both); this did not happen in the final batch and is not yet explained. Flent `rrul46` still planned |
| 9 | One-way delay with `irtt` | Planned |
| 10 | Field-calibrated Indian broadband profile (labelled emulation) | **Waiting for sources** (5 Dec 2026): the only figure found is a secondary report of Ookla's March 2026 index, median fixed download 60.85 Mbps. No published base delay, buffer size or evening-dip figures could be read (Ookla's and Opensignal's pages refuse automated access). Not built, so as not to invent numbers; candidate primary sources: Measurement Lab (M-Lab) NDT open data for India, Ookla open data tiles, TRAI quality reports |
| 11 | Capacity-estimator error vs known link rate (scoring only) | **Built 5 Dec 2026** (`compare_live`; the lab plan now publishes its link changes for scoring) |
| 12 | Bulk share and policy changes per minute in every report | **Built 5 Dec 2026** (`compare_live`) |
| 13 | Quality of Outcome score (RFC 10084) | **Done 5 Dec 2026** (`backend/evaluation/qoo.py`, tested against the RFC's worked example; in `docs/RESULTS.md` and on the Results page) |
| 14 | References and citations section | **Done 5 Dec 2026** (`docs/REFERENCES.md`; entries from the brief marked *to confirm*) |
| 15 | Shortcut-learning check for Model 1 | Planned (unseen-generator test already done) |
| 16 | CESNET-QUIC22 sanity check | Planned |
| 17 | Privacy test (no payload read or stored) | **Done 5 Dec 2026** (`backend/tests/test_privacy.py`) |
| 18 | CUSUM cliff detector to get drop recovery under 5 s | Planned (needs its own lab batch) |
| 19 | API-to-agent encryption | Planned (today the agent binds to loopback only) |
| 20 | `docs/AUDIT_REPORT.md` | **Done 5 Dec 2026** |
| 21 | `docs/JUDGES.md` five-minute guide | **Done 5 Dec 2026** |
| 22 | Three-minute video and written PDF report | Planned (team) |
| 23 | Read the portal terms and IP clause | Planned (team) |
| 24 | Subtitle to tell us apart from another "QoSense" in the competition | Planned (team decides the wording) |
| 25 | Confirm the 13 December date on the official portal | Planned (team) |

### 4.5 Known weaknesses to keep in mind
- Model 1 is trained only on simulation. Streaming is still often mistaken for bulk while a large download is running (recall 0.444).
- Policy weights are reasonable but not yet tuned on held-out data.
- QoS trades some bulk download volume for low delay.
- On a steady link a fixed FQ-CoDel queue, and CAKE even more, beat QoSense's adaptive modes on 95th-percentile delay: the estimator probes slightly above the link and the policy changes about 9 times a minute. A fix that capped probing once delay started to rise was tried in its own 90-run lab batch on 6 December 2026 and **reverted**: Mode 3's steady-link 95th-percentile delay did not improve beyond the noise (9.3 against 11.1 ms on ISO, 17.7 against 16.6 ms on three TVs), and in one of ten speed-drop runs it delayed the reaction to the drop (recovery 20.7 s, against at most 7.3 s in 40 earlier runs). Results kept in `backend/evaluation/results/mode_comparison_live_soft_limit.json`.
- The lab runs inside WSL2 on a laptop, not on a real home router. Its speed varies between sessions (on 4 Dec it reached full link speed sooner than on 3 Dec), so compare modes within one batch.
- Every resize restarts the 4 s hold, which slows the controller's reaction to a warning (`docs/proposals/CONTROLLER_TIMING.md`).
- In rules mode, a stale capacity estimate can freeze "limit bulk" for the rest of a run: the Safety Guard rightly refuses rate changes on a stale estimate, but nothing refreshes it (same document).

Full list: "Known limitations and risks" in `docs/IMPLEMENTATION_STATUS.md`.

---

## 5. Suggested order for next work

1. ~~Fix the hidden-measurement bug~~ (done 3 Dec 2026).
2. ~~Watchdog fault-injection tests~~ (done 3 Dec 2026).
3. ~~Align poster, docs and config~~ (done 3 Dec 2026: `docs/ROUND1_CLAIMS_CHECK.md`).
4. ~~Replay mode~~ (done 3 Dec 2026).
5. ~~Model 2 and Mode 4~~ (done 5 Dec 2026: trained, passed offline, measured in the lab; not kept because Mode 4 did not beat Mode 3).
6. ~~More repeats~~ (done 5 Dec 2026: 10 paired seeds, fixed FQ-CoDel baseline, A/A noise). Next: close the steady-link gap to the fixed baseline without losing drop recovery.
7. ~~Faster recovery after a speed drop~~ (done 4 Dec 2026: 17–19 s → 5.3–5.9 s in the lab; `docs/proposals/DROP_RECOVERY.md`). Remaining: get under 5 s.
8. Controller timing: ~~decide every 1 s~~ (done 4 Dec 2026). Still proposed: how the hold treats resizes; refreshing a stale estimate (`docs/proposals/CONTROLLER_TIMING.md`), each needs a lab batch.
9. Brief additions in 4.4: JUDGES.md, Quality of Outcome score, privacy test, audit report, references, ~~CAKE~~ (done 6 Dec 2026), then ~~the soak test~~ (done 6 Dec 2026), ~~IPv6~~ (done 7 Dec 2026) and one-way delay.
10. When the project is complete: make the repository public and deploy.
