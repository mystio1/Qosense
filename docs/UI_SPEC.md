# QoSense interface specification

## 1. Approved visual direction

The approved direction is the one recorded in
[`docs/design/DESIGN_REFERENCE.md`](design/DESIGN_REFERENCE.md): a warm cream
canvas, white surfaces separated by hairline borders, charcoal type, flat
depth and a single orange accent used sparingly.

**This replaces the earlier "Theme 05 — Deep Teal & Bronze" direction** taken
from `references/QoSense_Deep_Teal_Bronze_UI_Reference.png`. The team changed
it deliberately, for three reasons:

1. The dark operations-centre look reads as a generic artificial-intelligence
   dashboard, which is exactly the impression the project wants to avoid.
2. Light surfaces with hairline borders carry dense measured numbers and
   tables more legibly, and this interface is mostly numbers and tables.
3. Restricting the accent to one colour lets it mean one thing — QoSense's own
   result, and the primary action — instead of decorating everything.

The reference image remains in `references/` as project history. It is not the
visual target and was never a source of valid telemetry values.

### Two themes

The interface ships a light theme and a dark one. Which one shows is decided
in this order: a theme the reader chose on this browser, otherwise the
operating system's own `prefers-color-scheme` setting. The choice is kept in
`localStorage` under `qosense.theme`, and a small script in `index.html` sets
`data-theme` on the document before the first paint, so the page never flashes
the wrong theme while loading.

The toggle is a single button in the top bar; the settings drawer offers the
three-way choice (System, Light, Dark) and says plainly which one is in force
and why. Both themes are held in `frontend/src/theme/palette.ts` and mirrored
by a `[data-theme='dark']` block in `tokens.css`; only colour changes between
them — spacing, type and shape are the same.

The parts that paint with colour values rather than CSS custom properties (the
charts, the three-dimensional scene) read `PALETTE`, `SCENE`, `THEME` and
`CLASS_COLOR`, which are views onto whichever theme is showing rather than
copies of one. Those components call `useTheme()` once so they repaint when
the theme changes.

### Colours

Every colour lives in exactly one place: `frontend/src/theme/palette.ts`.
`frontend/src/theme/tokens.css` declares the same values as custom properties
for the stylesheet, because WebGL materials and SVG attributes cannot read
`var(--…)`. The test `frontend/src/test/design.test.tsx` fails if the two
disagree, if the stylesheet names a colour of its own, or if a component file
contains a hexadecimal colour.

| Role | Token | Hex |
|---|---|---|
| Canvas | `--canvas` | `#f5f1ec` |
| Surface | `--surface` | `#ffffff` |
| Raised surface | `--surface-2` | `#ebe7e1` |
| Hairline border | `--hairline` | `#d3cec6` |
| Ink | `--ink` | `#111111` |
| Muted ink | `--ink-muted` | `#626260` |
| Mark and border grey | `--ink-subtle` | `#7b7b78` |
| Disabled ink | `--ink-tertiary` | `#9c9fa5` |
| Accent | `--accent` | `#ff5600` |
| Accent, carrying white text | `--accent-ink` | `#c23f00` |
| Success | `--success` | `#0a7d33` |
| Warning | `--warning` | `#a35200` |
| Critical | `--critical` | `#c41c1c` |
| Information | `--info` | `#1f5fbf` |

Traffic classes keep their own colours across every page, chart and scene:
interactive `#1f7fd1`, gaming `#d4145a`, streaming `#e04800`, bulk `#0007cb`,
web and voice `#0b8a3e`, unknown `#7b7b78`. Do not recolour a class to suit a
layout; the legend is the same everywhere.

Two rules keep this honest:

- The accent appears only on the primary call to action and on QoSense's own
  measured result. Every other solid button is charcoal.
- Each colour used as text passes WCAG AA (at least 4.5:1) on both white and
  the cream canvas. `--ink-subtle` and `--ink-tertiary` do not, so they are
  used for borders, chart marks and disabled text only. `--accent` itself is
  too light to carry white text, which is why `--accent-ink` exists. All of
  this is asserted by test, not by convention.

