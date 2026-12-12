# QoSense Implementation Status

Updated 3 December 2026, after re-running every suite and both data modes.
Status values are `NOT_STARTED`, `IN_PROGRESS`, `IMPLEMENTED_SIMULATION`,
`IMPLEMENTED_LIVE`, `TESTED` and `BLOCKED`.

`IMPLEMENTED_LIVE` means the capability has been exercised against the real
Ubuntu laboratory agent, not merely that code for it exists.

**Verified on this date:** 248 backend tests, 40 frontend tests, 141
laboratory tests without root and 25 with root against real Linux traffic
control — 454 passing. Both fault-injection runs with real processes passed.
(The before/after demonstration below was last reproduced on 27 November.) A SIMULATION run and a LIVE run were both driven end to
end through the public API. `lab/scripts/demo_before_after.py` reproduced
341.12 ms to 18.54 ms with status `APPLIED` and a matching read-back in
121 ms.

## Phase 0 — Workspace and schemas · TESTED

| Capability | Status | Evidence | Limitations |
|---|---|---|---|
| Monorepo scaffold | TESTED | `backend/`, `frontend/`, `docs/`, `references/` | — |
| Typed domain schemas | TESTED | `backend/app/domain/` | Shared by hand-written mirrors in `frontend/src/api/types.ts`; not generated |
| Configuration and bounds | TESTED | `backend/app/config.py`, `.env.example` | — |
| Format, lint, type check, test commands | TESTED | root `package.json`, `npm run check` | — |
| Independent start-up of both services | TESTED | `npm run dev:api`, `npm run dev:web` | — |

## Phase 1 — Functional simulation vertical slice · TESTED

### Simulation and observation

| Capability | Status | Evidence | Limitations |
|---|---|---|---|
| Deterministic scenario simulator | TESTED | `tests/test_simulation_engine.py` (20 tests) | Simulated physics; not a measurement of any real link |
| Queue growth as offered load minus service rate | TESTED | `TestQueueDynamics` | — |
| Bufferbloat under drop-tail, recovery under shaping | TESTED | `TestBufferbloatAndRecovery` | — |
| Reproducibility from scenario, parameters and seed | TESTED | `TestDeterminism` | — |
| Four scenarios | IMPLEMENTED_SIMULATION | `app/simulation/scenarios.py` | Laboratory emulations only |
| M1 flow observer and feature windows | IMPLEMENTED_SIMULATION | `app/control/observer.py` | Observes the simulator, not a real capture adapter |
| Feature schema `flow-features-v1` | IMPLEMENTED_SIMULATION | `app/domain/metrics.py` | Will need revalidation against real capture |

### Analytics

| Capability | Status | Evidence | Limitations |
|---|---|---|---|
| M2 classification, deterministic rule set | TESTED | `TestRuleClassifier` (8 tests) | Rules produce a class, never a probability. Mode 2 baseline only |
| M2 **Model 1**, LightGBM multiclass | IMPLEMENTED_LIVE | `app/models/artifacts/traffic_classifier_window/`, `app/models/window_features.py`, `ml/`, `tests/test_model1.py` (22 tests), `docs/MODEL_1_REPORT.md` | Trained on the observer's own window features, so it runs in both modes. **Simulation only** as training data. Held-out simulated macro-F1 0.979 against 0.753 for the rules. On 4,057 real LIVE windows it never saw: 0.569 against 0.472. Interactive and gaming are perfect for both on LIVE; streaming and web fail for both, because the testbed's `iperf3` generators make them indistinguishable from bulk (see the report). The earlier AQoSE artifact moved to `ml/prior_work/`. |
| M3A usable-capacity estimator | TESTED | `TestCapacityEstimator` (7 tests) | — |
| Estimator tracks a hidden bottleneck drop | TESTED | `test_tracks_a_real_bottleneck_drop_without_reading_the_configuration` | Never reads the configured rate |
| M3B **Model 2**, congestion predictor | TESTED (offline); measured LIVE, **not kept** | `app/models/artifacts/congestion_predictor/`, `ml/model2/final.py`, `docs/MODEL_2_REPORT.md`, `tests/test_model2_integration.py` (22), `tests/test_model2_verdict.py` (6) | Trained on 105 laboratory runs. Passed its three offline tests, but in the 36-run LIVE comparison Mode 4 did not beat Mode 3, so by the agreed rule QoSense ships Mode 3. Predicts only in Mode 4 on LIVE data; otherwise `UNAVAILABLE` |

### Control

| Capability | Status | Evidence | Limitations |
|---|---|---|---|
| M4 policy engine, five named candidates | TESTED | `TestPolicyEngine` (12 tests) | — |
| Candidate scoring from measurable costs | TESTED | `TestPolicyEngine` | Weights `qosense-policy-weights-v1` are our own and are untuned; Round 2 should validate them against held-out runs |
| Rates derived from capacity and demand | TESTED | `test_rates_are_derived_from_capacity_and_demand_not_fixed_percentages` | No fixed percentage split anywhere |
| Hysteresis, minimum hold and cooldown | TESTED | `test_honours_the_minimum_hold_time` | — |
| Bounded rate step per evaluation | TESTED | `test_bounds_how_far_one_evaluation_moves_a_ceiling` | — |
| Safety Guard | TESTED | `TestSafetyGuard` (11 tests) | — |
| M5 enforcement, simulated | TESTED | `TestEnforcement` (6 tests) | Reports `SIMULATED`. `APPLIED` is never produced |
| M5 enforcement, real Linux traffic control | NOT_STARTED | `LabAgentEnforcer` refuses every call | **Phase 3.** Needs a dedicated Ubuntu host |
| Transactional snapshot, apply, read-back, restore | IMPLEMENTED_SIMULATION | `app/control/enforcement.py` | Exercises the real transaction shape against the simulator |
| M6 verification with before and after windows | TESTED | `TestVerification` (5 tests) | — |
| Rollback on a degraded outcome | TESTED | `test_a_policy_change_is_snapshotted_applied_read_back_and_verified` | — |
| Independent watchdog | TESTED | `TestWatchdog` (4 tests) | Heartbeat and recovery request only; fault injection is Round 2 |
| Temporary intent leases | TESTED | `TestIntentLeases` (6 tests) | Server-side expiry enforced |

### Interface and transport

| Capability | Status | Evidence | Limitations |
|---|---|---|---|
| FastAPI REST contract | TESTED | `tests/test_api.py` (30 tests) | — |
| WebSocket event stream | TESTED | `TestWebSocket`, verified against a live server | Bounded queues, drop-oldest, sequence numbers |
| Experiment lifecycle | TESTED | `tests/test_experiment_lifecycle.py` (32 tests) | — |
| Dashboard, in the approved visual direction | TESTED | `frontend/src/test/` (113 tests), including `design.test.tsx` | Direction changed on 10 December 2026; see the entry below |
| Three-dimensional topology | IMPLEMENTED_SIMULATION | `frontend/src/scene/` | Event-driven; instanced particles; fixed camera with limited orbit |
| Two-dimensional fallback | TESTED | `test/qosense.test.tsx` | Used when WebGL is unavailable or the renderer fails |
| Reduced motion and hidden-tab pause | IMPLEMENTED_SIMULATION | `scene/useSceneMotion.ts` | Does not affect measurement |
| Five routed pages | TESTED | `test/app.test.tsx` walks all of them and the back button | Deep links and reload work; see the entry below |
| Experiment report and export | IMPLEMENTED_SIMULATION | Experiments page | Medians and interquartile ranges from one run; repeated-run aggregation is Phase 6 |

### Data-mode honesty

| Rule | Status | Evidence |
|---|---|---|
| Every response and event carries `data_mode` | TESTED | `test_every_event_and_snapshot_is_labelled_simulation` |
| `LIVE` is refused while no agent is connected | TESTED | `test_live_mode_is_refused` |
| `REPLAY` plays back a recording, relabelled and read-only | TESTED | `tests/test_replay.py`; a replay without a recording is refused (`test_replay_without_a_recording_is_refused`) |
| Simulated enforcement never reports `APPLIED` | TESTED | `test_enforcement_is_never_reported_as_applied` |
| The configured bottleneck is not published as a measurement | TESTED | `test_the_configured_bottleneck_is_not_published_as_a_measurement` |
| Degraded modes say so and do not claim results | TESTED | `TestModelDegradedModes` |
| No command-execution endpoint exists | TESTED | `test_there_is_no_command_execution_endpoint` |
| Unmeasured values render as an em dash, not zero | TESTED | `frontend` formatting tests |

## Phase 2 — Ubuntu namespace laboratory · TESTED

| Capability | Status | Evidence | Limitations |
|---|---|---|---|
| Isolated namespace testbed | TESTED | `lab/tests/test_laboratory.py::TestTopology` | Four namespaces; runs on Ubuntu 24.04 under the Windows Subsystem for Linux version 2, kernel 6.6 |
| Emulated bottleneck | TESTED | `netem` rate, delay and finite buffer on its own namespace | Never read by the controller |
| Real traffic generators | IMPLEMENTED_LIVE | `iperf3` processes in the home namespace | `iperf3` always sends maximum-sized segments, so the web/voice flow is a poor likeness |
| Real probes | TESTED | continuous `ping`, read as a trailing window | — |
| Per-flow measurement | TESTED | counting filters with a pass action, measured bytes and packets | Download counted after the shaper; upload counted before it, so upload is offered load |
| Per-class measurement | IMPLEMENTED_LIVE | differenced Hierarchical Token Bucket byte counters | — |
| Resettable laboratory | TESTED | `lab/scripts/lab-reset.sh`, rebuilt from nothing each run | — |

## Phase 3 — Real Linux enforcement · TESTED

