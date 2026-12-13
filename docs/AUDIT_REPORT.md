# QoSense self-audit

**Date:** 5 December 2026. **Scope:** the repository as it stands, against the checklist in the team's research and audit brief.

**Statuses:**

- **Done:** built and tested, with the evidence named.
- **Partly done:** works, with a stated gap.
- **Not done:** planned, not started.
- **Blocked:** cannot be done on the current set-up.

Measured numbers are not repeated here; they live in `docs/RESULTS.md`, which is generated from the raw result files.

## A. Enforcement and safety

| Check | Status | Evidence |
|---|---|---|
| Both directions shaped; download through IFB (Intermediate Functional Block) | Done | `lab/agent/enforcement.py`; root tests in `lab/tests/test_laboratory.py` |
| Unmatched traffic falls through to a default class | Done | The agent's `DEFAULT_CLASS` is `UNKNOWN` (`lab/agent/safety.py`); the simulator does the same (`backend/app/simulation/engine.py`, `mark_for`) |
| Snapshot → apply → read back → roll back; `APPLIED` only after a matching read-back | Done | `lab/agent/enforcement.py`; `backend/app/control/lab_enforcer.py` |
| Watchdog fault injection: killed controller, partial apply, failed read-back, heartbeat loss | Done | `backend/evaluation/fault_injection.py` (real processes) and `lab/tests/test_laboratory.py::TestFaultInjection`; results in `docs/RESULTS.md` |
| Agent: no shell path, bounded inputs, token authentication, loopback only | Done | `lab/agent/safety.py`, `lab/tests/test_safety.py`, `docs/SAFETY_SECURITY.md` |
| API-to-agent encryption | Not done | Today the agent binds to loopback, so traffic never leaves the machine. A split deployment needs TLS (Transport Layer Security) or an SSH tunnel first |

## B. Measurement integrity

| Check | Status | Evidence |
|---|---|---|
| Controller inputs exclude hidden laboratory values | Done | Fixed 3 December 2026 (`backend/app/lab/source.py`). Hidden values go to a private side file used only for labels |
| Offered and served traffic measured separately | Done | Same fix |
| Capacity-estimator error against the known link rate (scoring only) | Done | `capacity_error_*` in `backend/evaluation/compare_live.py`. The laboratory plan publishes its link changes for scoring; the controller never reads them |
| Jitter, loss, Jain index, bulk share, policy changes per minute in every report | Done | `docs/RESULTS.md` from `backend/evaluation/report_results.py`. Bulk share and changes per minute appear from the 10-seed batch onward |
| Queue depth in reports | Partly done | Shown live on the dashboard and stored in every recording; not yet a column in `docs/RESULTS.md` |
| Quality of Outcome score (RFC 10084) | Done | `backend/evaluation/qoo.py`, tested against the RFC's worked example (`backend/tests/test_qoo.py`); shown on the Results page |

## C. Classifier (Model 1)

| Check | Status | Evidence |
|---|---|---|
| Port numbers are not model inputs | Done | `backend/tests/test_privacy.py` checks the trained model's feature list |
| Training and test splits by whole run, not by record | Done | `docs/MODEL_1_REPORT.md` ("Splits are by whole run, drawn from disjoint seed ranges") |
| Test on traffic generators never seen in training | Done | Trained on simulation, tested on the Linux laboratory's real generators (`docs/MODEL_1_REPORT.md`) |
| `unknown` class and calibration | Done | Low-confidence flows become `UNKNOWN`. Temperature scaling was tested and gave no gain, so none is applied |
| Confusion matrix saved; streaming-versus-bulk confusion documented | Done | `docs/MODEL_1_REPORT.md` |
| Shortcut-learning check | Not done | Planned: feature-removal and unseen-generator tests aimed at accidental cues |
| Sanity check on a public dataset (CESNET-QUIC22) | Not done | Planned |
| Privacy: no packet content read or stored | Done | `backend/tests/test_privacy.py`: pinned feature list, no packet-capture code, no content fields in recordings |

## D. Policy and fairness