### Type

**Inter** only, self-hosted through `@fontsource-variable/inter`; no request
goes to a third-party font service. Weight 400 for text and 500 for display
type and buttons, with tabular figures on every number so columns line up.

| Token | Size | Use |
|---|---|---|
| `--text-hero` | 34–52px, fluid | the landing hero sentence, once on that page only |
| `--text-display` | 40px | the largest heading on any other page |
| `--text-headline` | 28px | page title |
| `--text-card` | 22px | panel title |
| `--text-subhead` | 20px | section title |
| `--text-lead` | 18px | the one explanatory line under a hero |
| `--text-body` | 16px | body text |
| `--text-sm` | 14px | table cells, field hints |
| `--text-caption` | 12px | chart ticks, the smallest text anywhere |

Nothing is set below 12px. There are no capitalised, letter-spaced labels: the
style is sentence case throughout, and the stylesheet contains no
`text-transform: uppercase` rule. The system monospace font is used only for
literal code, such as the application programming interface address.

### Depth, spacing and shape

Depth comes from a white surface on the cream canvas with a one-pixel hairline
border. There are no drop shadows and no gradients — the only `box-shadow`
rules in the stylesheet are `inset` hairline rings and the focus ring. Spacing
is 4, 8, 12, 16, 24, 32, 48 and 96 pixels. Corner radii are 4, 6, 8, 12 and
16; buttons use 8, panels 12 and the network map frame 16. Pill shapes appear
only on segmented toggles.

### Icons

Every icon comes from **lucide-react**, at 14–18px and stroke weight 1.75, and
only where it carries meaning: navigation, buttons and status lines. No icon is
decorative, and no icon is a text glyph — a test fails if a character such as
★, ▶ or ✓ appears in a component file.

### Motion

Inside the application, nothing animates on page load except the Home hero
chart drawing its two measured lines once; everything else moves only in
answer to a person's action or a real backend event.

The landing page is the one place that also moves on its own: the hero's
opening sequence (the headline lines rising once, the measuring grid drifting,
the floating cards settling), the band fade-up described under "Landing", the
evidence marquee, the queue illustration and the seven-step pipeline light.
All of them stop under `prefers-reduced-motion`, which also stops the hero
drawing, the scene camera and the packet animation, and each one has a final
resting state rather than a blank space; the reduced-motion rule zeroes
animation delays as well as durations, so nothing waits to appear.

## 2. Shell

A 56-pixel top bar on the canvas, not a sidebar:

- Left: the "QoSense" wordmark, linking home.
- Centre: Home, Run, Results, Under the hood — real links with
  `aria-current="page"` on the open one. Below 768px these collapse behind a
  menu button.
- Right: the server connection state as a dot with text, then a settings gear
  that opens the settings drawer.

**Run bar.** Present only while a run exists, directly below the top bar, and
the single place a run is controlled from: the data-mode badge, the scenario
name, the short mode name, an elapsed-of-total progress bar, Pause or Resume,
Stop run (which asks for confirmation), a warning if updates were missed, and
an "Open run" link when the reader is on another page. It replaces the former
six-tile top metric strip, whose metrics now live on the Run page where the
run is.

**Toasts.** One `role="alert"` region, driven by the store's `actionError`,
with a Dismiss button. An error reaches the reader wherever they are, instead
of appearing on three pages and nowhere else.

**Settings drawer.** A dialog that closes on Escape: the server address and
health, where data comes from, the theme, the guides, the two-dimensional map
preference, and the current run's settings for repeating it.

**Guided tour.** Every page has its own short tour, defined in
`frontend/src/lib/tours.ts` and drawn by `components/GuidedTour.tsx`. It opens
by itself the first time a reader sees that page, and the question-mark button
in the top bar replays the current page's tour at any time.