| Capability | Status | Evidence | Limitations |
|---|---|---|---|
| Upload shaping | TESTED | HTB classes with FQ-CoDel on the wide area network egress | — |
| Download shaping | TESTED | ingress redirect to an Intermediate Functional Block, then HTB with FQ-CoDel | — |
| Transactional apply | TESTED | `TestEnforcement`; snapshot, apply, read back, compare | — |
| `APPLIED` only on verified read-back | TESTED | `test_a_policy_is_applied_and_confirmed_by_read_back` | No code path can produce it otherwise |
| Rollback and restore verification | TESTED | `test_a_snapshot_restores_and_verifies` | — |
| Default class for unmatched traffic | TESTED | `test_unmatched_traffic_still_has_a_class` | A shaping gap cannot black-hole a flow |
| Privileged agent boundary | TESTED | `lab/tests/test_service.py` (30 tests) | Token authentication, loopback binding, audit log |
| No command interface | TESTED | `test_the_published_interface_exposes_no_command_endpoint` | No body accepts an interface or namespace name |
| `LIVE` data mode end to end | IMPLEMENTED_LIVE | dashboard, API and agent verified together | — |
| Shaping relieves the queue | TESTED | `test_shaping_below_the_bottleneck_removes_the_standing_queue` | 311 ms to 18.4 ms measured |
| Independent watchdog against real failure | TESTED | `lab/agent/watchdog.py`; `TestFaultInjection` (real kernel); `evaluation/fault_injection.py` (controller process killed, agent restarted) | 3 s heartbeat timeout; single runs of the process-level faults |

## Remaining Round 1 work

| Item | Status | Blocker |
|---|---|---|
| **Model 1 integration** | IMPLEMENTED_LIVE | Done 27 November 2026; laboratory generators made realistic 3 December 2026. See `docs/MODEL_1_REPORT.md`. |
| **Mode 2 against Mode 3 comparison** | IN_PROGRESS | SIMULATION done: `evaluation/compare_modes.py`, 135 paired runs. Both QoS modes cut delay-sensitive p95 added delay from 71 to 2.1 ms on fresh households and from 174 to 6 ms on the named scenarios (**provisional: see limitation 12**). **Mode 3 classifies far better (99.5% against 78.0% on fresh households) but shows no measurable QoS gain over Mode 2**, and in some runs gives streaming up to 50% less of its demand. Cause is in the policy engine, not the model: see limitation 8. LIVE comparison not run yet. |
| **Repeated runs with reports** | IMPLEMENTED_LIVE | 27 real runs (3 scenarios × 3 modes × 3 repeats), `evaluation/compare_live.py`; report generated into `docs/RESULTS.md` |
| **Public dashboard URL** | IMPLEMENTED | Deployed on Render |
| **Public repository** | IMPLEMENTED | `https://github.com/mystio1/wifi-wala` |
| **Watchdog fault injection** | TESTED | Done 3 December 2026. See "Gateway-only measurement, watchdog and fault injection" below and `docs/RESULTS.md` |
| **CPU overhead** | TESTED | `evaluation/cpu_overhead.py`: 0.27% of one core (rules), 0.52% (Model 1) on the development laptop |
| **Licences** | IMPLEMENTED | QoSense is MIT (`LICENSE`); third-party licences in `THIRD_PARTY_NOTICES.md`, read from installed metadata |
| **Architecture diagram** | IMPLEMENTED | `docs/architecture.svg`, embedded in the README |

## Round 2 — IN_PROGRESS

| Phase | Contents | Blocker |
|---|---|---|
| Phase 5 | Define the congestion event and horizon, train Model 2, compare Mode 3 against Mode 4 | **Done 5 December 2026** (below): Model 2 passed offline; Mode 4 did not beat Mode 3 in the laboratory, so Mode 3 is the shipped QoSense |
| Phase 6 | Full experiment matrix, CAKE benchmark (replay mode done 3 December 2026) | CAKE benchmark **done 6 December 2026** (below); more scenarios still planned |
| Phase 7 | Advanced hardening | — |

## Controller and simulator fixes, 28 November 2026

Driven by a LIVE trace that showed case-study scenario 2 failing on the real
laboratory (450 to 800 ms of added delay for the 75 s after a 100 to 20 Mbps
drop, shaping frozen at 53.6 Mbps). Every change below was verified on the
real laboratory, not only in simulation.

| Change | Where | Why (measured) |
|---|---|---|
| Simulator queue physics: two queues per direction | `app/simulation/engine.py`, `tests/test_queue_location.py` (25 tests) | Shaping only helps when the gateway shapes below the link; the old model credited any shaping, which produced a fake 6 ms result for the drop scenario |
| Simulator stamps simulated time, not wall-clock | `engine.py` | Batch evaluation ran a 120 s scenario in 0.3 s, so every time-based rule (staleness, floor window, leases) was frozen |
| Same-profile resize on material change | `app/runtime/experiment.py` | Proposals were applied only on a profile-name change, so an installed profile could never be resized: the root cause of the frozen 53.6 Mbps |
| Tightening immediate, loosening bounded | `policy_engine._bound_step`, `safety_guard._check_rate_change` | The step limit (20% of the *current* estimate) made the response slower the bigger the drop |
| Guarantees fill in priority order and shrink to fit; elastic classes borrow up to the shaped rate | `policy_engine._build_allocations` | Ceilings sized to instantaneous demand clipped streaming bursts and left the link idle; in the laboratory, max-min shares used as ceilings locked bulk near 30 Mbps on a 100 Mbps link |
| `LIMIT_BULK` ineligible without bulk; delay-sensitive classes always get headroom | `policy_engine` | It was chosen with no bulk present; zero-headroom ceilings made calls queue at their own limit |
| Capacity: delay-only saturation (10 ms), closed-loop backoff and upward probing, 6 s floor window, shaped-rate confirmation | `app/control/capacity.py` | Queue occupancy includes our own gateway queue; with probe jitter a 4 ms threshold drifted a 100 Mbps estimate down to 42 to 71 Mbps; counter noise cancelled the 5% headroom; an estimate begun low never recovered |
| Upload not shaped below the link | `enforcement.UPLOAD_UNSHAPED_TOTAL_MBPS`, `lab_enforcer` | With round-trip probes only, the upload estimate became the 1.6 Mbps a call was sending on a 20 Mbps link; shaping to it starved download acknowledgements (download 95 to 11 Mbps, delay above 200 ms) |
| Safety Guard: freshness check exempts non-changes | `safety_guard._check_capacity_fresh` | It "rejected" proposals that installed nothing: 107 spurious rejections in one run |

**Real laboratory, Mode 2, after the fixes** (single runs, `LIVE`):

| Scenario | Result |
|---|---|
| ISO download during a call | One 50 to 69 ms spike as the download starts, then 0.5 to 4 ms added delay; 51 to 92 Mbps delivered depending on whether `LIMIT_BULK` or `REBALANCE_CLASSES` was chosen |
| Bottleneck 100 to 20 Mbps | 2 to 5 ms before the drop at 75 to 77 Mbps; recovery about 16 to 20 s after the drop; then 0.6 to 1.2 ms at 17.9 of 20 Mbps. **Previously never recovered** |
| Three streams plus gaming, 45 Mbps | Mostly 0.2 to 6 ms with peaks of 9 to 18 ms; 38 to 45 Mbps delivered |

Repeated LIVE runs (27, three repeats per cell, re-run on the current controller) are in `docs/RESULTS.md`: delay reduced by more than 99% in every scenario in both QoS modes; the drop recovered in 17.6 to 19.3 s in every QoS run and never without QoS. Neither QoS mode wins every metric: Model 1 delivered 73% of planned stream rate against 39% for the rules in the three-streams scenario, while the rules had the tighter delay tail in two scenarios.

**Simulation, 135 paired runs** (`npm run compare:sim`): zero Safety Guard
rejections in every mode; classification accuracy 97.3% rules against 99.7%
model on the named scenarios, 78.3% against 99.3% on fresh households. Delay p95
over a whole run is now dominated by the seconds of detection after a drop and
by probing overshoot (see limitation 16), so per-run p95 is a blunt measure here.

## Model 2 groundwork, 3 December 2026 · IN_PROGRESS

The offline pipeline, written to the Round 2 Technical Recommendation (sections
5 to 7) and `docs/ML_SPEC.md`. Nothing is trained yet; no Model 2 result exists.

| Piece | Where | What the tests guarantee |
|---|---|---|
| Onset labeller | `ml/model2/labels.py` | Event time is the first qualifying tick, never the confirmation tick; every window from the onset is excluded; one spike never makes an episode; a blip does not block a later onset; the end of a recording is censored, not negative; every threshold is part of the dataset key (21 tests, mutation-checked) |
| Feature builder | `ml/model2/features.py` | Changing every value after `t` changes nothing at `t`; privileged columns in the input change nothing; no feature is named after privileged or label data; a missing probe is `nan`, never zero (13 tests, mutation-checked) |
| B0 rule baseline | `ml/model2/baseline.py` | Alarm when delay climbs on a busy link or a flow arrives on one; tuned for most events within a false-alarm budget, and returns nothing rather than relaxing the budget |
| Event metrics | `ml/model2/metrics.py` | Event recall and precision, false alarms per quiet hour, lead time, actionable share, PR-AUC beside prevalence; alarms during congestion never count as predictions (21 tests with B0, mutation-checked) |
| Dataset join | `ml/model2/dataset.py` | Features from the recording's controller-visible snapshots only; labels from the privileged table; tables that do not line up tick for tick are refused (6 tests) |
| Training harness | `ml/model2/train.py` | Runs split by collection batch, refusing any shared run, seed or batch; unseen-condition runs kept out of training; B0, B1 (logistic) and LightGBM scored by the same event metrics; every alarm threshold chosen on validation within a false-alarm budget, or refused; test runs scored once; deterministic for a seed. Exercised on synthetic runs only (8 tests): no QoSense result yet |

One clarification of the recommendation is recorded in `labels.py`: the
refractory period separates episodes, so an unconfirmed blip cannot suppress
the onset of real congestion that follows it.

### Data path and pilot, 4 December 2026