| Check | Status | Evidence |
|---|---|---|
| Hysteresis, cooldown, hold time | Done | `backend/app/control/safety_guard.py`, `backend/app/config.py` |
| Bulk floor | Done | `bulk_minimum_floor_mbps` in `backend/app/config.py`; no bulk transfer stalled in any published run |
| Per-stream floors | Partly done | Streams share a class floor; there is no floor for each stream. Fairness between streams is measured (Jain) |
| User intent lease expires on the server | Done | `backend/app/control/intent.py` |
| Recovery after a speed drop (target ≤ 5 s) | Partly done | Cut from 17–19 s to about 5.5–6 s (`docs/proposals/DROP_RECOVERY.md`). A CUSUM (cumulative sum) cliff detector is planned to get under 5 s |

## E. Experiments

| Check | Status | Evidence |
|---|---|---|
| Arm: no QoS | Done | Mode 1 |
| Arm: fixed shaping (FQ-CoDel at 95% of plan rate, never adapted) | Done | `FIXED_SHAPING` mode, `backend/tests/test_fixed_shaping.py`; measured in the 10-seed batch |
| Arm: CAKE, fixed and adaptive (`cake-autorate`) | Blocked | The WSL kernel has no `sch_cake`. Needs an Ubuntu VM or a custom kernel |
| Arms: rules, rules + Model 1, + Model 2 | Done | Modes 2, 3 and 4 |
| At least 10 paired seeds; medians with 95% bootstrap intervals | Partly done | The 10-seed batch is running. The Model 2 verdict already uses a paired bootstrap (`backend/evaluation/model2_verdict.py`) |
| A/A noise runs | Done | `compare_live --aa`; shown on the Results page and in `docs/RESULTS.md` |
| One scripted command that resets, runs and reports | Partly done | `./benchmark.sh [repeats]` (written 5 December 2026); not yet run end to end in one go |
| One-hour soak test | Not done | Planned |
| Lab faults marked invalid and measured again | Done | `backend/evaluation/compare_live.py` (`invalid_reasons`) |

## F. Requirements from the case-study brief

| Check | Status | Evidence |
|---|---|---|
| IPv4 and IPv6 | Done (7 Dec 2026) | Dual-stack lab; IPv6 traffic is classed, shaped and counted; `dual_stack_call` LIVE batch shows the same delay as IPv4 (`docs/IMPLEMENTATION_STATUS.md`, "IPv6 / dual-stack"). Flent `rrul46` still planned |
| No decryption | Done | Flow metadata only; see the privacy test |
| Rollback | Done | Section A |
| Confidence shown, and the user can correct a class | Done | Live Traffic page; a corrected flow shows a "Corrected" badge |
| Licences documented | Done | `LICENSE` (MIT) and `THIRD_PARTY_NOTICES.md` |
| Impairment settings and generated data included | Done | `lab/agent/scenarios.py`; results and recordings in `backend/evaluation/results/` and `backend/replays/` |
| Emulation labelled as emulation | Done | Every results page and document says the link is emulated with `netem` |
| No secrets in the repository | Partly done | No real secrets. The local development token appears in local commands only; check again before the repository goes public |
| Architecture diagram | Done | `docs/architecture.svg` |
| Setup guide with exact versions | Partly done | Lockfiles pin every version; the README gives the steps. A short "versions used" table is still to add |
| Known limitations listed | Done | `docs/IMPLEMENTATION_STATUS.md`, "Known limitations and risks" |

## G. Submission readiness

| Check | Status | Evidence |
|---|---|---|
| Public repository | Not done | The repository is private; make it public before submission |
| Public link | Not done | Deployment is parked until the project is complete |
| Replay mode | Done | 12 curated recorded laboratory runs, one click each, labelled `REPLAY` |
| README demo steps | Done | README "What to do first" and `./demo.sh <scenario>`; `docs/JUDGES.md` for judges |
| Five-minute judges' guide | Done | `docs/JUDGES.md` |
| References | Done | `docs/REFERENCES.md` (some entries are marked to confirm) |
| Deck, three-minute video, written PDF report | Not done | Team |
| Portal terms and intellectual-property clause read | Not done | Team |
| Subtitle to tell QoSense apart from a same-named project | Not done | Team decides the wording |
| Poster matches real features | Done | `docs/ROUND1_CLAIMS_CHECK.md` |
