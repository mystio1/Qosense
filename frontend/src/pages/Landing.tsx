/**
 * The landing page: what QoSense is, what it measured, and how to check it.
 *
 * It has to work with nobody there to explain it, and it has to stay honest.
 * Every number on this page comes from `GET /api/v1/results/live` or from the
 * two recorded laboratory runs bundled in `src/data/hero_series.json`. Where a
 * result has not been published, the section that would show it is not
 * rendered at all — there are no placeholder figures anywhere on this page.
 */

import { ArrowRight, Check, ChartColumn, FlaskConical, Microscope, Play, RotateCcw } from 'lucide-react';
import { type CSSProperties, type MouseEvent, type ReactNode, useCallback, useRef, useState } from 'react';

import type { ExperimentMode } from '@/api/types';
import { DelayStoryChart } from '@/components/DelayStoryChart';
import { CountText, Reveal } from '@/components/Motion';
import { SnapshotNote } from '@/components/Offline';
import { Button } from '@/components/primitives';
import hero from '@/data/hero_series.json';
import { modeInfo } from '@/lib/modes';
import { useInView, usePointerParallax } from '@/lib/motion';
import { PIPELINE } from '@/lib/pipeline';
import { hrefFor, type PageId } from '@/lib/router';
import {
  DEMO_SCENARIO,
  cell,
  formatStat,
  isOfflineSnapshot,
  metricInfo,
  stat,
  useLiveResults,
} from '@/lib/results';
import { useQoSenseStore } from '@/store/useQoSenseStore';
import { HeroArt } from './home/HeroArt';
import { PacketLanes } from './home/PacketLanes';

/**
 * Replays one of the two recorded runs, and says why it cannot when it cannot.
 * With no server, the same button plays the recorded chart on this page.
 */
function WatchButton({
  mode,
  children,
  variant,
  onOffline,
}: {
  mode: ExperimentMode;
  children: string;
  variant: 'accent' | 'secondary' | 'primary';
  onOffline: () => void;
}) {
  const results = useLiveResults();
  const busy = useQoSenseStore((s) => s.busy);
  const pendingRecording = useQoSenseStore((s) => s.pendingRecordingId);
  const playRecording = useQoSenseStore((s) => s.playRecording);
  const recordingId = cell(results, DEMO_SCENARIO, mode)?.recording_id ?? null;
  const offline = isOfflineSnapshot(results);

  const reason = !results
    ? 'Loading the recorded runs…'
    : offline
      ? null
      : !recordingId
        ? 'This server has no recording of this run.'
        : null;

  return (
    <Button
      variant={variant}
      icon={<Play size={16} strokeWidth={2} aria-hidden="true" />}
      disabled={busy}
      disabledReason={results ? reason : null}
      pending={recordingId !== null && pendingRecording === recordingId}
      pendingLabel="Loading the replay…"
      aria-label={`${children} (${modeInfo(mode)?.label ?? mode})`}
      onClick={() => {
        if (offline) onOffline();
        else if (recordingId)
          void playRecording({ recordingId, scenarioId: DEMO_SCENARIO, mode, speed: 2 });
      }}
    >
      {children}
    </Button>
  );
}

function Result({
  label,
  before,
  after,
  caption,
}: {
  label: string;
  before: string;
  after: string;
  caption: string;
}) {
  return (
    <div className="result">
      <span className="result__label">{label}</span>
      <span className="result__values">
        <span className="result__before">
          <span className="sr-only">Before: </span>
          {before}
        </span>
        <span className="result__after">
          <span className="sr-only">After: </span>
          <CountText text={after} />
        </span>
      </span>
      <span className="result__caption">{caption}</span>
    </div>
  );
}

type Line = { points: [number, number | null][] };

/** The highest recorded value of one line after the download starts. */
function peakAfterStart(line: Line, start: number): number | null {
  const values = line.points
    .filter(([t, v]) => t >= start && v !== null)
    .map(([, v]) => v as number);
  return values.length ? Math.max(...values) : null;
}