| Piece | Where | Notes |
|---|---|---|
| Privileged sidecar | `app/replay/recording.py` (`PrivilegedRecorder`), written beside each LIVE recording as `<id>.privileged.jsonl.gz` | One line per tick: the provider queues and the configured link in force (`emulator_truth` from the agent). Never served by replay, never read by the controller. A real run gave 122 frames and 122 sidecar ticks, aligned |
| Missing probe stored as missing | `app/runtime/experiment.py`, `app/lab/source.py` | A tick without a delay measurement now stores delay, jitter and loss as `null`, not 0 ms. The dashboard shows "—" |
| Link parameters | `app/simulation/scenarios.py`, `lab/agent/scenarios.py` | `base_rtt_ms` (5–200) and `queue_limit_packets` (150–3000) are scenario parameters in both data modes; defaults unchanged. Random loss is not varied: the simulator does not model it |
| Collector | `ml/model2/collect.py` | Seeded design: scenario, Mode 1–3 (never Model 2 itself), download 10/20/50/100 Mbps, base RTT (round-trip time) 10/18/40/100 ms, buffer 150/900/3000 packets, event timing. Resumable; refuses to resume across a controller-code change; faulted runs are marked invalid and replaced |
| Pilot report | `ml/model2/pilot_report.py` → `docs/MODEL_2_PILOT.md`, `ml/reports/model2_pilot.json` | Adequacy per split, design coverage, sizing, first B0/B1/LightGBM comparison. Labelled **pilot, not a result** |

Because these changes touch fingerprinted controller code, a fresh 27-run
LIVE batch was run on 4 December 2026 (0 invalid runs). `docs/RESULTS.md`
and `docs/ROUND1_CLAIMS_CHECK.md` were regenerated from it, with no stale-code
warning, and the curated replays were re-chosen from the same batch
(`curate_replays --since`). The previous batch is kept in the results history.

**Pilot findings (30 valid LIVE runs, 0 laboratory faults, about 2.1 minutes
per run):**

- The pipeline works end to end on real laboratory recordings.
- 20 independent onsets in 30 runs (0.67 per run). The proposed bar (100
  training onsets, 30 validation, 30 test) needs about 250 runs, about 9
  laboratory hours, at this rate.
- Onsets come mostly from the bandwidth-drop scenario (12 in 11 runs). The
  disc-image scenario gave only 3 in 10 runs, because Modes 2 and 3 mostly
  prevent congestion there, which is the controller working, not a data fault.
- Positive share is 1–8% depending on the horizon; at 2–3 s it is below the
  proposed 3% floor.
- On six validation runs, most models found no threshold within 30 false
  alarms per hour, so their event metrics are empty. PR-AUC is above
  prevalence for B1 and LightGBM; with so few runs this means only that the
  features carry some signal.

**Speed-drop recovery, 4 December 2026 · Implemented.** The capacity
estimator now moves straight to the delivered rate when a link suddenly gets
slower (and undoes that if delay does not then fall), and verification judges
a change against conditions when it was made. Laboratory recovery after the
100 → 20 Mbps drop fell from 19.3 / 17.2 s to 5.2 / 5.5 s; the drop's
95th-percentile delay from 160 / 189 ms to 6.8 / 23.5 ms. The 5 s target is
still just missed. Details, simulation results and the one known cost are in
`docs/proposals/DROP_RECOVERY.md`; 9 tests in `tests/test_drop_recovery.py`.
A second 27-run batch was run on this code, and the results, claims check and
replays were regenerated from it.

**Controller reaction time, 4 December 2026 · Implemented (measurement).**
`evaluation/reaction_time.py` measures, from the recorded events of LIVE runs,
how long the controller takes from a decision, or from a warning at a random
moment, to a verified `APPLIED`; 11 tests in `tests/test_reaction_time.py`.
On the published batch: decision → verified `APPLIED` 0.15 s median; a warning
that needs a profile switch, 4.0 s at the 90th percentile. That is the minimum
lead Model 2 needs (Round 2 recommendation item 5), so the pilot report now
reports an actionable share per horizon. The remaining wait is mostly the 4 s
hold, which is proposed for change, not changed:
`docs/proposals/CONTROLLER_TIMING.md`.

**Decision cadence, 4 December 2026 · Implemented.** In the laboratory the
controller decided about every 2 s instead of every 1 s, because ticks arrive
a few milliseconds under 1 s apart. A tick up to half a tick early now counts
(`policy_evaluation_due` in `app/runtime/experiment.py`; 8 tests in
`tests/test_policy_cadence.py`). Tested against the old code run again in the
same laboratory session (27 + 27 runs, none invalid): median gap between
decisions 1.88 → 0.96 s; minimum warning lead for Model 2 4.8 → 4.0 s;
recovery after the drop 5.5 / 6.5 → 5.3 / 5.9 s (rules / Model 1). The rules
mode now changes policy more often, with no rollbacks. The published LIVE
results, simulation results, reaction time, claims check, Model 2 pilot
report and replays were regenerated from this code.

**Multi-event scenario for Model 2 data, 4 December 2026 · Implemented;
collection in progress.** `congestion_events` puts four congestion events in
one 180 s run (two bulk starts, a drop to a fifth, a drop to half), in both
the simulator and the laboratory, with one bounded parameter that moves every
event together. Supporting changes: link changes as a fraction of the
configured rate, and laboratory flows that stop before the run ends. A
15-run laboratory re-pilot gave 1.6 independent onsets per run (pilot: 0.67).
The 105-run collection for Model 2 is running. Tests:
`tests/test_congestion_events.py` (9) and three laboratory tests.
Details: `docs/proposals/MODEL_2_COLLECTION.md`.

**Measurement faults found and fixed, 4 December 2026.** (1) The laboratory
changed link speed by deleting and re-adding its delay emulator. A probe that
crossed in between measured half the path's round trip, and the controller
took it as the idle baseline: every later delay in that run was overstated by
about 9 ms. The emulator is now swapped in one kernel operation
(`lab/agent/topology.py`), and the LIVE comparison marks such a run invalid and
measures it again (`evaluation/compare_live.py`). Seen in 2 of 139 runs.
(2) `iperf3` can print an interval's negative loss count as a huge unsigned
number. One call was scored at 1.8e16% loss. The laboratory parser now reports
such an interval's loss as unknown, and the scoring leaves it out. Neither
figure reaches the controller.

The collection finished with 105 valid runs (5 laboratory faults replaced).
Training and the Mode 4 measurement follow in the next section.

## Research and audit brief additions, 5 December 2026 · IN_PROGRESS

The list of 25 items and their reasons is in `ROUND_MAPPING.md`; status per item is in `PROJECT_STATUS.md` section 4.4. Built so far:

- **Fixed-shaping baseline (`FIXED_SHAPING`).**
  - What it does: every flow shares one FQ-CoDel queue at 95% of the plan rate (`fixed_shaping_fraction`). It is installed once, through the same agent validation and kernel read-back as every other profile, and never changes. It does not classify, estimate capacity or verify.
  - It answers "why not just switch on FQ-CoDel?".
  - Evidence: `backend/tests/test_fixed_shaping.py` (6 tests) and a LIVE smoke run on the bottleneck drop.
  - Smoke-run result: it holds delay down until the link drops from 100 to 20 Mbps. Then, still shaping at 95 Mbps, it cannot follow and never recovers. Mode 3 recovered in 5.7 s.
- **Comparison script (`compare_live`).**
  - `--aa` runs A/A noise copies: the shipped mode twice per seed. The copies are left out of the medians and summarised as `aa_noise`.
  - `--mode` runs a subset of modes.
  - New scores per run: `bulk_share_percent`, `policy_changes_per_minute`, and `capacity_error_median_percent` / `capacity_error_p95_percent`. The capacity error is the estimate against the laboratory's known link rate, for scoring only. For this, the laboratory plan (`GET /scenarios`) now publishes its link-rate changes; the controller reads only flow ports from it.
- **Quality of Outcome (RFC 10084).**
  - Code: `backend/evaluation/qoo.py` implements the score as specified: per-percentile linear interpolation between "optimal" and "unusable", clamped, and the worst of latency, loss and throughput.
  - Tests reproduce the RFC's worked example (score 50).
  - The call-and-game thresholds are ours and are stated with every score.
  - Shown in `docs/RESULTS.md` and on the Results page (`qoo_interactive`).
- **Estimated voice-call quality, MOS (Mean Opinion Score), from the ITU-T G.107 E-model.** In addition to Quality of Outcome, not a replacement.
  - Code: `backend/evaluation/mos.py`. G.711 with packet-loss concealment. One-way delay = half the idle round trip + 95th-percentile added delay + a jitter buffer of twice the median jitter. Loss is the measured call and game loss.
  - Computed from the stored per-run measurements, so no runs were repeated. Scoring only; the controller never sees it.
  - Tests: `backend/tests/test_mos.py` (8): known R-to-MOS points, bounds, the 177.3 ms delay knee, the G.711 loss term, monotonicity, missing inputs.
  - Shown in `docs/RESULTS.md`, on the Results page, the CAKE panel and the Real-world page (`voice_mos`). It is an estimate, not a listening test.
- **A/A fix in the Model 2 verdict.** An A/A copy of Mode 3 could have replaced the main Mode 3 run for its seed. The verdict now pairs main runs only, with a test.
- **Privacy test** (`backend/tests/test_privacy.py`):
  - the classifier's flow features are a pinned list of size, timing and count metadata;
  - both models' input lists stay inside it;
  - no code imports a packet-capture tool;
  - recordings hold no content or address fields.
- **Documents.**
  - `docs/JUDGES.md`: the five-minute guide for judges.
  - `docs/AUDIT_REPORT.md`: a self-audit by area.
  - `docs/REFERENCES.md`: citations; entries not yet checked are marked *to confirm*.
  - `./benchmark.sh`: one command for reset, run and report.
  - README demo steps brought up to date.
