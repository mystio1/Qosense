# QoSense Implementation Status

Updated 27 November 2026, after re-running every suite and both data modes.
Status values are `NOT_STARTED`, `IN_PROGRESS`, `IMPLEMENTED_SIMULATION`,
`IMPLEMENTED_LIVE`, `TESTED` and `BLOCKED`.

`IMPLEMENTED_LIVE` means the capability has been exercised against the real
Ubuntu laboratory agent, not merely that code for it exists.

**Verified on this date:** 150 backend tests, 37 frontend tests, 111
laboratory tests without root and 18 with root against real Linux traffic
control — 316 passing. A SIMULATION run and a LIVE run were both driven end to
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
| M3B **Model 2**, congestion predictor | NOT_STARTED | Designed in `ML_SPEC.md` | **Not trained.** Scheduled for Phase 5 / Round 2. Always returns `UNAVAILABLE` / `IGNORED` |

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
| Deep Teal and Bronze dashboard | TESTED | `frontend/src/test/` (37 tests) | — |
| Three-dimensional topology | IMPLEMENTED_SIMULATION | `frontend/src/scene/` | Event-driven; instanced particles; fixed camera with limited orbit |
| Two-dimensional fallback | TESTED | `test/qosense.test.tsx` | Used when WebGL is unavailable or the renderer fails |
| Reduced motion and hidden-tab pause | IMPLEMENTED_SIMULATION | `scene/useSceneMotion.ts` | Does not affect measurement |
| Eight pages | TESTED | `test/app.test.tsx` walks all of them | — |
| Experiment report and export | IMPLEMENTED_SIMULATION | Experiments page | Medians and interquartile ranges from one run; repeated-run aggregation is Phase 6 |

### Data-mode honesty

| Rule | Status | Evidence |
|---|---|---|
| Every response and event carries `data_mode` | TESTED | `test_every_event_and_snapshot_is_labelled_simulation` |
| `LIVE` is refused while no agent is connected | TESTED | `test_live_mode_is_refused` |
| `REPLAY` is refused until implemented | TESTED | `test_replay_mode_is_refused` |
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
| Independent watchdog against real failure | NOT_STARTED | `Watchdog` is tested in isolation only | Fault injection is outstanding |

## Remaining Round 1 work

| Item | Status | Blocker |
|---|---|---|
| **Model 1 integration** | IMPLEMENTED_LIVE | Done 27 November 2026; laboratory generators made realistic 3 December 2026. See `docs/MODEL_1_REPORT.md`. |
| **Mode 2 against Mode 3 comparison** | IN_PROGRESS | SIMULATION done: `evaluation/compare_modes.py`, 135 paired runs. Both QoS modes cut delay-sensitive p95 added delay from 71 to 2.1 ms on fresh households and from 174 to 6 ms on the named scenarios (**provisional: see limitation 12**). **Mode 3 classifies far better (99.5% against 78.0% on fresh households) but shows no measurable QoS gain over Mode 2**, and in some runs gives streaming up to 50% less of its demand. Cause is in the policy engine, not the model: see limitation 8. LIVE comparison not run yet. |
| **Repeated runs with reports** | IMPLEMENTED_LIVE | 27 real runs (3 scenarios × 3 modes × 3 repeats), `evaluation/compare_live.py`; report generated into `docs/RESULTS.md` |
| **Public dashboard URL** | NOT_STARTED | Deployment not configured |
| **Public repository** | NOT_STARTED | Local git only; no remote |
| **Watchdog fault injection** | NOT_STARTED | — |
| **CPU overhead** | TESTED | `evaluation/cpu_overhead.py`: 0.27% of one core (rules), 0.52% (Model 1) on the development laptop |
| **Licences** | IMPLEMENTED | QoSense is MIT (`LICENSE`); third-party licences in `THIRD_PARTY_NOTICES.md`, read from installed metadata |
| **Architecture diagram** | IMPLEMENTED | `docs/architecture.svg`, embedded in the README |

## Round 2 — NOT_STARTED

| Phase | Contents | Blocker |
|---|---|---|
| Phase 5 | Define the congestion event and horizon, train Model 2, compare Mode 3 against Mode 4 | Needs Model 1 first |
| Phase 6 | Full experiment matrix, replay mode, CAKE benchmark | CAKE is not available on this kernel |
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

## Realistic laboratory traffic, 3 December 2026

Streams are now on/off and web flows bursty with small segments (see
`lab/README.md`). The 27-run LIVE batch on this traffic (`docs/RESULTS.md`) is
the first in which Model 1 shows a measurable QoS gain over the rules on real
hardware:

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

## Known limitations and risks

1. **Model 1 is trained on simulation only.** It is evaluated, never trained,
   on laboratory traffic. Since 3 December 2026 the laboratory's streams are
   on/off (a 4 s segment fetched at full speed, then idle) and its web flows
   are short transfers of about 700-byte segments, instead of constant-rate
   `iperf3` that looked exactly like bulk. On that traffic Model 1 scores
   macro-F1 0.823 against 0.587 for the rules (it was 0.569 against 0.472);
   web is recognised 100% of the time (was 0.2%). Streaming is still often
   taken for bulk (recall 0.444), mostly while a download competes and the
   player's bursts stretch into continuous transfer. Model 2 is not trained
   (Phase 5, Round 2).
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
18. **The laboratory source feeds the provider's queue depth to the
   controller.** `app/lab/source.py` reports the larger of the gateway and
   provider queues, while the agent's own documentation says the provider queue
   is for the record only. A real gateway cannot see its provider's queue. The
   capacity estimator no longer uses occupancy as evidence, but the value is
   still published and used by verification.
19. **The simulator does not model acknowledgement traffic**, which is why it
   missed the upload starvation the laboratory showed.
20. **Recovery takes about 16 to 20 s on the laboratory** after a large drop,
   and the link's return to a higher rate is found only by gradual probing.
