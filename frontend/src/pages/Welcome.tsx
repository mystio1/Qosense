/**
 * Start here: the page a first-time visitor sees.
 *
 * It must work with nobody present to explain it. It says what QoSense does
 * in one sentence, shows the measured laboratory result, and offers two
 * buttons that replay real recorded laboratory runs: the problem, then the fix.
 * Every number on this page comes from `GET /api/v1/results/live`.
 */

import type { ExperimentMode } from '@/api/types';
import { DataModeBadge, Notice } from '@/components/primitives';
import { modeInfo } from '@/lib/modes';
import {
  DEMO_SCENARIO,
  SCENARIO_STORY,
  cell,
  formatStat,
  metricInfo,
  stat,
  useLiveResults,
} from '@/lib/results';
import { useQoSenseStore } from '@/store/useQoSenseStore';

const PIPELINE = [
  { title: 'Detect', text: 'Spots every flow from packet sizes and timing. No content is read.' },
  { title: 'Classify', text: 'Model 1 (machine learning) sorts each flow: call, game, video, download, web.' },
  { title: 'Predict', text: 'Experimental: Model 2 tries to forecast congestion a few seconds ahead (Mode 4 only).' },
  { title: 'Decide', text: 'Scores the options and picks the profile with the lowest cost.' },
  { title: 'Safety check', text: 'Fixed safety rules can block any change, whatever the AI says.' },
  { title: 'Apply', text: 'Installs the profile in Linux traffic control and reads it back.' },
  { title: 'Verify', text: 'Measures delay again; a change that made things worse is undone.' },
];

function DemoButton({
  step,
  title,
  text,
  mode,
  primary,
}: {
  step: number;
  title: string;
  text: string;
  mode: ExperimentMode;
  primary?: boolean;
}) {
  const results = useLiveResults();
  const busy = useQoSenseStore((s) => s.busy);
  const playRecording = useQoSenseStore((s) => s.playRecording);
  const recordingId = cell(results, DEMO_SCENARIO, mode)?.recording_id ?? null;

  return (
    <div className={`demo-card${primary ? ' demo-card--primary' : ''}`}>
      <div className="demo-card__step">Step {step}</div>
      <div className="demo-card__title">{title}</div>
      <p className="demo-card__text">{text}</p>
      <button
        type="button"
        className={`btn ${primary ? 'btn--primary' : ''} demo-card__button`}
        disabled={busy || !recordingId}
        onClick={() =>
          recordingId &&
          void playRecording({ recordingId, scenarioId: DEMO_SCENARIO, mode, speed: 2 })
        }
      >
        ▶ Watch ({modeInfo(mode)?.label ?? mode})
      </button>
      {!recordingId && results && (
        <span className="small faint">No recording of this run is available on this server.</span>
      )}
    </div>
  );
}

function Proof({
  title,
  metric,
  better,
}: {
  title: string;
  metric: string;
  better: ExperimentMode;
}) {
  const results = useLiveResults();
  const info = metricInfo(metric);
  const without = stat(results, DEMO_SCENARIO, 'NO_QOS', metric);
  const withQoSense = stat(results, DEMO_SCENARIO, better, metric);
  if (!without || !withQoSense) return null;
  return (
    <div className="proof">
      <div className="proof__title">{title}</div>
      <div className="proof__row">
        <div>
          <div className="proof__label">Without QoSense</div>
          <div className="proof__value proof__value--bad">{formatStat(without.median, info)}</div>
        </div>
        <div className="proof__arrow" aria-hidden="true">
          →
        </div>
        <div>
          <div className="proof__label">With QoSense</div>
          <div className="proof__value proof__value--good">
            {formatStat(withQoSense.median, info)}
          </div>
        </div>
      </div>
    </div>
  );
}