- **CAKE baselines (`FIXED_CAKE`, `ADAPTIVE_CAKE`) · DONE (6 December 2026).**
  - Laboratory agent: a policy may ask for one CAKE queue per direction (`queue: "CAKE"`), checked by kernel read-back like every other policy; with `autorate` limits the agent also runs cake-autorate, installed separately and never copied into the repository. Tests: `lab/tests/test_cake.py` (23, no kernel needed).
  - Backend modes `FIXED_CAKE` and `ADAPTIVE_CAKE`, LIVE only (the simulator has no CAKE model, so a simulated request is refused): `backend/tests/test_cake_modes.py` (17). `compare_live --cake` adds them to a batch.
  - The WSL kernel lacks CAKE; `lab/scripts/build-cake-module-wsl.sh` built the module from Microsoft's source for the running kernel and loaded it (5 December 2026). Three real-kernel tests in `lab/tests/test_laboratory.py` pass. cake-autorate v3.2.2 installed with `lab/scripts/install-cake-autorate.sh`.
  - Smoke run on the drop: fixed CAKE never recovers (p95 691 ms), like fixed FQ-CoDel; CAKE + autorate adapts (its log shows 95→99 Mbps, then about 12–27 Mbps after the drop to 20 Mbps) and holds delay around its default 30 ms target (p95 107 ms). It also cut upload to about 2 Mbps, because round-trip pings cannot tell which direction is busy.
  - Measured: 10 seeds × 3 scenarios × (fixed CAKE, CAKE + autorate, fixed FQ-CoDel, Mode 3) = 120 valid runs in `backend/evaluation/results/mode_comparison_live_cake.json`; 1 run was invalid (laboratory fault), kept on record and measured again with `--resume`. Shown in `docs/RESULTS.md` ("CAKE baselines") and on the Results page.
  - Steady link: fixed CAKE has the lowest 95th-percentile delay on ISO (1.5 ms; fixed FQ-CoDel 2.8, Mode 3 11.1, CAKE + autorate 59.6); on three TVs CAKE fixed and adaptive are tied (2.6 and 2.5 ms; Mode 3 16.6).
  - Speed drop: Mode 3 recovers in 10 of 10 runs (5.7 s) with 95th-percentile delay 27.7 ms, loss 0.03% and Quality of Outcome 100; CAKE + autorate 107 ms, 1.62%, 20, recovered in 1 of 10; fixed CAKE and fixed FQ-CoDel never recover (about 700 ms).
  - Full lab suite in WSL after the batch: 212 pass, including the real-kernel CAKE tests.
- **Soak test (`backend/evaluation/soak.py`) · PASSED (6 December 2026).** An hour of back-to-back LIVE runs of the shipped mode, each opening a 20 s priority lease. After every run: backend and agent memory, agent threads, open files and child processes (authenticated agent endpoint `GET /process`), shaping left in the kernel, leases still active, watchdog recoveries, and whether the computer stayed awake. Growth is judged first quarter against last quarter. Verdict logic tested (`backend/tests/test_soak.py`, 14).
  - Attempt 1 (`soak_before_retention_fix.json`): **failed on backend memory**, +6.5 MB per run in a straight line (173 → 356 MB over 28 runs). Cause: the experiment manager kept every finished run, with its samples and history, for ever. Fix: `backend/app/runtime/retention.py` keeps the 20 most recent finished runs and 10 unstarted ones; running runs are never forgotten, and LIVE runs stay on disk as recordings (`backend/tests/test_retention.py`, 6). Kept outside the fingerprinted controller files because it does not change any control decision. The soak keeps 3 runs so the window fills early, and leaves the first 4 samples out of the growth checks. The soak's own Windows memory reading was also broken (a 64-bit handle cut to 32 bits) and was fixed.
  - Attempt 2 (`soak_laptop_slept.json`): memory flat, but the laptop slept from 05:17 to 11:28 (Windows power log); heartbeats stopped and the agent's watchdog installed its verified safe profile, as designed. Long jobs now ask Windows not to sleep (`backend/evaluation/keep_awake.py`, used by the soak and `compare_live`), and the soak checks that the computer stayed awake.
  - Attempt 3 (`soak.json`): **passed every check**: 30 runs in 61.3 minutes, 0 invalid; backend memory growth −8.8 MB (limit 50), agent +4.6 MB (limit 20), open files, threads and child processes unchanged, no leftover shaping, no stuck leases, no watchdog recoveries, longest gap between runs 2.1 minutes.
- **Steady-link probing cap · TRIED AND REVERTED (6 December 2026).** The capacity estimator treated two busy ticks with delay between 5 and 15 ms at our own shaped rate as the link's limit and stopped probing above it, without lowering the estimate. Rule set before the batch: keep only if steady-link 95th-percentile delay improves beyond the A/A noise and drop recovery is not worse. Batch (`mode_comparison_live_soft_limit.json`, 90 runs + 1 INVALID refilled; fixed FQ-CoDel, Mode 2, Mode 3 x 3 scenarios x 10 seeds): Mode 3 ISO p95 9.3 ms against 11.1 (CAKE-batch session) and three TVs 17.7 against 16.6, both inside the noise (Mann-Whitney p 0.31 and 0.62). On the speed drop the median p95 fell (15.2 against 27.7 ms) but seed 2004 took 20.7 s to recover at 207 ms p95, worse than any of 40 earlier Mode 3 drop runs (at most 7.3 s): holding the estimate while delay sat in the 5 to 15 ms band can delay the reaction to a real drop. Reverted with its tests. The same batch confirmed the agent memory cap: +5.5 MB over 92 runs, against about 18 MB expected without it.
  - The agent's memory still rose slowly (about 0.2 MB per run). Cause: every policy change stored a snapshot of the kernel's read-back text and the applied request, never trimmed. Now the 64 most recent of each are kept (`lab/agent/enforcement.py`, `lab/tests/test_agent_memory.py`, 3); a re-applied policy also becomes the newest again, so a restore rebuilds the right one.
- **IPv6 / dual-stack · TESTED (7 December 2026).** The lab namespaces carry IPv4 and IPv6 (unique local addresses `fd00:200:1::/64`, `fd00:200:2::/64`, `fd00:200:3::/64`, IPv6 forwarding on the gateway and ISP). The agent installs every class filter and flow counter once per family (`tc` u32 `ip` and `ip6` selectors; IPv6 extension headers are not parsed), the IFB redirect uses `protocol all`, and each lab flow can run over either family. Counters report bytes per family. New scenario `dual_stack_call` (LIVE only; the simulator has no address families) runs the call, web and big download over IPv6. Tests: 11 unit and 2 real-kernel lab tests. LIVE batch of 40 runs (+1 invalid, measured again) in `dual_stack.json`: delay matches IPv4 within noise for every mode; Mode 3 TV-stream delivery was low in some runs of both scenarios; explained and fixed below. The three published scenarios remain IPv4.
- **Two controller faults found from recordings · FIXED, LIVE check in progress (7 December 2026).** Investigating the low TV-stream delivery above. (1) **Deadlock.** Model 1 briefly labelled the TV stream as web browsing and the policy put it in the web class (1 Mbps). Limiting the big download then left the 100 Mbps link a third used, so the capacity estimator saw no saturation and its estimate went STALE after 5 s; from then on the Safety Guard's `capacity_fresh` check refused every re-apply (93 rejections), and the stream stayed capped for 90 s although Model 1 had corrected itself. Fix (`safety_guard.py`): a stale estimate no longer blocks a proposal sized to no more than the total already installed, since it relies on no new capacity. (2) **Downward spiral.** In another run the estimator cut the shaped rate from 54 to 9 Mbps while measured delay stayed 20–77 ms; the emulator's own record shows the provider queue held only 1–6 ms throughout, so lowering our rate could not help. A laboratory experiment ruled out the delay probe waiting in our own default class (18.2 ms with the class saturated); the source of that delay is not yet identified. Fix (`capacity.py`): once the delivered rate is below half of where the delay episode began and delay is still at least half its level then, the estimate is held (reason `DELAY_NOT_RELIEVED_BY_LOWER_RATE_HOLDING_ESTIMATE`) and kept fresh; a real link limit, where lower rates do remove the delay, is unaffected. Each fix has a test that fails without it (the spiral test drives the estimate to 0.28 Mbps without the hold). Both change fingerprinted controller files, so the published LIVE comparison must be measured again.
- **Final LIVE batch · DONE (7 December 2026).** One interleaved batch on the final controller code: 3 scenarios × 7 arms (No QoS, fixed FQ-CoDel, Modes 2–4, fixed CAKE, CAKE + autorate) × 10 seeds, plus 30 A/A runs = 240 runs; 1 invalid (laboratory fault), kept on record and measured again with `--resume`. Raw file `mode_comparison_live_final.json`; `evaluation/publish_batch.py` splits it, without changing any run, into the two published files (`mode_comparison_live.json`, `mode_comparison_live_cake.json`). The RESULTS.md "predates the current controller code" warning is gone. Findings: as before, fixed CAKE and fixed FQ-CoDel are best on a steady link and never recover from the drop; Mode 3 recovers in 10 of 10 (6.0 s, p95 25.9 ms) against cake-autorate 3 of 10 (p95 104 ms). Rules (Mode 2) had lower p95 delay than Mode 3 on ISO (3.0 against 10.4 ms) and after the drop (12.1 against 25.9 ms); Model 1's measured gain is classification accuracy (98/84/64% against 80/68/38%). Mode 4 still does not beat Mode 3. A/A noise 1.4 / 9.6 / 10.1 ms.
- **10-seed LIVE comparison · DONE (5 December 2026), superseded by the final batch.** 180 valid runs (3 scenarios × No QoS, fixed baseline, Modes 2–4 × 10 seeds) plus 30 A/A runs, published as `backend/evaluation/results/mode_comparison_live.json`; the earlier 3-seed batch is kept as history. 3 runs were invalid (the agent timed out while other work loaded the laptop) and were measured again with `--resume` on unchanged controller code.
  - The fixed FQ-CoDel baseline has the lowest 95th-percentile delay on both steady scenarios (2.8 and 5.2 ms against 10.0 and 18.3 ms for Mode 3), beyond the A/A noise (3.1 and 4.3 ms), and never recovers from the drop (682 ms). Modes 2–4 recover in 5.6–6.2 s.
  - Model 2 verdict on 10 paired seeds: not kept; QoSense ships Mode 3.