/** The typical recorded value once the run has settled, a few seconds in. */
function settled(line: Line, start: number): number | null {
  const values = line.points
    .filter(([t, v]) => t >= start + 10 && v !== null)
    .map(([, v]) => v as number)
    .sort((a, b) => a - b);
  if (!values.length) return null;
  const mid = Math.floor(values.length / 2);
  return values.length % 2 ? values[mid] : (values[mid - 1] + values[mid]) / 2;
}

function clock(seconds: number): string {
  const whole = Math.round(seconds);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}

/** One chapter of the page: a numbered eyebrow, a headline and its lead. */
function Chapter({
  id,
  eyebrow,
  title,
  lead,
  children,
  tour,
}: {
  id: string;
  eyebrow: string;
  title: string;
  lead?: ReactNode;
  children: ReactNode;
  tour?: string;
}) {
  return (
    <section className="landing-section" aria-labelledby={id} data-tour={tour}>
      <Reveal className="landing-section__head">
        <div>
          <span className="eyebrow">{eyebrow}</span>
          <h2 className="section-title" id={id}>
            {title}
          </h2>
        </div>
        {lead && <p className="landing-section__lead">{lead}</p>}
      </Reveal>
      {children}
    </section>
  );
}

const JUDGE_PATH: {
  page: PageId;
  minutes: string;
  title: string;
  text: string;
  icon: ReactNode;
}[] = [
  {
    page: 'start',
    minutes: 'Minute 1',
    title: 'See the problem and the result',
    text: 'The recorded chart above and the measured numbers below are the whole claim, up front.',
    icon: <ChartColumn size={20} strokeWidth={1.75} aria-hidden="true" />,
  },
  {
    page: 'run',
    minutes: 'Minutes 2 and 3',
    title: 'Watch each decision happen',
    text: 'Replay a recorded laboratory run and follow detect, classify, decide, check, apply and verify.',
    icon: <Play size={20} strokeWidth={1.75} aria-hidden="true" />,
  },
  {
    page: 'results',
    minutes: 'Minute 4',
    title: 'Check every number',
    text: 'All modes side by side for three scenarios, with the CAKE baselines and the testbed noise.',
    icon: <FlaskConical size={20} strokeWidth={1.75} aria-hidden="true" />,
  },
  {
    page: 'details',
    minutes: 'Minute 5',
    title: 'Look under the hood',
    text: 'The models, the controller, the safety guard and the logs, for anyone who wants the detail.',
    icon: <Microscope size={20} strokeWidth={1.75} aria-hidden="true" />,
  },
];

const EVIDENCE = [
  'Linux tc and netem',
  'LightGBM classifier',
  'CAKE baseline',
  'FQ-CoDel baseline',
  'RFC 10084 Quality of Outcome',
  'ITU-T G.107 call quality',
  'Real 4G traces',
  'FCC and M-Lab data',
  'Safety guard with rollback',
  'Read-back from the kernel',
];