- A step points at an element by its `data-tour` name. A step whose element is
  not on the page is skipped, so a tour never points at nothing.
- The first step of every tour is a plain centred card that says where the
  reader is.
- The page is dimmed by four blocks drawn around the lit element, so that
  element stays lit and clickable and the stylesheet needs no drop shadow.
  Clicking a dimmed block moves on, as does Next; Escape, Skip and the close
  button leave.
- Left and right arrow keys move between steps, and the card takes focus when
  it opens.
- Each tour is remembered per version in `localStorage`
  (`qosense.tour.<page>.v<n>`). Raising a tour's `version` shows it again,
  which is what to do when the page it describes has changed. "Show every
  guide again" in the settings drawer forgets them all.

## 3. Pages and routes

Five routes, with real history-application navigation, so the browser's back
button, a reload and a shared link all work. Query parameters hold the
shareable state.

| Path | Page | What it is for |
|---|---|---|
| `/` | Landing | The claim, the measured result, the limits, how it works |
| `/run` | Run | Set up a run, then watch it |
| `/real-data` | Real data | Runs whose link or traffic comes from a published dataset |
| `/results?scenario=…` | Results | Every published laboratory number |
| `/details?section=…` | Under the hood | The engineering detail, in five sections |

Each panel appears on exactly one page. Where a panel used to appear on two or
three pages, it now lives in the one place it belongs.

### Landing

A full-length page, in bands with generous space between them rather than a
grid of cards. It must stand on its own with nobody there to explain it, and
it must not claim anything the laboratory has not measured: a section whose
numbers are not published simply does not render, and there are no placeholder
figures anywhere on it. The one drawing that is not measured — the queue
illustration — says so in a line beneath itself.

1. **Hero**, full-bleed on the reader's own canvas, over a faint measuring
   grid drawn with hairlines. It carries a capitalised masthead line, split by
   a hairline, that names the project and the number of published runs; the
   headline in three lines that rise into place, two of them muted and the
   middle one in full ink; a serif sentence explaining the product in plain
   words; the measured before-and-after in one line of prose; and two buttons,
   "Watch QoSense fix it" and "See the problem first". On a wide screen, four
   cards float at the edges and follow the pointer: two carry a recorded
   figure and a sparkline of the run it came from, the other two name the
   traffic classes and the checks every change passes. The capitalised
   masthead is the only capitalised label on the site, by the client's
   request; `design.test.tsx` allows that one selector and no other.
2. **Two recordings of the same test.** The memorable element of the whole
   interface, framed as a small window: an SVG chart of the extra delay a
   video call suffered over a real 120-second laboratory run, without QoSense
   against with QoSense, marked where the download starts, with a "Replay the
   drawing" control in the frame's own bar that re-animates both lines. Its
   values come from two curated recordings in `backend/replays/`, exported to
   `frontend/src/data/hero_series.json` by
   `backend/evaluation/export_hero_series.py`, and the figure names its source
   recordings. With no server, the two hero buttons replay this chart instead
   of a step-by-step run, which is the one thing a replay needs the server for.
3. **Measured, not asserted.** Call delay, jitter and classification accuracy
   as before-and-after pairs from `GET /api/v1/results/live`, each counting up
   once as it is reached, the cost of the trade stated plainly in one
   paragraph, a link to every value, and a "How this was measured" disclosure
   holding the method and what the figures do not claim.
4. **The evidence line.** A slow full-width marquee of what the claim rests
   on: the Linux tools, the models, the CAKE and FQ-CoDel baselines, the two
   standards, the public datasets, the safety guard and the read-back. It
   pauses on hover, stops under reduced motion, and is repeated as a plain
   list for screen readers.
5. **What happens in those two minutes.** Two animated lanes showing the
   call's packet stuck behind a download in one queue and served immediately
   in its own — labelled on the page as an illustration, not measured data —
   followed by four moments on a timeline, each with the figure read from the
   recordings themselves.