## Model 2 trained and measured, 4–5 December 2026 · TESTED

**Offline (`python -m ml.model2.final`, run once).** Splits by collection batch:
63 runs train, 21 validation, 21 test. Thresholds and calibration were chosen
on validation; the test runs were scored once. Model 2
`m2-20261204-803c7f7d` passed all three rules fixed beforehand: within 30
false alarms per hour it caught more congestion onsets than the rule-based
early warning (which had no threshold inside that budget), it ranked windows
better (PR-AUC 0.246 against 0.055), and its calibrated probability beat the
base rate (Brier 0.032 against 0.036). It is modest: 8 of 20 test onsets
caught, 6.5 false alarms per hour, a median 2 s ahead, and only 1 in 4 caught
early enough (4 s) for the controller to act first. Full report:
`docs/MODEL_2_REPORT.md`. The test split is now spent; the script must not be
re-run on it.

**Merged into the backend** from the development copy kept apart during the
collection: congestion predictor (Mode 4 and LIVE only), alarm-driven early
switch in the policy engine, Safety Guard `prediction_valid` and
`preemptive_budget` (2 per minute), Mode 4 in the LIVE comparison, build
`0.2.0-round2`. Laboratory flows now take their device from the scenario plan
(`app/lab/source.py`), so recorded runs draw on the right devices.

**LIVE comparison, all four modes** (36 runs, 3 per cell, same seeds,
published in `docs/RESULTS.md`). Model 2 ran in every Mode 4 run: in the disc
image scenario it raised one high alarm and made one early switch per run; in
the other two it never alarmed, so Mode 4 behaved as Mode 3 there. Under the
rule agreed in `ROUND_MAPPING.md` (keep Model 2 only if Mode 4 clearly lowers
the 95th-percentile delay of calls and games), the paired median favoured
Mode 3 in all three scenarios (+7.9, +16.1 and +0.7 ms). **Verdict: Model 2 is
not kept; QoSense ships Mode 3.** Mode 4 stays selectable and replayable,
labelled with the verdict, on the Results page and in `docs/RESULTS.md`
(computed by `evaluation/model2_verdict.py`, shared by both). The 10 seeds the
rule needs to claim a win were not run, because the 3 run already point the
other way. One observation, not a claim: in the disc image scenario Mode 4 let
the download move more data (784 MB against 485 MB) while calls still waited
only about 1 ms.

**Also fixed.** Listing recordings loaded every recording in full: with 351
laboratory recordings the results page waited over 50 s. Listing now reads
only each file's summary (same values, tested), the results page reads only
the curated replays (0.16 s), and only replayed recordings are held in memory.

**Three-dimensional view checked with WebGL, 5 December 2026.** Screenshots
of a replay with real 3D rendering (software WebGL 2.0): devices, traffic
types, labels, the download queue and camera rotation all render correctly,
with no console errors. Fixed from that check: the colour legend covered the
nearest devices (moved to the empty top-left corner, one line); the Detect
step counted only flows sending at that instant while Classify counted all
of them (both now count every flow, with "sending right now" shown apart);
an inconclusive verification now says why (too few measurements) and that
the change stays until the next check.

Tests: backend 436, dashboard 74, lab 158 (in WSL); lint and type checks clean.

## Dashboard clarity pass, 4 December 2026 · TESTED

A review of every page as an evaluator would see it. Fixes, all frontend-only unless noted:

| Change | Where | Why |
|---|---|---|
| Flow table showed "Unknown" beside a 100 % confidence | `store/useQoSenseStore.ts` | The flow list was stored once at detection and never updated. A classification now updates the flow at once, and the list is re-read from the server every 2 s while snapshots arrive. A user correction is never overwritten |
| Run clock stayed at 00:00 | `store/useQoSenseStore.ts` | The clock now advances from each snapshot of the current run |
| Duplicate React keys; events applied twice after a reconnect | `components/primitives.tsx`, store | Path stages keyed by position; an event already held is ignored |
| Cinematic camera zoomed into nodes; labels grew until they covered the scene | `scene/NetworkTopology3D.tsx`, `scene/nodes.tsx` | One steady overview with bounded drag and zoom (as this table already specified). Labels are fixed-size; rates appear only for the selected device |
| 2D fallback cut off the Internet node and the nearest devices | `scene/Topology2D.tsx` | Depth axis fitted to the frame |
| Throughput and latency charts drawn about 20 px tall | `theme/global.css`, `components/charts.tsx` | Side panels keep their height; only the event list absorbs the rest |
| Truncated or raw mode names ("Classifier o…", "Full qosense") | `lib/modes.ts` | One naming of the four modes, matching `docs/RESULTS.md` |
| Raw codes (`VIOLATION_MIN_HOLD_NOT_SATISFIED`, `MODEL_NOT_READY`, profile names) | `lib/labels.ts` | Plain names everywhere; the raw code stays as a tooltip; an unknown code is shown as itself, never given an invented meaning |
| No single place said what the controller is doing | `components/DecisionStory.tsx` | A seven-step strip on the overview (detect, classify, predict, decide, safety check, apply, verify), each line derived from a backend value. A simulated apply never reads as a Linux install |
| Model 1 probabilities not shown | `panels/observation.tsx` | Per-class probability bars when Model 1 produced them |
| Outdated "Phase 5 / Round 2" rows and build label | pages; backend dev copy | Rows removed; backend message and build version updated in the Model 2 merge set |
| Model artifact shown as an absolute Windows path | `pages/pages.tsx`; backend dev copy | Shown relative to `app/`. The API change is in the Model 2 merge set, so the host's folder names are not published |
| Missing favicon (404), plain loading text | `public/favicon.svg`, `App.tsx` | — |

Tests: `frontend/src/test/clarity.test.tsx` (12 new). Frontend total 55, typecheck and lint clean.

### Unattended evaluation, 4 December 2026 · TESTED

The submitted dashboard is evaluated by someone working alone, with no team member present. It now explains itself:

| Change | Where |
|---|---|
| **Start here** page (the default): one-sentence purpose, the measured laboratory result for the main scenario (extra call delay, jitter, classification accuracy, and the download trade-off), two one-click replays of real recorded laboratory runs (the problem, then the fix), how it works in seven steps, and how to read the data-mode badges | `pages/Welcome.tsx` |
| **Results** page: the published LIVE comparison per scenario, a delay bar per mode, every metric in plain words with its range, a replay button per mode, and an honest reading (rules and Model 1 protect equally; Model 1 classifies better; downloads pay the cost; Mode 4 absent until measured) | `pages/Results.tsx`, `lib/results.ts` |
| Read-only `GET /api/v1/results/live`: serves the numbers in `evaluation/results/mode_comparison_live.json` unchanged, with a curated recording per cell | `backend/app/api/v1.py`, `tests/test_results_api.py` (3) |
| **What just happened** captions on the overview, one sentence per event or measured congestion change; a replayed install reads "at recording time", a simulated one "applied to the simulator" | `components/Captions.tsx` |
| A banner when a run ends (after the problem: "Watch QoSense fix it") so there is no dead end | `components/NextStep.tsx` |
| Menu grouped: Start here, Network Overview, Results, Run a scenario; the rest under "Engineering detail". Scenario parameters folded under "Advanced settings"; starting a run opens the overview | `components/AppShell.tsx`, `panels/ExperimentRunner.tsx` |
| Chart axis labels were clipped ("150 ms" drawn as "0ms"); pages now open at their top | `components/charts.tsx`, `components/AppShell.tsx` |

Tests: `frontend/src/test/judge.test.tsx` (11). Frontend total 66; backend API, results and replay tests 51 passed.

## Replay, extra measurements and the Round 1 claims check, 3 December 2026

| Item | Where | Notes |
|---|---|---|
| **REPLAY data mode** | `app/replay/`, `GET /api/v1/recordings`, data-source selector in the dashboard | Every LIVE run is recorded (events in order, plus the REST-visible state after each tick). A replay re-publishes them with original timing; every event and value is relabelled `REPLAY`, summaries are marked `[Recorded]`, a recorded `APPLIED` is shown as "Applied (recorded)", and leases and corrections are refused with 409. Recordings are found only by lookup, never by path. 20 tests in `tests/test_replay.py`; mutation-checked |
| **`APPLIED` can never be `SIMULATION`** | `EnforcementResult` validator | Only a real read-back (LIVE) or the record of one (REPLAY) |
| **Persistent agent connection** | `app/lab/client.py` | One pooled keep-alive connection per client; a test against a real local server counts 1 connection for 20 requests (the old code: 20) |
| **Call and game packet loss, bulk stall seconds, fairness between streams** | `evaluation/compare_live.py` | Scored from the generators' own counts and the lab plan; the controller sees neither. Needed to check the submission's targets |
| **`./demo.sh <scenario>`** | repository root | One command per scenario in Modes 1, 2 and 3 on the laboratory, as the submission described |
| **Round 1 claims check** | `docs/ROUND1_CLAIMS_CHECK.md`, `evaluation/report_claims.py` | Every claim and target of the submission against the prototype; verdicts computed from measured results, thresholds read from the code |
| **`app/config.py` in the code fingerprint** | `evaluation/code_fingerprint.py` | A changed default (hold time, step limit) now marks LIVE results stale too |

## Gateway-only measurement, watchdog and fault injection, 3 December 2026

Prompted by the Round 2 Technical Recommendation (Rev. 2). Every item was
confirmed in the code before it was changed, and every fix has a test that
fails when the fix is removed.