export function Landing() {
  const results = useLiveResults();
  const setPage = useQoSenseStore((s) => s.setPage);
  const heroRef = useRef<HTMLElement>(null);
  const chartRef = useRef<HTMLDivElement>(null);
  const chartSeen = useInView(chartRef, { margin: '0px 0px -20% 0px' });
  const [replayKey, setReplayKey] = useState(0);
  usePointerParallax(heroRef);

  const go = (event: MouseEvent<HTMLAnchorElement>, page: PageId) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
    event.preventDefault();
    setPage(page);
  };

  // With no server, the demo buttons play the recorded chart on this page.
  const showRecordedChart = useCallback(() => {
    setReplayKey((k) => k + 1);
    chartRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
  }, []);

  const delayInfo = metricInfo('added_delay_median_ms');
  const jitterInfo = metricInfo('jitter_median_ms');
  const delayBefore = stat(results, DEMO_SCENARIO, 'NO_QOS', 'added_delay_median_ms');
  const delayAfter = stat(results, DEMO_SCENARIO, 'CLASSIFIER_ONLY', 'added_delay_median_ms');
  const jitterBefore = stat(results, DEMO_SCENARIO, 'NO_QOS', 'jitter_median_ms');
  const jitterAfter = stat(results, DEMO_SCENARIO, 'CLASSIFIER_ONLY', 'jitter_median_ms');
  const rules = stat(results, DEMO_SCENARIO, 'TRADITIONAL_ADAPTIVE', 'classification_accuracy');
  const model = stat(results, DEMO_SCENARIO, 'CLASSIFIER_ONLY', 'classification_accuracy');
  const bulkBefore = stat(results, DEMO_SCENARIO, 'NO_QOS', 'bulk_transferred_megabytes');
  const bulkAfter = stat(results, DEMO_SCENARIO, 'CLASSIFIER_ONLY', 'bulk_transferred_megabytes');
  const generated = results?.generated_at?.slice(0, 10);

  // The run behind the opening chart, read from the recordings themselves.
  const start = hero.download_start_seconds;
  const without = hero.lines.without as unknown as Line;
  const withQoSense = hero.lines.with as unknown as Line;
  const peakWithout = peakAfterStart(without, start);
  const settledWith = settled(withQoSense, start);

  return (
    <div className="landing">
      <section className="home-hero" aria-labelledby="hero-title" data-tour="hero" ref={heroRef}>
        <span className="home-hero__corner home-hero__corner--tl" aria-hidden="true" />
        <span className="home-hero__corner home-hero__corner--tr" aria-hidden="true" />
        <HeroArt
          without={without.points}
          withQoSense={withQoSense.points}
          peak={peakWithout}
          settled={settledWith}
        />

        <div className="home-hero__copy">
          <p className="home-hero__eyebrow">
            <span>Intent-aware quality of service</span>
            <span className="home-hero__eyebrow-sep" aria-hidden="true" />
            <span>
              {results?.available && results.total_runs
                ? `${results.total_runs} laboratory runs, published in full`
                : 'For the home network'}
            </span>
          </p>

          <h1 className="home-hero__title" id="hero-title">
            <span className="hero-line hero-line--muted" style={{ '--line': 0 } as CSSProperties}>
              <span>Someone starts a download.</span>
            </span>
            <span className="hero-line" style={{ '--line': 1 } as CSSProperties}>
              <span>Your call keeps</span>
            </span>
            <span className="hero-line hero-line--muted" style={{ '--line': 2 } as CSSProperties}>
              <span>its place in the line.</span>
            </span>
          </h1>

          <p className="home-hero__lead">
            QoSense is a traffic controller for a home router. It works out which traffic is a
            call, a game, a video or a download from the shape of the traffic alone, then reshapes
            the router&apos;s queues so the call is never stuck behind the download.
          </p>

          {delayBefore && delayAfter && (
            <p className="home-hero__claim">
              On our Linux testbed that is{' '}
              <strong className="num">{formatStat(delayBefore.median, delayInfo)}</strong> of extra
              delay on the call, down to{' '}
              <strong className="num home-hero__claim-after">
                {formatStat(delayAfter.median, delayInfo)}
              </strong>
              .
            </p>
          )}

          <div className="home-hero__actions" data-tour="hero-actions">
            <WatchButton mode="CLASSIFIER_ONLY" variant="primary" onOffline={showRecordedChart}>
              Watch QoSense fix it
            </WatchButton>
            <WatchButton mode="NO_QOS" variant="secondary" onOffline={showRecordedChart}>
              See the problem first
            </WatchButton>
          </div>

          <p className="home-hero__note">
            <Check size={16} strokeWidth={2.5} aria-hidden="true" />
            Both replay a run that was really recorded in the laboratory. Nothing on this page is
            staged.
          </p>
          {isOfflineSnapshot(results) && <SnapshotNote generated={results?.generated_at} />}
        </div>

        <a className="scroll-cue" href="#recorded-run" aria-label="Scroll to the recorded run">
          <span className="scroll-cue__line" aria-hidden="true" />
        </a>
      </section>

      <section
        className="landing-section landing-section--chart"
        id="recorded-run"
        aria-label="The recorded run"
        data-tour="hero-chart"
      >
        <Reveal>
          <div className="stage" ref={chartRef}>
            <div className="stage__bar">
              <span className="stage__dots" aria-hidden="true">
                <span />
                <span />
                <span />
              </span>
              <span className="stage__title">Recorded in the laboratory, 120 seconds</span>
              <button
                type="button"
                className="stage__replay"
                onClick={() => setReplayKey((k) => k + 1)}
              >
                <RotateCcw size={14} strokeWidth={2} aria-hidden="true" />
                Replay the drawing
              </button>
            </div>
            <div className="stage__body">
              {chartSeen ? (
                <DelayStoryChart key={replayKey} />
              ) : (
                <div className="stage__placeholder" aria-hidden="true" />
              )}
            </div>
          </div>
        </Reveal>
      </section>

      {results?.available && delayBefore && delayAfter && (
        <section className="landing-section" aria-labelledby="results-title" data-tour="numbers">
          <Reveal className="landing-section__head">
            <div>
              <span className="eyebrow">Measured, not asserted</span>
              <h2 className="section-title" id="results-title">
                The same test, with and without QoSense
              </h2>
            </div>
            <p className="landing-section__lead">
              Every figure below is the median of {results.total_runs} runs on the Ubuntu Linux
              laboratory, with real traffic and real Linux traffic control.
            </p>
          </Reveal>
          <Reveal>
            <div className="results-row">
              <Result
                label="Extra delay on the call"
                before={formatStat(delayBefore.median, delayInfo)}
                after={formatStat(delayAfter.median, delayInfo)}
                caption="Median, without QoSense and with it."
              />
              {jitterBefore && jitterAfter && (
                <Result
                  label="Jitter, the stutter in a call"
                  before={formatStat(jitterBefore.median, jitterInfo)}
                  after={formatStat(jitterAfter.median, jitterInfo)}
                  caption="Median, without QoSense and with it."
                />
              )}
              {rules && model && (
                <Result
                  label="Traffic sorted correctly"
                  before={`${(rules.median * 100).toFixed(0)}%`}
                  after={`${(model.median * 100).toFixed(0)}%`}
                  caption="Fixed rules, then the Model 1 classifier."
                />
              )}
            </div>
          </Reveal>
          {bulkBefore && bulkAfter && (
            <p className="landing-prose muted">
              The cost: while the call is protected, the download moves less data in two minutes (
              {bulkBefore.median.toFixed(0)} MB → {bulkAfter.median.toFixed(0)} MB). It keeps
              going and never stalls.
            </p>
          )}
          <div className="toolbar">
            <a href={hrefFor('results')} className="btn" onClick={(e) => go(e, 'results')}>
              See every measured value
              <ArrowRight size={16} strokeWidth={2} aria-hidden="true" />
            </a>
            <details className="disclosure">
              <summary>How this was measured</summary>
              <p className="landing-prose muted">
                {results.total_runs} runs, each case repeated {results.repeats_per_cell} times,
                and the median shown{generated ? `, published ${generated}` : ''}. The broadband
                link is emulated with Linux network emulation, so this is not a measurement of any
                internet provider. &ldquo;With QoSense&rdquo; means{' '}
                {modeInfo('CLASSIFIER_ONLY')?.label}.
              </p>
            </details>
          </div>
        </section>
      )}

      <div className="marquee" aria-label="What the evidence is built from">
        <div className="marquee__track" aria-hidden="true">
          {[...EVIDENCE, ...EVIDENCE].map((item, index) => (
            <span key={`${item}-${index}`} className="marquee__item">
              {item}
            </span>
          ))}
        </div>
        <ul className="sr-only">
          {EVIDENCE.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </div>

      {peakWithout !== null && settledWith !== null && (
        <Chapter
          id="story-title"
          eyebrow="The story"
          title="What happens in those two minutes"
          lead="Read from the two recordings above, which are the same test run twice: once with QoSense switched off and once with it on."
          tour="story"
        >
          <PacketLanes />
          <ol className="moments">
            {[
              {
                tone: '',
                time: clock(0),
                title: 'The call is on its own',
                text: (
                  <>
                    One video call across an otherwise quiet 100 Mbps link. The queue in the router
                    is empty, so nothing waits.
                  </>
                ),
              },
              {
                tone: '',
                time: clock(start),
                title: 'A large download starts',
                text: (
                  <>
                    It takes everything the link will give it. The router&apos;s queue fills, and
                    every packet behind it, including the call, waits its turn.
                  </>
                ),
              },
              {
                tone: ' moment--bad',
                time: clock(start + 2),
                title: 'Without QoSense, the call is stuck behind it',
                text: (
                  <>
                    Extra delay reaches <strong className="num">{peakWithout.toFixed(0)} ms</strong>{' '}
                    in this recording. Speech arrives late and in clumps, which is what a caller
                    hears as breaking up.
                  </>
                ),
              },
              {
                tone: ' moment--good',
                time: clock(start + 3),
                title: 'With QoSense, the call keeps its place',
                text: (
                  <>
                    The classifier recognises a call and a bulk download, the controller picks a
                    queue policy, a safety check approves it and Linux applies it. Extra delay
                    settles at <strong className="num">{settledWith.toFixed(1)} ms</strong> for the
                    rest of the run.
                  </>
                ),
              },
            ].map((m, index) => (
              <li key={m.title} className={`moment${m.tone}`} style={{ '--i': index } as CSSProperties}>
                <Reveal delay={index * 110}>
                  <span className="moment__time num">{m.time}</span>
                  <h3 className="moment__title">{m.title}</h3>
                  <p className="moment__text">{m.text}</p>
                </Reveal>
              </li>
            ))}
          </ol>
        </Chapter>
      )}

      <Chapter
        id="how-title"
        eyebrow="The method"
        title="What happens on every decision"
        lead="The same seven steps run a few times a second, and each one is visible while a run is going."
        tour="pipeline"
      >
        <ol className="pipeline">
          {PIPELINE.map((step, index) => (
            <li key={step.title} className="pipeline__step" style={{ '--i': index } as CSSProperties}>
              <Reveal delay={index * 70}>
                <span className="pipeline__num" aria-hidden="true">
                  {index + 1}
                </span>
                <span className="pipeline__title">{step.title}</span>
                <span className="pipeline__text">{step.text}</span>
              </Reveal>
            </li>
          ))}
        </ol>
      </Chapter>

      <Chapter
        id="path-title"
        eyebrow="For judges"
        title="Check it yourself in five minutes"
        lead="No install and no account. Follow the four steps in order, or jump to whichever page you care about."
        tour="judge-path"
      >
        <ol className="path">
          {JUDGE_PATH.map((step, index) => (
            <li key={step.title}>
              <Reveal delay={index * 90} className="path__reveal">
                <a
                  href={hrefFor(step.page)}
                  className="path__card"
                  onClick={(e) => {
                    if (step.page === 'start') {
                      e.preventDefault();
                      document.getElementById('recorded-run')?.scrollIntoView?.({ behavior: 'smooth' });
                    } else go(e, step.page);
                  }}
                >
                  <span className="path__top">
                    <span className="path__icon">{step.icon}</span>
                    <span className="path__minutes">{step.minutes}</span>
                  </span>
                  <span className="path__title">{step.title}</span>
                  <span className="path__text">{step.text}</span>
                  <span className="path__go" aria-hidden="true">
                    <ArrowRight size={18} strokeWidth={2} />
                  </span>
                </a>
              </Reveal>
            </li>
          ))}
        </ol>
      </Chapter>

      <section className="landing-section" aria-labelledby="limits-title" data-tour="limits">
        <div className="landing-section__head">
          <h2 className="section-title" id="limits-title">
            What QoSense does not do
          </h2>
          <p className="landing-section__lead">
            The honest list, because a result is only worth as much as the claim around it.
          </p>
        </div>
        <ul className="limits">
          <li className="limit">
            <h3 className="limit__title">It does not read your traffic</h3>
            <p className="limit__text">
              Modern traffic is encrypted, and QoSense never opens it. The classifier sees only
              timing, size and direction patterns, sorts flows into broad behaviour classes, and
              has an <em>unknown</em> class for anything it cannot place. It cannot tell you which
              application you are running, and it does not claim to.
            </p>
          </li>
          <li className="limit">
            <h3 className="limit__title">It does not measure your internet provider</h3>
            <p className="limit__text">
              The broadband link in these results is emulated on a Linux testbed, so the numbers
              describe how QoSense behaves on a link of that shape — not what any real provider
              delivers to any real home.
            </p>
          </li>
          <li className="limit">
            <h3 className="limit__title">It does not let a browser touch the network</h3>
            <p className="limit__text">
              This page cannot run a command. Only a separate agent on the Ubuntu host applies a
              policy, and only from a fixed list of approved profiles, which it then reads back
              from Linux to confirm.
            </p>
          </li>
          <li className="limit">
            <h3 className="limit__title">It does not keep a model that does not earn its place</h3>
            <p className="limit__text">
              A second model was built to predict congestion a few seconds early. We set the test
              before measuring it; it did not clearly beat the classifier on its own, so the
              shipped controller does not use it. The evidence is on the results page either way.
            </p>
          </li>
        </ul>
      </section>

      <section className="landing-section" aria-labelledby="faq-title" data-tour="faq">
        <div className="landing-section__head">
          <h2 className="section-title" id="faq-title">
            Questions worth asking
          </h2>
        </div>
        <div className="faq">
          <details className="disclosure">
            <summary>Is this not just the smart queue my router already has?</summary>
            <p className="landing-prose">
              That is the right question, and it is the one baseline that matters, so we measured
              it. CAKE is the smart queue many home routers ship. We ran fixed CAKE and CAKE with
              automatic rate adjustment in their own batch, alongside QoSense, and published both.
              A fair queue set once is hard to beat while the link behaves as planned; QoSense
              earns its place when the speed changes or different traffic needs different
              treatment. The comparison is on the results page.
            </p>
          </details>
          <details className="disclosure">
            <summary>How does it classify traffic it cannot see inside?</summary>
            <p className="landing-prose">
              From behaviour. A video call sends small packets steadily in both directions; a bulk
              download pulls large packets one way as fast as it can. A gradient-boosted model
              reads those patterns over a short window and returns a class with a confidence. Low
              confidence falls back to a safe default rather than guessing.
            </p>
          </details>
          <details className="disclosure">
            <summary>Can I run this on my own router today?</summary>
            <p className="landing-prose">
              Not yet. QoSense runs on an Ubuntu Linux host with the standard traffic-control
              tools, which is how a router works underneath but not how a consumer router is
              packaged. This is an engineering prototype with a working controller, measured
              results and a reproducible testbed — not a product you can flash onto a box.
            </p>
          </details>
          <details className="disclosure">
            <summary>What is the difference between simulation, replay and live?</summary>
            <p className="landing-prose">
              <strong>Simulation</strong> runs the controller against a built-in model of a home
              network; nothing touches a real link. <strong>Replay</strong> plays back a run that
              was really recorded, exactly as it happened. <strong>Live</strong> runs real traffic
              through real Linux traffic control on the laboratory host, and is offered only while
              that host is connected. Every value in this interface is labelled with the one it
              came from.
            </p>
          </details>
        </div>
      </section>

      <section className="landing-cta" aria-labelledby="cta-title">
        <Reveal className="landing-cta__inner">
          <span className="eyebrow eyebrow--inverse">Your turn</span>
          <h2 className="landing-cta__title" id="cta-title">
            Check it yourself
          </h2>
          <p className="landing-cta__text">
            Run a scenario and watch each decision as it is made, read every published number, or
            open the engineering detail behind it.
          </p>
          <div className="toolbar">
            <a href={hrefFor('run')} className="btn btn--invert" onClick={(e) => go(e, 'run')}>
              Run a scenario
              <ArrowRight size={16} strokeWidth={2} aria-hidden="true" />
            </a>
            <a href={hrefFor('results')} className="btn btn--outline-invert" onClick={(e) => go(e, 'results')}>
              See every result
            </a>
            <a href={hrefFor('details')} className="btn btn--outline-invert" onClick={(e) => go(e, 'details')}>
              Under the hood
            </a>
          </div>
        </Reveal>
      </section>
    </div>
  );
}