6. **What happens on every decision.** The seven pipeline steps from
   `lib/pipeline.ts` as one numbered row, lit in turn. This is a real
   sequence, which is why it is numbered.
7. **Check it yourself in five minutes.** Four cards, one per minute of the
   five, into Home, Run, Results and Under the hood, with what each one shows.
8. **What QoSense does not do.** Four plain blocks: it does not read traffic,
   it does not measure any real provider, it does not let a browser touch the
   network, and it does not keep a model that failed its own test. This
   section is not optional and is not styled as a footnote.
9. **Questions worth asking.** Four disclosures answering the questions a
   sceptical reader actually has, including the CAKE comparison.
10. **Your turn.** One inverted band — the only one on the site — with the
    three routes a reader can take next.

Bands two and after arrive as the reader reaches them: a 700 ms fade-up, with
a short stagger where a band is a list. The rule that governs it is in
`frontend/src/lib/motion.ts`: a section is shown as soon as it is seen, and
**it is never left waiting on an observer that does not work**. With no
`IntersectionObserver` every band starts in its finished state; if an observer
is created but has said nothing within 2.5 seconds, the page gives up and
shows every band at once, including the ones that mount later. A page with
scripting disabled, or captured whole in a screenshot, therefore shows all of
its content.

The home page's own stylesheet is `frontend/src/theme/landing.css`, loaded
after `global.css`. It is held to the same guards as the rest: tokens only, no
hex, no shadow and no colour wash — a gradient is allowed there only to draw
the hairline grid or to fade the edge of the marquee as a mask.

### Run

The page does not move when a run starts or ends; only its right column
changes.

- **Left:** the network map (three-dimensional, with a remembered flat
  two-dimensional toggle), the selected device's flows, then the throughput
  and latency charts.
- **Right, before a run:** the "Set up a run" panel — data source as a
  segmented control offering only the sources the server supports, the
  scenario and its description, the mode and its one-line explanation, link
  speed, delay, queue size and seed under a disclosure, and one Start button
  that says why it is disabled when it is.
- **Right, during a run:** what is happening now (the live captions and the
  decision list), the key numbers, and recent events.
- **Right, after a run:** the finish card offering the next step, the key
  numbers as they ended, and the set-up panel again.

### Real data

The four public datasets, kept on their own page so it is obvious which runs
use real-world data and which use the laboratory's own invented scenarios.
Every dataset, source, licence and link value is read from
`GET /api/v1/results/real-world`; beside each option are the figures already
measured on that exact run, so a reader can compare without waiting. The Run
page's "Network link" control offers the same published links as scenario
parameters, which the server validates like any other parameter.

### Results

Scenario tabs synced to `?scenario=`, then: the headline extra-delay bar chart
with a Replay button on every mode that has a recording; the full table of
measured values; the CAKE baselines; the Model 2 verdict; the real-world runs;
a "Method and caveats" disclosure holding the testbed-noise panel and the
"Reading these results honestly" list; and this session's own runs with their
downloadable report.

A Replay button starts the replay and then opens the Run page, as an explicit
action. No page ever navigates on its own.

### Under the hood

One page with a sub-navigation synced to `?section=`: **Traffic** (flow table
and traffic classes), **Models** (the two model cards, the classifier and the
predictor, the classification table), **Controller** (capacity, intents, the
decision, enforcement, verification, policy history), **Safety and logs** (the
safety guard, the watchdog, the laboratory agent, rejections, rollbacks, the
full trace) and **Performance** (the four charts, the run summary table, and
the metric definitions as a description list).

### Data-mode honesty

`SIMULATION`, `REPLAY` and `LIVE` are shown as an outlined badge wherever a
value could be mistaken for another mode's, with a tooltip explaining the
difference and a fuller explanation in the settings drawer. A value that has
not been measured reads as an em dash or as "not measured yet" — never as a
zero. A simulated or replayed policy change is never described as a change
installed on Linux.

### When there is no server

