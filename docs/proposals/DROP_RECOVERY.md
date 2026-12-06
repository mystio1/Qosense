# Faster recovery after a speed drop

**Status: applied 4 December 2026 and measured in the laboratory.** Recovery
after the 100 → 20 Mbps drop fell from 17–19 s to 5.2–5.5 s. The Round 1
target of 5 s is still just missed.

Later the same day the controller was made to decide every 1 s instead of
about every 2 s (`docs/proposals/CONTROLLER_TIMING.md`, finding 1). The
published batch on that code recovers in 5.3 s (rules) and 5.9 s (Model 1).
Laboratory speed differs between sessions: the old code, run again in the same
session as a control, recovered in 5.5 s and 6.5 s.

## The problem

The Round 1 submission promised re-adapting within 5 s after a speed drop.
Before this change the laboratory measured 19.3 s (rules) and 17.2 s
(Model 1), the median of 3 runs. The simulator measured 14 s.

## Where the time went

**Laboratory** (recording `20261203t205524z-bottleneck_drop-classifier_only`,
drop at 45 s):

1. Delivered download rate was pinned at about 19.6 Mbps from 46.6 s, so the
   drop was visible within a second or two.
2. The capacity estimate only fell by smoothing (a quarter of the gap per
   second): 67 → 54 → 44 → 38 → 33 → 30 → 27 → 25 → 23 → 22 Mbps, about 13 s.
   The backoff rule could not help, because it needs delivery close to our
   own shaper rate, and the shaper was still near 67 Mbps. For the first few
   seconds the 6-second "delivered floor" also held the old rate.
3. It then undershot. While the provider queue drained, delay stayed above
   15 ms, and the backoff cut 10% every 2 s, down to about 11–12 Mbps on a
   20 Mbps link.

**Simulator:** the estimate was right within a second, but verification
rolled the new policy back. It compared the "after" window with the median
of a "before" window that mostly covered the calm seconds before the drop, so
a correct response looked like it made delay, loss and bulk goodput worse.

## The change

All in `backend/app/control/capacity.py` and `backend/app/control/verification.py`;
9 tests in `backend/tests/test_drop_recovery.py`, each checked by breaking the
rule it guards.

1. **Link collapse.** On two steady, saturated samples with at least 15 ms of
   delay, where delivery is below 60% of both the estimate and this
   direction's own delivered rate a few seconds earlier, the estimate moves
   straight to the delivered rate.
2. **Only a sudden event.** A collapse needs a low-delay tick (under 10 ms)
   within the last 4 s. Delay that has been high for a while has another
   cause.
3. **A collapse is tested.** If delay has not fallen to half its peak within
   10 s, the estimate from before the collapse is restored, and no new
   collapse is made for 30 s. Only one collapse is open at a time.
4. **No backoff while the queue drains**, for 10 s after a collapse, as long
   as delay keeps falling.
5. **Verification at the moment of change.** Delay, loss and bulk goodput
   after a policy change are judged against the value when the change was
   made, if that is worse than the before-window median. In steady
   conditions the two are equal and nothing changes; a policy that makes
   steady delay worse still fails.

## Results

**Laboratory** (27 runs, 3 per scenario and mode, 4 December 2026; before =
the batch earlier that night on the previous code):

| Bandwidth-drop scenario | Rules before → after | Model 1 before → after |
|---|---:|---:|
| Recovery time, median | 19.3 → **5.2 s** | 17.2 → **5.5 s** |
| Recovery time, all runs | 13.8–22.8 → 4.9–5.9 s | 16.2–24.4 → 5.2–5.8 s |
| 95th-percentile added delay | 160 → 6.8 ms | 189 → 23.5 ms |
| Call and game loss | 0.22 → 0.017% | 0.14 → 0.019% |
| Bulk transferred | 276 → 266 MB | 284 → 227 MB |

The Round 1 target "≤ 30 ms extra call delay" is now met in all three
scenarios (it failed in the drop scenario before). In the other two scenarios
none of the new rules fired in any run (the recordings show no collapse, no
restore and no adjusted verification), so differences there are the
laboratory's run-to-run spread.

**Simulation** (135 paired runs): recovery 14.0 → 6.2 s on every seed; the
drop scenario's 95th-percentile delay 177 → about 40 ms; rollbacks in the
named scenarios 20 → 9 (rules) and 17 → 5 (Model 1). Total bulk volume in
the 30 random households fell about 1.6%, all of it in one household
(600026) whose overloaded 9.5 Mbps upload keeps delay near 877 ms in every
mode, old or new: a false collapse there is undone after 10 s, but the
existing backoff, which does not know which direction causes the delay, has
already started lowering the download.

## Tried and not kept: collapse on one strong sample

On 4 December a variant collapsed on a single sample when delay was at least
25 ms and delivery had fallen below 40% of its recent peak, to save the
second sample. A full 27-run laboratory batch did not show a gain. Recovery
was 5.6 s (rules, runs 5.3–9.4 s) and 5.9 s (Model 1, 5.7–6.1 s), against
5.2 s and 5.5 s for the two-sample rule. When it fired, the collapse came
1 s sooner, but the queue built in the first second still had to drain. It
was removed, so the code is again exactly what the published results
measured. The batch is kept as
`backend/evaluation/results/mode_comparison_live_one_sample_collapse_trial.json`.
That batch also exposed two laboratory measurement faults, both now fixed
(`docs/proposals/CONTROLLER_TIMING.md`, finding 4). Laboratory speed also
differed from 3 December, so that batch is not a clean comparison for the
other scenarios.

## Still open

* Under 5 s. Most of the remaining time is draining the queue built before
  the collapse; detecting the drop one sample sooner did not shorten it.
* Which direction causes the delay. A separate upload and download delay
  measurement (one-way delay) would let both the collapse and the existing
  backoff act on the right direction.
* More repeats: 3 per scenario and mode cannot separate small differences.