export function Welcome() {
  const results = useLiveResults();
  const setPage = useQoSenseStore((s) => s.setPage);
  const actionError = useQoSenseStore((s) => s.actionError);

  const rules = stat(results, DEMO_SCENARIO, 'TRADITIONAL_ADAPTIVE', 'classification_accuracy');
  const model = stat(results, DEMO_SCENARIO, 'CLASSIFIER_ONLY', 'classification_accuracy');
  const bulkBefore = stat(results, DEMO_SCENARIO, 'NO_QOS', 'bulk_transferred_megabytes');
  const bulkAfter = stat(results, DEMO_SCENARIO, 'CLASSIFIER_ONLY', 'bulk_transferred_megabytes');
  const generated = results?.generated_at?.slice(0, 10);

  return (
    <div className="welcome">
      <section className="welcome__hero">
        <h1 className="welcome__headline">
          QoSense keeps video calls and games smooth when someone else in the home starts a big
          download.
        </h1>
        <p className="welcome__lead">
          It runs on the home router. It watches the pattern of each traffic flow (never its
          content), recognises calls, games, video and downloads with a machine-learning model, and
          reshapes the router&apos;s Linux traffic queues so that delay-sensitive traffic is not
          stuck behind a download. Every change is safety-checked, applied, then measured.
        </p>
      </section>

      {results?.available && (
        <section aria-labelledby="proof-heading">
          <h2 id="proof-heading" className="welcome__h2">
            Measured result: {SCENARIO_STORY[DEMO_SCENARIO].title.toLowerCase()}
          </h2>
          <div className="proof-grid">
            <Proof
              title="Extra delay on the video call"
              metric="added_delay_median_ms"
              better="CLASSIFIER_ONLY"
            />
            <Proof title="Jitter (call stutter)" metric="jitter_median_ms" better="CLASSIFIER_ONLY" />
            {rules && model && (
              <div className="proof">
                <div className="proof__title">Traffic sorted correctly</div>
                <div className="proof__row">
                  <div>
                    <div className="proof__label">Fixed rules</div>
                    <div className="proof__value">{(rules.median * 100).toFixed(0)}%</div>
                  </div>
                  <div className="proof__arrow" aria-hidden="true">
                    →
                  </div>
                  <div>
                    <div className="proof__label">Model 1 (AI)</div>
                    <div className="proof__value proof__value--good">
                      {(model.median * 100).toFixed(0)}%
                    </div>
                  </div>
                </div>
              </div>
            )}
          </div>
          <p className="small faint welcome__source">
            Measured on our Ubuntu Linux laboratory with real traffic and real Linux traffic
            control: {results.total_runs} runs, each case repeated {results.repeats_per_cell}{' '}
            times, medians shown{generated ? `, ${generated}` : ''}. The broadband link is emulated,
            so this is not a measurement of any internet provider. &ldquo;With QoSense&rdquo; is{' '}
            {modeInfo('CLASSIFIER_ONLY')?.label}.
            {bulkBefore && bulkAfter && (
              <>
                {' '}
                <strong>The cost:</strong> while the call is protected the download moves less
                data ({bulkBefore.median.toFixed(0)} MB → {bulkAfter.median.toFixed(0)} MB in two
                minutes); it keeps running and is never stalled.
              </>
            )}{' '}
            <button type="button" className="link-button" onClick={() => setPage('results')}>
              See every result →
            </button>
          </p>
        </section>
      )}

      <section aria-labelledby="demo-heading">
        <h2 id="demo-heading" className="welcome__h2">
          See it for yourself (about one minute each)
        </h2>
        {actionError && <Notice tone="critical">{actionError}</Notice>}
        <div className="demo-grid">
          <DemoButton
            step={1}
            title="The problem"
            text="A real laboratory run without QoSense. 20 seconds in, a large download starts and the call's delay shoots up."
            mode="NO_QOS"
          />
          <DemoButton
            step={2}
            title="QoSense fixes it"
            text="The same test with QoSense on. Watch it detect the download, protect the call, check safety, apply the change and verify it."
            mode="CLASSIFIER_ONLY"
            primary
          />
          <div className="demo-card">
            <div className="demo-card__step">Or</div>
            <div className="demo-card__title">Try the simulator</div>
            <p className="demo-card__text">
              Choose a scenario and a mode and run it yourself. Simulated values are always marked
              SIMULATION.
            </p>
            <button type="button" className="btn demo-card__button" onClick={() => setPage('experiments')}>
              Choose a scenario
            </button>
          </div>
        </div>
        <p className="small faint" style={{ margin: '8px 0 0' }}>
          The two runs are recordings of real laboratory runs, replayed at double speed and marked
          REPLAY. This website does not control any real network.
        </p>
      </section>

      <section aria-labelledby="how-heading">
        <h2 id="how-heading" className="welcome__h2">
          How it works
        </h2>
        <ol className="how-grid">
          {PIPELINE.map((step, index) => (
            <li key={step.title} className="how-step">
              <span className="how-step__num">{index + 1}</span>
              <span className="how-step__title">{step.title}</span>
              <span className="how-step__text">{step.text}</span>
            </li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="read-heading" className="read-guide">
        <h2 id="read-heading" className="welcome__h2">
          Reading the dashboard
        </h2>
        <ul>
          <li>
            <DataModeBadge mode="SIMULATION" /> computed by the simulator ·{' '}
            <DataModeBadge mode="REPLAY" /> a recorded laboratory run played back ·{' '}
            <DataModeBadge mode="LIVE" /> measured now on the Linux laboratory. The badge at the top left always shows which one you are looking at.
          </li>
          <li>
            A dash (—) means &ldquo;not measured&rdquo;. QoSense never fills a gap with an example
            value.
          </li>
          <li>
            <strong>Network Overview</strong> is the live picture. <strong>Results</strong> compares
            the modes. The pages under &ldquo;Engineering detail&rdquo; show every internal step.
          </li>
        </ul>
      </section>
    </div>
  );
}