| Finding | Evidence | Fix |
|---|---|---|
| **The controller could see the emulated provider's queue** (Recommendation R13) | `LabSource._direction_sample` reported the download queue as `max(gateway, bottleneck)`; the same merge existed in the simulator | The controller, the capacity estimator, the dashboard and any future model see the gateway's own queue only. The provider's queues (now both directions) are returned separately as `emulator_truth`, for labels and validation. Bufferbloat is judged from delay, as a real gateway must. Tests: `test_lab_source_boundary.py`, `TestEmulatorTruthBoundary` |
| **Offered rate was a copy of served rate** (R13) | `offered_bps=served_mbps` in LIVE | Offered and served are measured per direction from the gateway's own interface counters (`direction_rates`). Real kernel test: download offered ≥ served under shaping |
| **The watchdog was never connected** | `Watchdog.check()` had no caller; nothing installed the known-safe profile; the watchdog ran inside the process it was meant to watch | Moved to the laboratory agent (`lab/agent/watchdog.py`): arms on a verified controller policy, installs the known-safe profile after 3 s without a heartbeat and verifies it, or removes shaping and verifies that. Removes shaping left by an earlier agent at start-up. The controller heartbeats after every completed LIVE tick and resynchronises after a recovery |
| **The measurement-freshness check could never fail** | The runtime passed `measurement_age_seconds=0.0` to the Safety Guard | The real age of the last tick with a usable delay measurement is passed |
| **A silent probe read as zero delay** | An empty probe window produced `added_delay_ms = 0.0`, which the capacity estimator would treat as headroom | Ticks carry `measurement_valid`; invalid ticks feed neither the capacity estimator nor the decision and verification windows |
| **A failed rollback was reported as a rollback** | On a `tc` error mid-apply the agent returned `FAILED_ROLLED_BACK` without checking the restore; with a persistent fault the gateway was left half-configured | `FAILED_ROLLED_BACK` only when the restore is verified; otherwise shaping is removed, verified, and `FAILED_SAFE_MODE` returned |
| **Traffic-control changes were not serialised** | API requests and (now) watchdog recovery run on different threads | One lock (`TC_LOCK`) around apply, restore and clear |
| **A results file could predate its own code** | The stale-results warning compared file times with the results file's *end*; code edited during a batch went unnoticed | `compare_live` records a hash of every controller source file at the batch's start; the report names every file that differs |

**Fault injection** (`docs/RESULTS.md`): a LIVE controller process killed
mid-run was replaced by the verified safe profile 2.45 s after the kill (3.09 s
after its last heartbeat; apply and read-back 84 ms), with probe delay
unchanged at 18.4 ms. An agent restarted with a policy installed removed it and
verified the gateway unshaped 22 ms after starting. The root suite repeats
heartbeat silence, a read-back mismatch, transient and persistent `tc` errors
and orphaned shaping against the real kernel.

## Realistic laboratory traffic, 3 December 2026

Streams are now on/off and web flows bursty with small segments (see
`lab/README.md`). **Superseded:** this batch ran while the controller could
still see the emulated provider's queue (limitation 18). On the current code
the delay comparison is mixed; see `docs/RESULTS.md`. On this traffic, at the
time, Model 1 showed a QoS gain over the rules:

| Scenario | Rules (Mode 2) | Model 1 (Mode 3) |
|---|---|---|
| Disc image during a call: median / p95 added delay | 0.51 / 12.6 ms | 0.17 / 4.4 ms |
| Bottleneck drop: recovery / p95 | 21.0 s / 270 ms | 17.6 s / 185 ms |
| Three streams plus gaming: median added delay | 2.6 ms | 0.40 ms |
| Classification accuracy, per scenario | 83% / 69% / 37% | 99% / 89% / 72% |

Against no QoS: 281, 392 and 82 ms median added delay respectively, and the
drop never recovered. Without QoS the streams received only 62% and 36% of
their planned rate in the first two scenarios; with either QoS mode 107% and
66%. Costs: bulk volume is lower with QoS (disc image 1,010 MB without, 620 MB
rules, 328 MB Model 1), and in the three-stream scenario the streams receive
72% (rules) and 64% (Model 1) against 90% without QoS. Three repeats per cell.

## Throughput fix, 29 November to 3 December 2026

The spike fix left the controller erring towards low delay over link use. A
laboratory trace found three causes, each fixed and tested:

| Cause (measured) | Fix |
|---|---|
| A flow that started, or was relabelled, after the last policy application stayed in the default class, because laboratory port filters were installed only at application: one television received 0.6 of its 16 Mbps for a whole run | The runtime re-applies when the flow-to-class mapping changes, under the normal hold time |
| With delay near zero, `KEEP_CURRENT` won and froze the installed rates: a 45 Mbps link was held at 25 Mbps for a whole run | Keeping the profile now refreshes its rates to current capacity; the material-change rule still prevents churn |
| Refreshing to the estimate then ran into the link repeatedly (simulated delay p95 up to 32 to 49 ms) | After a backoff the estimate may approach, but not pass, the rate at which delay appeared for 30 s, like TCP's slow-start threshold |
| A refresh could land before the previous change was verified | Non-urgent changes wait for verification; only a tightening may interrupt it |

Laboratory, 27 runs, against the spike-fix version (`docs/RESULTS.md`):
television streams 40% to 67% of planned rate with rules and 54% to 63% with
Model 1; disc image download with Model 1 332 to 699 MB median. Median added
delay is unchanged at about 0.4 to 2.5 ms, but the 95th percentile rose from
under 4 ms to 9 to 16 ms in the disc image and television scenarios: probing
for capacity now touches the link occasionally. In the bottleneck drop, bulk
received less (rules 197 to 145 MB).

## Adversarial review, 28 November 2026

A review of all uncommitted changes across four lenses (safety and honesty,
control-loop logic, measurement validity, test quality). Every suspected defect
was reproduced before it was fixed; nothing was fixed on suspicion alone.

| Finding | Evidence | Fix |
|---|---|---|
| Simulated clock and API leases disagreed | A run started 2 minutes after creation judged a 60 s lease against a clock 2 minutes behind, keeping it active about 3 minutes | The simulated clock is re-anchored to wall time on start and resume; regression test |
| A greedy flow in a delay-sensitive class could claim the protected tier | A 90 Mbps transfer labelled interactive got an 82.7 Mbps guarantee and shrank a real game's from 1.1 to 0.78 Mbps | Each delay-sensitive class is capped at the larger of 10 Mbps and 30% of the budget; the game keeps 1.1 Mbps; tests |
| The README still described Model 1 as never used and showed pre-fix simulation figures | Text against current code and results | Corrected; figures now point to `docs/RESULTS.md` |
| `docs/RESULTS.md` could present LIVE figures measured on older controller code | Controller files newer than the result file | The report now warns automatically, naming the changed files |
| A new probing test passed even with probing disabled | Mutation: probe factors set to 1.0, test still passed | Assertion added; the mutant is now caught |
| The hold-time exemption for tightening was only covered indirectly | Mutation: every resize treated as tightening, caught only by an unrelated test | Direct test: changes inside the hold are only ever tightenings; it catches the mutant |

Checked and found sound: the Safety Guard's freshness exemption only passes
proposals that install nothing; correction endpoints accept only a class
name and refuse `UNKNOWN` and unknown flows; a supplied scenario definition
cannot be reached from the public API and is refused for LIVE; the 1000 Mbps
upload parent is within the agent's validated bound; probing cannot stall
below the link, because its 15% lead exceeds the 10% material threshold.

## Real-world runs, router-style marking and the packet-header test, 8 December 2026

- **Real-world LIVE runs · TESTED.** 72 runs, 1 marked invalid by the testbed checks and repeated: 4G traces (steady and fluctuating), M-Lab India median and lower quarter, FCC US DSL, and recorded application traffic. Modes 1, 2 and 3 plus fixed FQ-CoDel; 3 seeds each. Results in `backend/evaluation/results/real_world_*.json`, `docs/RESULTS.md` (real-world section) and the Results page.
  - Fluctuating 4G: Mode 3 95th-percentile added delay 9.2 ms, Mode 2 93.4 ms, fixed FQ-CoDel 46.2 ms, no QoS 488 ms. Mode 3's TV streams got only 37% of their planned rate there.
  - **Known weakness found:** on the slower Indian link (8.3 Mbps), the protected traffic is larger than the link, so every mode fails calls. The adaptive modes fail worse than fixed shaping, because their capacity estimate is 72–75% off in every run. It is not fixed; a fix changes controller code and needs the batches re-run.
- **Estimated voice-call quality (MOS) · TESTED.** See the Quality of Outcome entry above.
- **Router-style marking (optional) · TESTED, LIVE smoke only.**
  - Code: `lab/agent/marking.py`. Wired into `lab/agent/enforcement.py`; `nft` added to the agent's executable allow-list. Turned on at the agent with `QOSENSE_LAB_MARKING=CONNECTION_MARK`; the default stays the port filters.
  - How it works: nftables connection marks, `fw` filters, and the `tc` `connmark` action on the download redirect. A mark generation per policy re-marks running connections when the policy changes.
  - `APPLIED` requires the nftables rules, the `fw` filters and the `connmark` step to be read back from the kernel.
  - WSL: `lab/scripts/build-cake-module-wsl.sh` now also builds `act_connmark`. Installed nftables 1.0.9 from Ubuntu.
  - Tests: `lab/tests/test_marking.py` (12, no root), plus 4 real-kernel tests in `TestConnectionMarking` (both directions, IPv6, re-marking a running call, clean removal). Full lab suite: 265 passed.
  - LIVE smoke test: 4 runs (Modes 2 and 3; download during a call and the speed drop; 1 seed), all valid, in `backend/evaluation/results/marking_smoke.json`. Three are inside the published range. Mode 3 on the download case gave 15.5 ms at the 95th percentile against a published 6.8–12.9 ms; one run cannot say whether that is noise.
  - Not used for any published comparison.
- **Packet-header features as a second opinion · TESTED offline, NOT shipped.**
  - Code: `backend/ml/experiments/header_second_opinion.py`; tests `backend/tests/test_header_experiment.py` (5). Result: `backend/evaluation/results/header_second_opinion.json` and `docs/RESULTS.md`.
  - The hybrid barely changes macro-F1 (0.527 to 0.530 without VPN), because the counter model is unsure on fewer than 1 window in 200. Headers on every decision: +0.028 without VPN, −0.104 through VPN.
  - The dataset labels whole captures, not connections, so all scores are low and the answer is uncertain.
  - Decision: kept as a documented design, not added to the controller.

## Model 1 version 2 and a capacity floor, 8–9 December 2026 · TESTED, NOT shipped

