# QoSense in five minutes: a guide for judges

QoSense is an adaptive, intent-aware home QoS (Quality of Service) system. It keeps video calls and games smooth when someone else in the home starts a large download. It watches the pattern of each traffic flow, never its content. A machine-learning model sorts the flows into broad kinds. QoSense then reshapes the router's Linux traffic queues so delay-sensitive traffic is not stuck behind the download. Every change is safety-checked, applied, read back from the Linux kernel and then measured.

You do not need to install anything. The website is enough.

## Minute 1: the problem and the result

Open the site. The **Start here** page shows the measured result for the main case-study scenario: a large download that starts during a work video call. Every number on it was measured on our Ubuntu Linux laboratory with real traffic and real Linux traffic control.

## Minutes 2 and 3: watch it happen

Still on **Start here**, press the two demo buttons in order:

1. **The problem**: a real recorded laboratory run without QoS (Mode 1). About 20 seconds in, a download starts and the call's delay shoots up.
2. **QoSense fixes it**: the same test with QoSense on. Watch it work through each step: **Detect** the download, **Classify** the flows, **Decide** to protect the call, run the **Safety check**, **Apply** the change and **Verify** it with a before-and-after measurement.

Both are recordings of real laboratory runs, replayed at double speed and labelled `REPLAY`. The public website does not control any real network.

## Minute 4: check our claims on the Results page

Open **Results**. For each of the three case-study scenarios it shows every measured value for every mode, with a one-click replay for each.

| Column | What it is |
|---|---|
| Mode 1 · No QoS | Reference: QoSense measures and never changes anything. |
| Baseline · Fixed FQ-CoDel | What a well-set router does on its own. It uses one fair queue (FQ-CoDel, Fair Queuing with Controlled Delay) at 95% of the plan speed, set once. This answers "why not just switch on FQ-CoDel?" |
| Mode 2 · Rule-based QoS | Our controller with fixed rules for sorting traffic. |
| Mode 3 · Model 1 classifier | Our controller with the Model 1 machine-learning classifier. **This is the mode QoSense ships.** |
| Mode 4 · Models 1 + 2 | Experimental. It adds Model 2, which tries to predict congestion a few seconds ahead. |

Below the table:

- **Does Model 2 help?** We agreed a test before measuring Mode 4. Mode 4 must beat Mode 3 on the worst-5% delay, on at least 10 paired runs, with a 95% interval that excludes zero. The panel shows the result. If Model 2 fails the test, we say so and ship Mode 3.
- **How much do two identical runs differ?** This shows the laboratory's own noise. A gap between modes smaller than this is not evidence.
- **Reading these results honestly** lists where QoSense costs something. The main cost: a download gets less speed while a call is protected, but it keeps moving.

The "Calls and games: Quality of Outcome score" row follows RFC 10084, a 2026 IETF (Internet Engineering Task Force) method. It scores a network from 0 (unusable for this kind of application) to 100 (optimal).

The voice call quality row gives an estimated MOS (Mean Opinion Score), the usual 1-to-5 call rating, computed from the measured delay, jitter and loss with the ITU-T G.107 E-model. About 4.3 and above is very good; below 2.6 most callers are unhappy.

At the end of the page, **Real-world conditions** repeats the test on links and traffic taken from public measurements: 4G traces, Indian and US broadband statistics, and recorded real app traffic. Every number there was measured live in our laboratory.

To run one of those yourself, open **Real data run** in the sidebar. It keeps the four public datasets apart from our own invented scenarios, names each dataset's publisher, licence and stated limits, and runs it on one click. The two datasets made of recorded packets need the Ubuntu laboratory; the two that describe line speed and delay also run in the simulator.

## Minute 5: look under the hood (optional)

- **Network Overview** shows the 3D home network. Motion appears only when the system does something real.
- **AI Models** shows what each model is, how it was tested, and its state.
- **QoS Controller** and **Safety & Logs** show every decision, every Safety Guard check and every applied change. A change is marked `APPLIED` only after the Linux kernel's state has been read back and matches.
- **Run a scenario** lets you run any scenario yourself in the simulator. Simulated values are always marked `SIMULATION`.

