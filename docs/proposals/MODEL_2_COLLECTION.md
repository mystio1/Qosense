# Model 2 data collection: two options

**Status: option B chosen, built and re-piloted on 4 December 2026; full
collection running.** The section "What was done" at the end records the
result. The options below are kept as they were written, from the 30-run
pilot (`docs/MODEL_2_PILOT.md`).

## The need

The Round 2 recommendation proposes at least 100 congestion onsets for
training and 30 each for validation and test. The pilot gave 0.67 independent
onsets per run, at about 2.1 minutes per run.

Where the pilot's onsets came from:

| | Runs | Onsets | Onsets per run |
|---|---:|---:|---:|
| Bandwidth drop | 11 | 12 | 1.09 |
| Three streams + game | 9 | 5 | 0.56 |
| Disc image during a call | 10 | 3 | 0.30 |
| Mode 1 (no QoS) | 8 | 7 | 0.88 |
| Mode 3 (Model 1) | 13 | 10 | 0.77 |
| Mode 2 (rules) | 9 | 3 | 0.33 |

The QoS modes prevent much of the congestion. That is the controller
working, but it makes onsets scarce.

## Option A: collect as designed

About 250 runs, about 9 laboratory hours (`python -m ml.model2.collect`).

- No code changes. The design, the label specification and the pipeline are
  already tested on the pilot.
- It can run overnight in two or three sittings. The collector resumes, and
  it refuses to resume across a controller-code change.
- Risk: most onsets come from one scenario (the bandwidth drop), so the
  model may learn mainly "the link got slower".

## Option B: more onsets per run, then a short re-pilot

Put several events in each run: for example drop, restore, drop again in
the bandwidth-drop scenario, and two bulk starts in the disc-image scenario.

- Needs a new scenario in both the simulator and the laboratory (the two
  must stay alike). The laboratory runner currently applies one drop time to
  every impairment in a scenario (`lab/agent/runner.py`). That is about 1–2
  hours of work plus tests.
- Then a re-pilot of about 15 runs (about 35 minutes) to measure the new
  onset rate. *If* it reaches about 2 onsets per run (not yet measured), the
  full collection drops to roughly 80–90 runs, about 3 hours.
- Risk: events packed close together may be less like real home traffic.
  Each onset is still counted only once (10-tick refractory period).

## Either way

- Keep Modes 1–3 only while collecting: data recorded while Model 2 acts
  would teach it its own successes as false alarms.
- Before collecting, restart the laboratory agent on the fixed emulator
  swap (done 4 December). The collector now also rejects runs with a
  corrupted delay baseline (`ml/model2/collect.py`).
- Use the 5 s horizon as the main candidate. It is the shortest that leaves
  the controller time to act (`docs/proposals/CONTROLLER_TIMING.md`).

## What was done (4 December 2026)

**Option B was chosen**, because it reaches the onset counts sooner and
gives Model 2 two kinds of cause in every run (new traffic and a slower link),
not mainly the speed drop.

**The scenario.** `congestion_events` (180 s), in both the simulator
(`backend/app/simulation/scenarios.py`) and the laboratory
(`lab/agent/scenarios.py`). A call, a game, a stream and web browsing run
throughout. Then:

| Time (s) | Event |
|---:|---|
| 20 | A bulk transfer starts |
| 45 | It stops |
| 65 | A second bulk transfer starts and runs to the end |
| 95 | The link drops to a fifth of its configured speed |
| 120 | The link is restored |
| 145 | The link drops to half |

`event_shift_seconds` (0–15 s, drawn per run) moves every event together,
so runs differ in timing. To support it, link changes can now be a fraction
of the configured rate (`download_fraction`), and laboratory flows can stop
before the end of a run (`stop_seconds`). Tests:
`backend/tests/test_congestion_events.py` (simulated schedule, same
experiment in both places, collection design) and
`lab/tests/test_safety.py::TestMultiEventSchedule` (the agent's schedule).

**Re-pilot: 15 laboratory runs, all valid.**

| | Original pilot | Re-pilot |
|---|---:|---:|
| Onsets per run | 0.67 | **1.60** |
| Minutes per run | 2.1 | 3.2 |
| Onsets per laboratory hour | 19 | **30** |

- The 3 runs at 10 Mbps had 1 onset each: the call and the stream alone fill
  that link from the start, so the run is one long episode. The other 12
  runs averaged 1.75 (up to 4). The full collection therefore draws 20, 50 or
  100 Mbps for this scenario.
- Without QoS, the second bulk transfer keeps the queue full to the end, so
  the two link drops usually merge into its episode. In the QoS modes the
  drops are separate onsets: the controller's shaped rate is briefly above
  the new link rate. That is the situation Model 2 is meant to warn about.
- Each onset is still counted once (10-tick refractory period).

**Full collection.** 105 valid runs (`ml/data/model2_manifest.json`): the 15
re-pilot runs plus 90 new ones, Modes 1–3 drawn at random, in 5 batches of
21 for a chronological train / validation / test split (3 / 1 / 1 batches).
At 1.6–1.75 onsets per run that is about 170–180 onsets, enough for the
100 / 30 / 30 the Round 2 recommendation asks for. About 5 laboratory hours.
The 30 pilot runs are not mixed in: they ran on the controller before the
decision-cadence fix.