Two candidate changes were measured LIVE on the full batch (240 main runs, 72 real-world runs) and rolled back, because together they did not improve on the shipped controller. The shipped code is the 7 December controller; its code fingerprint matches every published result file.

- **Model 1 version 2.** Retrained on simulated households plus 13,324 windows of real recorded traffic (Encrypted VPN dataset; `backend/ml/real_dataset.py`, `python -m ml.train_model1 --real-dataset ...`). On held-out real recordings it raised accuracy from 29.9% to 43.2%, but it was less accurate than version 1 on the laboratory scenarios, so version 1 stays.
- **Arrived-rate floor in the capacity estimator.** The download estimate was not allowed below the rate arriving across the link. It reduced the capacity error on the slow Indian link but did not fix that link, and it slowed recovery after the speed drop, so it was removed.
- Kept for the record: artifacts, report, code and tests in `archive_v2_shelved/`; raw LIVE results in `backend/evaluation/results/archive_model1_v2_shelved/`. Packet-header round 2 (`header_second_opinion_v2.json`) used version 2 as its base.

## Interface redesign and real routing, 10 December 2026 · TESTED

The dashboard was rebuilt around a new approved visual direction and three
workflow changes. No backend, machine-learning or laboratory code changed, and
no measured value, label or honesty rule changed: every published number still
comes from the same server responses as before.

- **New visual direction**, recorded in `docs/design/DESIGN_REFERENCE.md` and
  specified in `docs/UI_SPEC.md` section 1. It replaces Deep Teal & Bronze,
  because the dark operations-centre look read as a generic
  artificial-intelligence dashboard and carried dense tables less legibly.
  `CLAUDE.md` and the original build-pack documents still name the old
  direction; they record the brief as it was given.
- **One colour table.** `frontend/src/theme/palette.ts` is the only place a
  colour is defined; `theme/tokens.css` mirrors it for the stylesheet. No
  component file and no stylesheet rule contains a hexadecimal colour, and a
  test fails if one appears.
- **Real routes.** `frontend/src/lib/router.ts` adds history-application
  routing with no new dependency: `/`, `/run`, `/results?scenario=…` and
  `/details?section=…`. The back button, a reload and a shared link all work.
  Both hosting paths already rewrite unknown paths to `index.html`.
- **Five pages instead of nine**, with every panel on exactly one page. The
  sidebar became a top bar; the six-tile metric strip became a run bar that
  appears only while a run exists; errors became one toast region; settings
  became a drawer.
- **Home hero chart.** `backend/evaluation/export_hero_series.py` exports 238
  points from two curated recordings in `backend/replays/` to
  `frontend/src/data/hero_series.json`. The figure names its source
  recordings; nothing on it is invented.
- **Accessibility.** Every colour used as text passes WCAG AA on both white
  and the cream canvas, asserted by test; tabs answer the arrow, Home and End
  keys; a disabled button states its reason in visible text linked by
  `aria-describedby`; `prefers-reduced-motion` stops all non-essential motion.
- **Dependencies added**, pinned: `lucide-react` 1.89.0 (ISC) for icons and
  `@fontsource-variable/inter` 5.3.1 (OFL-1.1) for the self-hosted Inter
  typeface. Both are listed in `THIRD_PARTY_NOTICES.md`. No font request goes
  to a third-party service.
- **Tests:** 113 frontend tests pass (was 81), including a new
  `design.test.tsx` that checks palette-and-token parity, contrast, the two
  keyboard-driven controls, and that the removed visual tells — glyph icons,
  middle-dot meta strings, gradients, shadows, capitalised labels and inline
  colours — stay removed. `tsc --noEmit`, `eslint --max-warnings 0` and
  `vite build` are all clean. Backend tests were not re-run, because no
  backend file changed.

**Not done:** responsive layout was checked by hand rather than by an
automated viewport test, and no screenshot test guards the layout.

## Landing rebuild and an offline dashboard, 12 December 2026 · TESTED

Frontend only. No backend, machine-learning or laboratory code changed, and
no measured value or honesty rule changed. One backend script was added, and
it only reads what is already published.

- **Home rebuilt** (`frontend/src/pages/Landing.tsx`, with
  `frontend/src/pages/home/HeroArt.tsx` and
  `frontend/src/pages/home/PacketLanes.tsx`). Ten bands, after a pass against
  the design laid out in Figma: a full-bleed hero over a hairline measuring
  grid, with a capitalised masthead, a headline whose three lines rise into
  place, a serif explanation, the measured claim and four cards that float at
  the edges of a wide screen, two of them carrying a recorded figure and a
  sparkline of the run it came from; the recorded delay chart framed as a
  window with a "Replay the drawing" control; the measured results, counting
  up once, with the cost of the trade; a marquee of what the claim rests on;
  the two-lane queue illustration, labelled as an illustration, and four
  moments read from the recordings; the seven pipeline steps lit in turn; four
  cards for the five-minute judge path; the limits; the questions; and one
  inverted closing band. `docs/UI_SPEC.md` section 3 describes each band.
- **Its own stylesheet.** `frontend/src/theme/landing.css`, loaded after
  `global.css`, which lost the blocks it replaces. The always-dark `.on-dark`
  band is gone with the hero it was built for: the rebuilt hero sits on the
  reader's canvas in both themes, and the one inverted band uses `--ink` and
  `--on-ink`.
- **Scroll reveal that cannot hide anything** (`frontend/src/lib/motion.ts`,
  `frontend/src/components/Motion.tsx`). With no `IntersectionObserver` every
  band starts in its finished state; an observer that has said nothing within
  2.5 seconds is given up on, and every band still waiting is shown at once,
  including those that mount later with the results. The reduced-motion rule
  now zeroes animation delays as well as durations, so nothing waits to
  appear. Covered by `frontend/src/test/landing.test.tsx`.
- **The dashboard works with no server.**
  `backend/evaluation/export_results_snapshot.py` captures
  `GET /api/v1/results/live` verbatim into
  `frontend/src/data/results_snapshot.json` (181 runs, 3 scenarios), with the
  replay recording ids removed because a replay needs the server. When the
  server cannot be reached, Home and Results read that copy and say so in one
  sentence wherever its numbers appear (`frontend/src/components/Offline.tsx`);
  the two hero buttons then redraw the recorded chart on the page instead of
  offering a step-by-step replay they cannot run; and Run, Real data and Under
  the hood show an offline preview — what the page does, what you would do on
  it, the recorded chart, and a way back or a retry — instead of a dead end.
  The snapshot is used only on a failed request: a server that answers
  `available: false` is still believed.
- **Guards kept, with two recorded exceptions.** `design.test.tsx` still fails
  on a hexadecimal colour in a component, a shadow, a glyph icon or a middle
  dot, and it now holds `landing.css` to the same rules. The gradient guard is
  stated as what it always meant — no colour wash — so a gradient may draw the
  hero's hairline grid or fade the marquee's edge as a mask, and nothing else.
  Exactly one capitalised selector is allowed, `.home-hero__eyebrow`, which
  the client asked for by name.
- **Checks.** `tsc --noEmit`, `eslint --max-warnings 0`, 163 frontend tests in
  10 files, and `vite build` all pass. The backend was not touched; its 544
  tests were last run against this code on 12 December 2026.

## Landing page, dark theme and guided tours, 10 December 2026 · TESTED

Three additions to the interface, on top of the redesign above. Again no
backend, machine-learning or laboratory code changed, and no measured value or
honesty rule changed.

- **Landing page** (`frontend/src/pages/Landing.tsx`, replacing `Welcome.tsx`).
  A full-length page in seven bands: the hero and its recorded chart, the four
  recorded moments of the two-minute run, the measured results, the seven
  pipeline steps, **what QoSense does not do**, four real questions, and the
  ways into the application. Every figure is read from
  `GET /api/v1/results/live` or from the bundled recordings; a section whose
  numbers are not published does not render, so no placeholder figure can
  appear.
- **Dark theme.** Both themes live in `frontend/src/theme/palette.ts` and are
  mirrored by a `[data-theme='dark']` block in `tokens.css`. The theme starts
  from the operating system's `prefers-color-scheme`, a toggle in the top bar
  overrides it, and the settings drawer offers System, Light and Dark. A
  script in `index.html` sets the theme before the first paint, so there is no
  flash of the wrong theme. The charts and the three-dimensional scene read
  live views of the palette rather than copies, so they repaint with the rest
  of the page. Every colour in the dark theme meets the same contrast bars as
  the light one, asserted by test.
- **Guided tours** (`frontend/src/lib/tours.ts`,
  `components/GuidedTour.tsx`). One short tour per page — landing 5 steps, Run
  7, Real data 3, Results 6, Under the hood 3 — pointing at the real controls
  through
  `data-tour` anchors. Each opens once per reader, is remembered per version in
  `localStorage`, and is replayed from the question mark in the top bar. A step
  whose element is not on the page is skipped, so a tour never points at
  nothing. Escape, Skip, the close button and the arrow keys all work.
- **Tests:** 159 frontend tests pass (was 113), with new `theme.test.tsx` (8)
  and `tour.test.tsx` (10), and `design.test.tsx` now checking parity and
  contrast for **both** themes. `tsc --noEmit`, `eslint --max-warnings 0` and
  `vite build` are clean, and the 544 backend tests still pass.
- **Rebased onto the Real data run page** (commit `460bd04`). That page, the
  Run page's "Network link" control and their tests were brought into the new
  interface: the page gained a real address (`/real-data`), a place in the top
  bar and its own guide, and its text glyph and middle-dot meta strings were
  replaced, which is what the design guard is there to catch.

**Not done:** the landing page and both themes were reviewed by eye, not by an
automated visual or viewport test.

## Known limitations and risks