## How to read the screen

- `SIMULATION` means computed by the simulator. `REPLAY` means a recorded laboratory run played back. `LIVE` means measured right now on the Linux laboratory.
- A dash (—) means "not measured". QoSense never fills a gap with an example value.
- "Extra delay" is round-trip time above the link's idle round-trip time. It is not one-way delay.

## What QoSense does not claim

- It does not identify specific apps from encrypted traffic. It sorts flows into broad kinds (call, game, web, video, download) plus `unknown`.
- The broadband link in the laboratory is emulated with Linux `netem` on a laptop. The results are not measurements of any internet provider.
- Recovery after a sudden speed drop takes about 5.7 to 6 seconds. That is close to, but not under, our 5 s target.
- The AI classifier (Model 1) sorts traffic far more accurately than fixed rules (98% against 86% on the call scenario), but it does not lower delay: the rule-based mode had equal or lower delay in the lab. The measured gain from AI is accuracy.
- QoSense is not the best on a steady link. CAKE (Common Applications Kept Enhanced, the queue many home routers ship) and a fixed FQ-CoDel queue both have lower 95th-percentile delay there. QoSense's advantage is the sudden speed drop: there it kept calls and games at 24.5 ms (95th percentile), against 104 ms for CAKE with the open-source cake-autorate and about 670 ms for fixed CAKE. The Results page shows both sides.

## Where to find more

| Topic | File |
|---|---|
| All measured numbers, generated from the raw result files | `docs/RESULTS.md` |
| What is done and what is not | `docs/IMPLEMENTATION_STATUS.md` |
| Model 1 (traffic classifier) evaluation | `docs/MODEL_1_REPORT.md` |
| Model 2 (congestion predictor) evaluation | `docs/MODEL_2_REPORT.md` |
| Safety and security boundary | `docs/SAFETY_SECURITY.md` |
| Running the laboratory yourself | `lab/README.md` |

## From prototype to production

This is an engineering prototype on an emulated broadband link. A production deployment would need these changes:

**Hardware.** The controller runs on a home router or gateway appliance with enough memory for LightGBM inference (roughly 50 MB resident). ARM builds of LightGBM exist. The current prototype runs on an x86 Ubuntu VM; porting to OpenWrt or a router SDK is the main integration step.

**Traffic observation.** The prototype uses `iperf3` and scripted generators in network namespaces. A production system would tap real packets with eBPF or `nflog` on the gateway's WAN interface, extract the same flow-window features, and feed them to the classifier. No payload is read — only sizes, timing and direction — so the method transfers directly.

**Link-speed discovery.** The capacity estimator uses delivery-rate and delay trends. On a real connection it would also read the modem's sync rate (DSL) or the DOCSIS channel capacity (cable) where the router exposes it, giving a hard ceiling the estimator cannot exceed.

**IPv6.** The prototype shapes IPv4 only. Production would duplicate the HTB/FQ-CoDel tree on the IPv6 path and mark flows with `ip6tables` or `nft` rules. The classifier and policy engine are IP-version-agnostic; only the enforcer needs the second rule set.

**Security.** The lab agent accepts a bearer token over HTTPS. A production system would run the controller and enforcer in the same process on the router, eliminating the network boundary. Configuration changes would be signed and audited. The web dashboard would authenticate users and never expose `tc` arguments.

**Scale.** One controller per household. The state is small (active flows, recent windows, one policy) and fits in memory. For a fleet, a cloud service would collect anonymised per-household summaries for model retraining, but each router would make its own decisions locally.

**Model retraining.** Model 1 is trained on simulated traffic. A production pipeline would retrain periodically on labelled real-world flows, with the same train/test split discipline and the same offline evaluation before any model is promoted to production.

**Persistence.** Experiment state is currently in memory. A production system would write decision traces and measurement history to flash or a small database for post-incident review.
