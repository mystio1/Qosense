# Controller timing: how fast it reacts, and what slows it down

**Status: measured 4 December 2026. Finding 1 is fixed and tested in the
laboratory; findings 2–4 are proposed, not applied.** Every change below
touches controller code. Each one needs a new laboratory batch before it can
be claimed.

## Why this was measured

The Round 2 Technical Recommendation (item 5) asks how early a congestion
warning from Model 2 has to come for the controller to act on it. That is
the controller's reaction time: from a warning to a new setting confirmed in
the Linux kernel (a verified `APPLIED` with a matching read-back).

`backend/evaluation/reaction_time.py` measures it from the recorded events of
real laboratory (`LIVE`) runs. No new runs are needed. Results are in
`docs/RESULTS.md` (section "Controller reaction time"). Tests are in
`backend/tests/test_reaction_time.py`.

## What was found

On the 3 December batch (18 runs in the two QoS modes), before fix 1:

| From a warning at a random moment to a verified change | Median | 90th percentile | Worst |
|---|---:|---:|---:|
| The warning needs no profile switch | 0.16 s | 1.15 s | 1.3 s |
| The warning needs a profile switch | 1.15 s | 4.2 s | 13.1 s |

- Installing a setting and reading it back from the kernel is fast: 0.14 s
  median. Decision to verified `APPLIED` is 0.16 s median, 0.31 s worst
  (259 changes).
- So Model 2 had to warn at least 4.2 s ahead for 90% of warnings to be
  actionable.

Most of the time is spent waiting, not working. Three things cause the wait.

## 1. The controller decided every 2 s, not every 1 s · Fixed

`backend/app/runtime/experiment.py` evaluated the policy when
`elapsed - last_evaluation >= 1.0` second. Laboratory ticks arrive a few
milliseconds under 1 s apart, so every other tick just missed the
threshold. Measured gaps between evaluations: median 1.94 s; 67% were longer
than 1.5 s.

**Applied 4 December 2026:** a tick up to half a tick early now counts
(`policy_evaluation_due`, 8 tests in `backend/tests/test_policy_cadence.py`).
In the simulator, with 0.2 s ticks, this still evaluates every fifth tick and
removes occasional 1.2 s gaps caused by floating-point rounding.

**Laboratory test, same session.** The old code was run again as a control
(27 runs), then the fix (27 runs), back to back on 4 December. No run in
either batch was invalid.

| | Old code (control) | Fix 1 |
|---|---:|---:|
| Time between decisions, median | 1.88 s | 0.96 s |
| Gaps longer than 1.5 s | 87% | 0% |
| Warning needing a profile switch → verified change, 90th percentile | 4.7 s | 4.0 s |
| Warning needing no switch → verified change, 90th percentile | 1.09 s | 0.15 s |
| **Minimum warning lead for Model 2** | **4.8 s** | **4.0 s** |
| Recovery after the 100 → 20 Mbps drop, rules / Model 1 (median) | 5.5 / 6.5 s | 5.3 / 5.9 s |
| Drop scenario 95th-percentile delay, rules / Model 1 (median) | 31.6 / 50.7 ms | 22.3 / 18.3 ms |
| Safety Guard rejection episodes in the reaction-time sample | 33 | 10 |

Other metrics moved both ways within the run-to-run spread. One cost: the
rules mode now changes policy more often (median 10 → 18 changes per run with
three television streams, 2 → 6 in the disc-image scenario), with no
rollbacks. The control batch was slower than the 3 December batch on the
same code, which is why the fix is judged against a same-session control.

The 5 s Model 2 horizon still clears the measured lead, now with 1 s to spare.
The published results (`docs/RESULTS.md`) are from the fix-1 batch. Both
earlier batches are kept in the history table there.

## 2. Every applied change restarts the 4 s hold, even a resize

The 4 s minimum hold stops the controller flapping between profiles.
`backend/app/control/policy_engine.py` (around line 526) blocks a profile
switch until 4 s after the last applied change. But resizes (the same
profile with new rates, which follow every capacity update) also count as
changes, so they keep restarting the hold. In the 3 December batch a cheaper
profile was held back by the hold 10 times. In all 10, the preference had
gone before the hold ended (10 of 11 after fix 1). This hold is now the main
cause of the 4.0 s and 12.1 s figures.

**Proposed (team decision):** either

- count the hold from the last *profile* switch, not from the last resize;
  or
- exempt protective switches (to `PROTECT_INTERACTIVE` when a warning
  comes), as the Safety Guard already exempts "tightening" (lowering the
  shaped total, `backend/app/control/safety_guard.py`, `_check_hold_time`).

## 3. A stale capacity estimate can freeze "limit bulk"

Seen in the laboratory on 4 December (for example recording
`20261204t084917z-iso_during_call-traditional_adaptive`):

1. The rules mode switched to `LIMIT_BULK` on a 104 Mbps estimate.
2. Download was then held near 55 Mbps. With no queue, and delivery
   well under our own shaped total, the capacity estimator got no new
   evidence about the link (`backend/app/control/capacity.py`: it confirms
   an estimate only when delivery is near our own shaped rate). The
   estimate went `STALE`.
3. The Safety Guard rejects any rate change based on a stale estimate
   (`capacity_fresh`). Every refresh was rejected (18 to 53 times per run),
   and bulk stayed capped until the end of the run.

It happened in 1 of 6 rules-mode runs without a speed drop in the published
batch, and in all 3 such runs completed in the first two repeats on
4 December, when the estimate reached full link speed sooner. Model 1 mode
avoided it in all 9 such runs across both batches. It is safe, because
nothing unsafe is installed, but it costs bulk throughput.

**Proposed (team decision):** let the controller collect fresh evidence
when its estimate is stale. Two options:

- treat "every class running at its own ceiling, with no queue" as
  confirming the estimate, up to the rate actually delivered; or
- allow one short, bounded probe (raise the bulk ceiling for a few seconds)
  when the estimate goes stale under `LIMIT_BULK`.

## 4. One bad probe sample can corrupt the delay baseline

Added delay is the probe's round trip minus the lowest round trip seen so
far (`backend/app/lab/source.py`, around line 231). One impossible sample
lowers that baseline for the rest of the run. On 4 December one run
measured a 9.2 ms round trip on an 18 ms path. Every later delay was then
overstated by about 9 ms, and its recovery after the speed drop was scored
as 46.1 s. With the 18.1 ms baseline it had before the bad sample, the same
recording recovers in 5.9 s.

The cause was in the laboratory and is fixed. The laboratory changed link
speed by deleting its delay emulator and adding a new one. For a few
milliseconds one direction had no delay. It now swaps the emulator in one
kernel operation (`lab/agent/topology.py`, `apply_bottleneck`). The
evaluation also rejects a run whose baseline falls below 90% of the emulated
round trip, and measures it again (`backend/evaluation/compare_live.py`). It
was seen in 2 of 139 laboratory runs, both at the speed drop.

**Proposed (controller robustness):** a real home connection can produce
odd samples too. Lower the baseline only when two probe windows in a row
agree, so a single sample cannot move it.

## How to check these changes

Apply one change at a time, or name them together in the batch. Then:

1. Run the unit tests, including `backend/tests/test_reaction_time.py`.
2. Run a laboratory batch (`python -m evaluation.compare_live --repeats 3`).
   Also re-run the current code in the same session, because laboratory
   speed differed between 3 and 4 December.
3. Run `python -m evaluation.reaction_time` on the new batch and compare the
   90th percentile with 4.0 s (the current figure).