The dashboard is honest about a missing backend rather than empty. Home and
Results keep working from `frontend/src/data/results_snapshot.json`, which
`backend/evaluation/export_results_snapshot.py` captures verbatim from
`GET /api/v1/results/live`; it is used only when the server cannot be reached
at all, and a server that answers is always believed over it. Wherever those
numbers appear, so does one sentence: "Offline snapshot: these are the
published laboratory medians bundled with this site." The snapshot carries no
replay recording ids, because a replay needs the server, so the replay buttons
disable themselves and say why.

Run, Real data and Under the hood cannot show anything honest without a
controller, so each shows an offline preview instead of an error: what the
page does when it is connected, three things the reader would do on it, the
recorded delay chart, and buttons for "See the published results", "Back to
Home" and "Try the server again", with a line on how to start the server.

## 4. Event-driven 3D animation rules

The scene must be driven by typed backend events/measurements. Do not animate a successful outcome based only on a button click.

### Packet streams
- Packet/particle emission density should reflect packet rate or a documented aggregated rate.
- Flow thickness/brightness may reflect throughput but must not imply packet speed.
- Particle travel speed should represent a separate configured visual transit concept, not be conflated with throughput.
- Upload particles travel from device to gateway to Internet.
- Download particles travel from Internet to gateway to device.
- Use aggregation/instancing; do not create one heavyweight Three.js object per real packet.

### Congestion/queue
Drive queue blocks/occupancy from measured qdisc/queue statistics in LIVE mode, or the deterministic simulator's queue model in SIMULATION mode. As occupancy grows, show a short queue becoming longer, a warning colour change and a bufferbloat label only when defined conditions are met.

### Latency and jitter
- Latency: show a probe request/response pulse and update the RTT chart from measured values.
- Jitter: show an arrival timeline with evenly spaced packets when variation is low and irregular spacing when measured delay variation rises.
- Do not use particle volume to represent jitter.
- Label RTT separately from one-way delay.

### Packet loss
Only animate a packet as lost when a measurement or configured simulation event records loss. Do not randomly drop visual particles in LIVE mode.

### Model 1 classification
When a classification event arrives, highlight the corresponding flow, briefly show the observed feature summary, predicted class, probability and calibrated confidence status. Low-confidence/unknown flows become muted grey and show safe fallback.

### Model 2 congestion prediction
Show a separate risk indicator and its prediction horizon. Visually distinguish predicted future congestion from currently measured congestion. A prediction must not be represented as an already-occurring queue failure.

### Priority Decision Centre
This is a key differentiator. When a policy evaluation starts:
1. Show incoming class, confidence, capacity, congestion risk, current metrics and user intent.
2. Show the candidate actions being evaluated (keep current, protect interactive, limit bulk, rebalance, conservative safe).
3. Show only real computed scores/reason codes from the policy engine. If the engine does not calculate a numeric score, show the qualitative checks rather than fake scores.
4. Animate the selected candidate being highlighted.
5. Show Safety Guard pass/reject.
6. Show the actual policy version and enforcement result.

Do not use arbitrary percentage allocations as defaults. Show only rates returned by the current policy. If no policy exists, show "Not configured".

### Enforcement
Animate connection marking, upload egress queue and download IFB path. Show "Applied" only after the lab agent returns success and read-back verification matches the intended state. Otherwise show rejected, failed or rollback state.

### Verification and rollback
Show before/after measured cards. On acceptable outcome, retain the policy. On degraded outcome, animate rollback only after the backend starts it and show restored state only after read-back confirms it.

### Temporary intent
Show a visible expiring priority lease, remaining time and cancellation. When it expires, show policy re-evaluation rather than silently changing the display.

## 5. Simulation engine

Create a deterministic local simulator for the first UI vertical slice. It must generate plausible, internally consistent events from a scenario and seed. It should model:
- Flow arrivals/departures.
- Packet/byte rates.
- Link bottleneck.
- Queue growth/servicing.
- Probe RTT and jitter.
- Optional packet loss.
- Classification events.
- Congestion-risk events when a simulation model/state is available.
- Policy proposals and simulated enforcement outcomes.