1. **Model 1 is trained on simulation only.** It is evaluated, never trained,
   on laboratory traffic. Since 3 December 2026 the laboratory's streams are
   on/off (a 4 s segment fetched at full speed, then idle) and its web flows
   are short transfers of about 700-byte segments, instead of constant-rate
   `iperf3` that looked exactly like bulk. On that traffic Model 1 scores
   macro-F1 0.823 against 0.587 for the rules (it was 0.569 against 0.472);
   web is recognised 100% of the time (was 0.2%). Streaming is still often
   taken for bulk (recall 0.444), mostly while a download competes and the
   player's bursts stretch into continuous transfer. Model 2 is trained and
   measured but not kept: Mode 4 did not beat Mode 3 in the laboratory.
2. **Policy weights are untuned.** They are documented, versioned and
   defensible, but they have not been validated against held-out experiments.
   That is Round 2 work.
3. **The rule classifier is a baseline, with known failure modes.** A streaming
   buffer fill and a bulk transfer look alike over a short window; the observer
   carries a smoothed activity ratio across windows to separate them, which
   helps but does not eliminate the confusion. Closing that gap is Model 1's
   job and is how its value should be measured.
4. **Laboratory results are emulations.** The namespaces, the bottleneck and
   the generators are all synthetic. The numbers show the control loop works
   against real Linux traffic control; they are not a measurement of any real
   Internet service provider connection.
5. **The capacity estimate still ratchets under shaping, and the guards are
   not holding.** Once a policy is installed the estimator only ever observes
   the shaped rate. Two guards exist: a sample taken while our own shaper was
   binding is discarded, and the estimate is floored by the best rate recently
   delivered. An early version without them walked a 100 Mbps link down to
   5 Mbps. They slow the ratchet but do not stop it. Measured in LIVE runs on
   27 November 2026 against a hidden 100 Mbps bottleneck: one 110-second run
   descended 93.3 to 78.8 to 76.7 to 65.0 to 63.9 Mbps; a second run reached
   24.27 Mbps and was then flagged `STALE`. This is open, not explained.
6. **Policy churn once the capacity estimate goes stale.** With the estimate
   marked `STALE`, every candidate except `PROTECT_INTERACTIVE` and
   `KEEP_CURRENT` is rejected by the hard constraint
   `VIOLATION_CAPACITY_ESTIMATE_UNRELIABLE`, and the engine proposes then
   rejects roughly once per second — 50 policy-history entries in 77 seconds
   in the run above. Behaviour stays safe, because nothing unsafe is ever
   applied, but the decision trace reads as flapping and "adaptation speed and
   policy stability" is a named evaluation criterion in the case study. Follows
   from limitation 5 and should be fixed with it.
7. **`/system/status` can disagree with the running controller.** The endpoint
   reads `lab_agent.configured` and `live_enforcement_enabled` from
   `get_settings()`, which is populated from the environment, while
   `live_available()` uses the settings the application was actually built
   with. When settings are injected programmatically rather than through
   environment variables the endpoint reports `configured: false` during a
   working LIVE run. Deployments that set the environment variables are
   unaffected.
8. **Correct labels expose a policy-engine weakness.** Streaming and web
   ceilings are sized from the class's demand at the moment of evaluation,
   with 1.25 headroom. A bursty player evaluated in its idle phase gets a
   small ceiling and is held there, so its bursts are clipped. When the rules
   mislabel such a flow as bulk it shares bulk's large ceiling and is
   accidentally better served. In SIMULATION this makes Mode 3 deliver up to
   50% less to streaming than Mode 2 in individual runs. Separately, in the
   bottleneck-drop and three-streams scenarios **both** QoS modes deliver less
   to streaming than no QoS at all (68% and 69% against 78% and 76%), while
   bulk also receives less, so capacity is being left unused. This is likely
   the same cause together with limitation 5, and it is the next fix.
9. **The runtime's own fairness and starvation figures use the controller's
   labels.** `jain_fairness_index` and `zero_progress_windows` in a run report
   group flows by the class the controller assigned, so a mislabelled idle
   stream counts as starved bulk, and the comparable groups differ between
   modes. `evaluation/compare_modes.py` therefore recomputes both from the
   generator's ground truth. Measured that way, the apparent Mode 3
   improvement in bulk starvation disappears.
10. **The simulator gives the controller each flow's offered demand.** In
   SIMULATION the policy engine reads `FlowSample.demand_bps`, the generator's
   wanted rate, which a real gateway cannot observe. LIVE uses the delivered
   rate. Results in the two modes are not strictly comparable on this point.
11. **User intent and corrections (fixed 28 November 2026, simulation only).**
   A device lease now lifts the delay-sensitive classes that device is using
   into a top priority tier, capped at 75% of the guaranteed budget while other
   calls or games are active, so the rest keep a share. Measured on a 3 Mbps
   link that cannot carry a 2.5 Mbps call and a 1.5 Mbps game: the call
   received 48% of its demand without a lease and 63% with one on the laptop,
   while the game kept 27%. Corrections (`POST /experiments/{id}/flows/{flow}/
   correction`, and a control in the Live Traffic table) set a flow's class at
   once, are labelled `USER_CORRECTION`, and keep the classifier's own answers
   as review labels; the model is never changed. Limits: queues are per class,
   so a lease lifts every flow of that class, not only the named device's; the
   effect has not been measured on the laboratory, whose scenarios never
   squeeze delay-sensitive flows against each other; a flow throttled far
   below its normal rate can still be demoted to `UNKNOWN` after a 10 s hold,
   which is what a correction is for.
12. **The simulator over-credited shaping (fixed 28 November 2026).** With any shaping
   installed, `SimulationEngine` trims the *link's* queue to the Fair Queuing
   Controlled Delay target, even when the shaped total is above the link
   rate. Real networks, and this project's own laboratory, show that shaping
   only controls delay when the gateway shapes *below* the bottleneck;
   otherwise the queue builds in the provider's buffer. Combined with the
   capacity estimator never noticing the 100 to 20 Mbps drop (it stays at
   95 Mbps, quality `GOOD`, for the rest of the run), this makes the simulated
   `bottleneck_drop` delay result (504 to 6 ms) an artefact. SIMULATION QoS figures in this document before the fixes section are
   superseded by it. Classification figures are
   unaffected.
13. **Case-study scenario 2 failed on the real laboratory (fixed 28 November 2026, see the table above).** Measured
   28 November 2026, LIVE `bottleneck_drop`, Mode 2: before the drop, added
   delay 2 to 4 ms. Three seconds after the bottleneck falls from 100 to
   20 Mbps, added delay is 703 ms, and it stays between 450 and 800 ms for
   the remaining 75 seconds. The capacity estimator *does* converge on the
   real rate (18.9 Mbps about 30 seconds after the drop), but the shaped total
   stays frozen at 53.6 Mbps, so the gateway never becomes the bottleneck
   again. One contributing cause: the per-evaluation step limit is 20% of the
   *current* capacity estimate, so after a large drop each step may move a
   ceiling by only 3.8 Mbps, and steps are separated by a 4-second hold and a
   3-second cooldown. The bigger the drop, the slower the response. The total
   freeze suggests a second blocker that is still being diagnosed.
14. **Frontend types are mirrored by hand** from the Python schemas. They are
   covered by contract tests, but generating them would remove a class of
   drift.
15. **No persistence.** Experiment state is in memory, so a backend restart
   loses it. SQLite is planned.

16. **Probe overshoot (fixed 28 November 2026).** Three causes, each traced
   before it was changed: the estimator backed off from an estimate probing
   had already pushed past the link; gentle probes compounded ahead of a shaper
   that only moves in material steps, then landed all at once; and lowering the
   total was held back by the 4 s minimum hold. Now backoff starts from the
   delivered rate, probing pauses 15% ahead of the applied rate (never lowering
   the estimate), the applied total rises at most 15% per resize, and a
   tightening may happen within the hold, with the Safety Guard told so. A
   further laboratory finding: real TCP runs at about 80 to 85% of the shaped
   rate, so probing now starts at 80% busy rather than 92%. Simulation: delay
   p95 0.1 to 0.25 ms in every non-drop scenario (was 35 to 58 ms). Laboratory,
   single runs: disc image scenario 0.1 to 1.0 ms at 78 to 84 Mbps. The 27-run
   batch was re-run on the current controller on 28 November 2026; the
   before-and-after table is in `docs/RESULTS.md`. Delay improved in every
   cell (three streams, Model 1: 95th percentile 55.8 to 0.6 ms). The cost is
   throughput: in several cells bulk and stream delivery fell (three streams,
   Model 1: 73% to 54% of planned stream rate; disc image, Model 1: median
   bulk 623 to 332 MB, with a wide 325 to 879 MB range), and Model 1's drop
   recovery moved from 18.8 to 22.0 s. The controller now errs towards low
   delay over link utilisation.
   Open: after the bottleneck drop the laboratory used 12.5 of 20 Mbps in one
   run (17.9 in an earlier one), because the permitted classes did not fill
   the shaped rate, so probing had nothing to act on.
17. **Delay cannot be attributed to a direction.** Only round-trip probes
   exist, so upload is not shaped below the link at all (see the table above).
   One-way delay probes (timestamped UDP) would allow upload shaping.
18. ~~**The laboratory source feeds the provider's queue depth to the
   controller.**~~ Resolved 3 December 2026: the controller sees the gateway's
   own queue only; the provider's queues are kept as `emulator_truth`.
19. **The simulator does not model acknowledgement traffic**, which is why it
   missed the upload starvation the laboratory showed.
20. **Recovery takes about 13 to 18 s on the laboratory** after a large drop,
   and the link's return to a higher rate is found only by gradual probing.
21. **The controller opens a new connection for every agent request.**
   `app/lab/client.py` uses one-shot `httpx.request` calls. Over a 55-minute
   batch on Windows this exhausted local ports once, and one heartbeat failed
   (`WinError 10048`); far below the watchdog's 3 s threshold, but a
   persistent connection pool is the fix. Not changed yet, so the current
   LIVE results still match their recorded controller code.
22. **Mode 2 against Mode 3 on delay is not settled.** After the measurement
   fixes, each mode wins some delay metrics and the gaps mostly sit inside the
   spread of three repeats. Ten or more paired seeds per cell (Recommendation
   P0-12) are needed before claiming either is better.