Simulation outputs must carry `data_mode: SIMULATION` and be visibly labelled. Use consistent equations/state updates rather than unrelated random values for each widget. For example, queue growth must relate to offered load minus service rate; throughput and queue charts must reflect the same experiment state.

Do not use fabricated live values. The supplied image contains example UI numbers, but those numbers are visual references only and must not be copied as live telemetry.

## 6. Motion quality and performance

- Smooth, restrained transitions; no constant camera shaking or excessive flashes.
- Use a restrained 10-second camera cycle: establish the full topology, sweep
  toward the Internet and gateway, then return to the wide view. Hold a steady
  elevated view when reduced motion is requested.
- Avoid generic floating holograms and decorative AI brains.
- Use instanced particles and reusable geometries/materials.
- Pause expensive animations when the tab is hidden.
- Respect reduced-motion preference.
- Provide a 2D fallback when WebGL is unavailable.
- Keep charts and controls usable even if 3D rendering fails.
- Animation frame rate must not affect metric sampling or experiment timing.
- Support keyboard navigation, readable contrast and responsive layout.

## 7. Component organization

Current structure, under `frontend/src`:

- `theme/palette.ts`, `theme/tokens.css`, `theme/global.css` — the design
  system: one colour table, the tokens that mirror it, and one stylesheet of
  component rules written in terms of those tokens.
- `components/primitives.tsx` — the shared controls: `Button` (with a pending
  state and a visible reason when disabled), `ConfirmButton`, `Tabs` (with
  arrow, Home and End keys), `DataTable`, `Panel`, `StatTile`, `KeyValue`,
  `Badge`, `DataModeBadge`, `StatusText`, `Notice`, `CheckList`, `PathChain`,
  `EmptyState`, `PageHeader`.
- `components/AppShell.tsx` — the top bar, the run bar and the toast region.
- `theme/useTheme.ts` — which theme is showing, how the reader chose it, and
  the watcher that follows the operating system until they do.
- `lib/tours.ts`, `components/GuidedTour.tsx` — the per-page guides and the
  overlay that draws them.
- `components/SettingsDrawer.tsx`, `components/SessionRuns.tsx`,
  `components/DelayStoryChart.tsx`, `components/Captions.tsx`,
  `components/DecisionStory.tsx`, `components/EventTimeline.tsx`,
  `components/NextStep.tsx`, `components/FlowTable.tsx`,
  `components/charts.tsx`.
- `lib/router.ts` — the history-application router: route parsing, link
  addresses and query-parameter state. No routing dependency is used.
- `lib/palette`-adjacent helpers: `lib/colors.ts`, `lib/modes.ts`,
  `lib/labels.ts`, `lib/results.ts`, `lib/pipeline.ts`.
- `lib/motion.ts` with `components/Motion.tsx` — reveal-on-scroll, the
  count-up and the pointer parallax, each with the fallback that keeps content
  visible. `pages/home/` holds the two illustrations the landing hero and its
  story band are built from.
- `pages/Landing.tsx`, `pages/Run.tsx`, `pages/RealDataRun.tsx`,
  `pages/Results.tsx`, `pages/Details.tsx`, `pages/RealWorld.tsx`.
- `panels/` — the engineering panels used by Under the hood.
- `scene/NetworkTopology3D.tsx`, `scene/nodes.tsx`, `scene/PacketStream.tsx`,
  `scene/Topology2D.tsx` — the map, reading its colours from
  `theme/palette.ts`, with the flat two-dimensional fallback used whenever
  WebGL is unavailable or the three-dimensional view fails.
- `store/useQoSenseStore.ts` — one normalized store for events, metrics and
  page state. Scene state and dashboard state are both driven from it.

Do not build the application as one large component, and do not reintroduce a
second copy of any panel.
