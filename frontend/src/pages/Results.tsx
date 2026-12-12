/**
 * Results: the published LIVE laboratory comparison, scenario by scenario.
 *
 * Numbers come unchanged from `GET /api/v1/results/live` (the same file that
 * generates docs/RESULTS.md). A mode that was not measured is shown as not
 * measured, never estimated.
 */

import { Play } from 'lucide-react';
import { useState } from 'react';

import type { AANoise, ExperimentMode, LiveResults, Model2Verdict, RepeatedStat } from '@/api/types';
import {
  Button,
  DataModeBadge,
  EmptyState,
  PageHeader,
  Panel,
  Tabs,
} from '@/components/primitives';
import { SessionRuns } from '@/components/SessionRuns';
import { readQuery, writeQuery } from '@/lib/router';
import { MODES, modeInfo } from '@/lib/modes';
import {
  RESULT_METRICS,
  SCENARIO_STORY,
  cell,
  formatStat,
  metricInfo,
  OFFLINE_SNAPSHOT_NOTE,
  isOfflineSnapshot,
  useLiveResults,
} from '@/lib/results';
import { useQoSenseStore } from '@/store/useQoSenseStore';

import { RealWorldSection } from './RealWorld';

/** No QoS is the problem (ink); Mode 3 is what QoSense ships (the accent). */
const MODE_COLOR: Record<ExperimentMode, string> = {
  NO_QOS: 'var(--ink)',
  FIXED_SHAPING: 'var(--ink-subtle)',
  FIXED_CAKE: 'var(--ink-subtle)',
  ADAPTIVE_CAKE: 'var(--ink-subtle)',
  TRADITIONAL_ADAPTIVE: 'var(--ink-subtle)',
  CLASSIFIER_ONLY: 'var(--accent)',
  FULL_QOSENSE: 'var(--ink-subtle)',
};

function DelayBars({ scenarioId }: { scenarioId: string }) {
  const results = useLiveResults();
  const busy = useQoSenseStore((s) => s.busy);
  const pendingRecording = useQoSenseStore((s) => s.pendingRecordingId);
  const playRecording = useQoSenseStore((s) => s.playRecording);
  const info = metricInfo('added_delay_median_ms');
  // Laboratory-only baselines appear once they have been measured.
  const rows = MODES.map((m) => ({
    mode: m,
    value: cell(results, scenarioId, m.id)?.metrics.added_delay_median_ms,
  })).filter((r) => !r.mode.liveOnly || r.value);
  const max = Math.max(1, ...rows.map((r) => r.value?.median ?? 0));

  return (
    <div className="delay-bars">
      {rows.map(({ mode, value }) => {
        const recordingId = cell(results, scenarioId, mode.id)?.recording_id ?? null;
        return (
        <div className="delay-bars__row" key={mode.id}>
          <span className="delay-bars__label">
            <span className="delay-bars__number">{mode.number}</span>
            {mode.short}
          </span>
          <span className="delay-bars__track" aria-hidden="true">
            {value && (
              <span
                className="delay-bars__fill"
                style={{
                  width: `${Math.max(0.6, (value.median / max) * 100)}%`,
                  background: MODE_COLOR[mode.id],
                }}
              />
            )}
          </span>
          <span className="delay-bars__value">
            {value ? formatStat(value.median, info) : <span className="faint">not measured yet</span>}
            {recordingId ? (
              <Button
                size="sm"
                variant="ghost"
                icon={<Play size={14} strokeWidth={2} aria-hidden="true" />}
                aria-label={`Replay ${mode.label}`}
                disabled={busy}
                pending={pendingRecording === recordingId}
                onClick={() =>
                  void playRecording({ recordingId, scenarioId, mode: mode.id, speed: 2 })
                }
              >
                Replay
              </Button>
            ) : (
              <span className="faint small">no recording</span>
            )}
          </span>
        </div>
        );
      })}
    </div>
  );
}

/**
 * The fixed FQ-CoDel baseline against Mode 3, in this scenario, in measured
 * numbers. Absent when the baseline was not measured.
 */
function BaselineReading({ scenarioId }: { scenarioId: string }) {
  const results = useLiveResults();
  const info = metricInfo('added_delay_p95_ms');
  const fixed = cell(results, scenarioId, 'FIXED_SHAPING')?.metrics.added_delay_p95_ms;
  const mode3 = cell(results, scenarioId, 'CLASSIFIER_ONLY')?.metrics.added_delay_p95_ms;
  if (!fixed || !mode3) return null;
  return (
    <li>
      <strong>Why not just switch on a fair queue?</strong> The{' '}
      {modeInfo('FIXED_SHAPING')?.label} column is that: one FQ-CoDel queue at 95% of the plan
      speed, set once. Here its worst-5% extra delay was{' '}
      {formatStat(fixed.median, info)}, against{' '}
      {formatStat(mode3.median, info)} for{' '}
      {modeInfo('CLASSIFIER_ONLY')?.label}.{' '}
      {fixed.median <= mode3.median
        ? 'Here the fixed queue did as well or better: when the link speed stays as planned, a well-set fair queue is hard to beat. QoSense earns its place when the speed changes or traffic needs different treatment.'
        : 'A fixed setting cannot follow the link when its speed changes or tell a call from a download; QoSense measures the link and adapts.'}
    </li>
  );
}

/**
 * How much two runs of the same code differ on their own. A gap between modes
 * smaller than this is not evidence; the numbers come from the server.
 */
function NoisePanel({ noise }: { noise: AANoise }) {
  return (
    <Panel title="How much do two identical runs differ? (testbed noise)">
      <p>
        We ran {modeInfo(noise.mode)?.label ?? noise.mode} twice on each of {noise.pairs} seeds,
        with the same code and the same traffic. The worst-5% extra delay of the two copies
        typically differed by{' '}
        <strong>{noise.p95_delay_abs_difference_median_ms.toFixed(1)} ms</strong>{' '}
        (at most {noise.p95_delay_abs_difference_max_ms.toFixed(1)} ms). That is the lab&apos;s own
        noise: a difference between two modes smaller than this does not show that one is better.
        These copies are not counted in the main table.
      </p>
    </Panel>
  );
}

const CAKE_ROWS = [
  'added_delay_median_ms',
  'added_delay_p95_ms',
  'recovery_seconds_after_drop',
  'qoo_interactive',
  'voice_mos',
  'bulk_transferred_megabytes',
];

/**
 * The CAKE baselines: what home routers already ship. Measured in their own
 * batch, with the fixed FQ-CoDel baseline and Mode 3 run again alongside, so
 * only the columns inside this panel are compared with each other.
 */
function CakePanel({ cake, scenarioId }: { cake: NonNullable<LiveResults['cake']>; scenarioId: string }) {
  const scenario = cake.scenarios?.find((s) => s.scenario_id === scenarioId);
  if (!scenario) return null;
  const modes = MODES.filter((m) => scenario.modes[m.id]);
  const rows = CAKE_ROWS.map((key) => ({ info: metricInfo(key), key })).filter(({ key }) =>
    modes.some((m) => scenario.modes[m.id]?.metrics[key]),
  );
  return (
    <Panel title="Against what home routers already ship (CAKE)" tour="cake">
      <p className="muted">
        CAKE is the smart queue many home routers ship. Fixed CAKE runs at 95% of the plan rate;
        CAKE with autorate adjusts that rate from its own delay pings. Neither sorts traffic.
        Measured in their own batch ({cake.repeats_per_cell ?? '?'} runs per case), with two
        modes from the main table run again alongside for a fair comparison.
      </p>
      <div className="table-wrap">
        <table className="data results-table">
          <thead>
            <tr>
              <th />
              {modes.map((m) => (
                <th key={m.id} className="num">
                  {m.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map(({ key, info }) => (
              <tr key={key}>
                <th scope="row">{info.label}</th>
                {modes.map((m) => {
                  const value = scenario.modes[m.id]?.metrics[key];
                  return (
                    <td key={m.id} className="num">
                      {value ? formatStat(value.median, info) : key === 'recovery_seconds_after_drop' ? 'never' : '—'}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="small faint">
        cake-autorate&apos;s defaults aim to keep extra delay under about 30 ms, so it settles above
        the 10 ms this page counts as recovered. It measures round trips, so it cannot tell which
        direction is busy and also slows uploads.
      </p>
    </Panel>
  );
}

/**
 * Does Model 2 earn its place? The rule was agreed before Mode 4 was measured;
 * the verdict comes from the server, computed from the same runs as the table.
 */
function Model2VerdictPanel({ verdict, scenarioId }: { verdict: Model2Verdict; scenarioId: string }) {
  const row = verdict.scenarios.find((s) => s.scenario_id === scenarioId);
  const diff = row?.median_difference_ms;
  return (
    <Panel title="Does Model 2 help? Mode 4 against Mode 3">
      <p>
        <strong>
          {verdict.model_2_kept
            ? 'Yes. Mode 4 beat Mode 3, so Model 2 is kept.'
            : 'No. Mode 4 did not beat Mode 3, so QoSense uses Mode 3 (Model 1 only).'}
        </strong>{' '}
        Model 2 tries to predict congestion a few seconds early. We agreed the test before
        measuring it: keep Model 2 only if adding it clearly lowers the worst moments of delay
        for calls and games (the 95th percentile) in every case, over at least{' '}
        {verdict.min_paired_seeds} paired runs.
      </p>
      {row && diff !== undefined && (
        <p className="muted">
          In this case, over {row.paired_seeds} runs with the same traffic, Mode 4&apos;s worst
          moments were typically{' '}
          <strong className="num">{Math.abs(diff).toFixed(1)} ms</strong>{' '}
          {diff > 0 ? 'worse' : diff < 0 ? 'better' : 'different'} than Mode 3&apos;s
          {row.mode_4_better ? '.' : ', which is not a clear improvement.'} Mode 4 stays
          available here so you can replay it and check.
        </p>
      )}
    </Panel>
  );
}

function Range({ value, digits, scale = 1 }: { value: RepeatedStat; digits: number; scale?: number }) {
  if (value.runs < 2 || value.min === value.max) return null;
  return (
    <div className="faint small" title="Lowest and highest run">
      {(value.min * scale).toFixed(digits)}–{(value.max * scale).toFixed(digits)}
    </div>
  );
}

export function Results() {
  const results = useLiveResults();
  const scenarios = results?.scenarios ?? [];
  const [chosen, setChosen] = useState<string | null>(() => readQuery('scenario'));
  const scenarioId =
    (chosen && scenarios.some((s) => s.scenario_id === chosen) ? chosen : null) ??
    scenarios[0]?.scenario_id ??
    null;

  const choose = (id: string) => {
    setChosen(id);
    writeQuery('scenario', id);
  };

  if (!results) {
    return <EmptyState title="Loading the measured results…" />;
  }
  if (!results.available || !scenarioId) {
    return (
      <>
        <PageHeader title="Results from the Linux laboratory" />
        <EmptyState
          title="No laboratory results are published on this server."
          hint={results.reason ?? 'Run the LIVE comparison to publish them.'}
        />
        <SessionRuns />
      </>
    );
  }

  const story = SCENARIO_STORY[scenarioId];
  const measuredModes = MODES.filter((m) => cell(results, scenarioId, m.id));
  const metrics = RESULT_METRICS.filter((info) =>
    measuredModes.some((m) => cell(results, scenarioId, m.id)?.metrics[info.key]),
  );

  return (
    <>
      {isOfflineSnapshot(results) && (
        <p className="offline-note" role="status">
          {OFFLINE_SNAPSHOT_NOTE}
        </p>
      )}
      <PageHeader
        title="Results from the Linux laboratory"
        description={`Every case was run ${results.repeats_per_cell ?? '—'} times in each mode on real Linux networking, ${results.total_runs ?? '—'} runs in all. Values are medians; the small range under a value is the lowest and highest run.`}
        actions={
          <DataModeBadge mode="LIVE" title="Measured on the Ubuntu laboratory, then published." />
        }
      />

      <div data-tour="scenario-tabs">
      <Tabs
        label="Scenario"
        selected={scenarioId}
        onSelect={choose}
        items={scenarios.map((s) => ({
          id: s.scenario_id,
          label: SCENARIO_STORY[s.scenario_id]?.title ?? s.scenario_id,
        }))}
      >
        {story && <p className="muted">{story.story}</p>}

        <Panel title="Extra delay for calls and games (lower is better)" hint="Median of every run" tour="delay-bars">
          <DelayBars scenarioId={scenarioId} />
        </Panel>

        <Panel title="Every measured value" flush>
          <div className="table-wrap">
            <table className="data results-table">
              <thead>
                <tr>
                  <th scope="col">Measure</th>
                  {measuredModes.map((m) => (
                    <th scope="col" className="num" key={m.id}>
                      {m.number}
                      <div className="faint small">{m.short}</div>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {metrics.map((info) => (
                  <tr key={info.key}>
                    <td>
                      {info.label}
                      {info.lowerIsBetter !== null && (
                        <div className="faint small">
                          {info.lowerIsBetter ? 'Lower is better' : 'Higher is better'}
                        </div>
                      )}
                    </td>
                    {measuredModes.map((m) => {
                      const value = cell(results, scenarioId, m.id)?.metrics[info.key];
                      return (
                        <td className="num" key={m.id}>
                          {value ? (
                            <>
                              {formatStat(value.median, info)}
                              <Range value={value} digits={info.digits} scale={info.scale} />
                            </>
                          ) : (
                            <span className="faint">—</span>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>

        {results.cake && <CakePanel cake={results.cake} scenarioId={scenarioId} />}

        {results.model_2_verdict && (
          <Model2VerdictPanel verdict={results.model_2_verdict} scenarioId={scenarioId} />
        )}
      </Tabs>
      </div>

      <RealWorldSection />

      <details className="disclosure method" data-tour="method">
        <summary>Method and caveats</summary>
        <div className="stack">
          {results.aa_noise?.[scenarioId] && <NoisePanel noise={results.aa_noise[scenarioId]!} />}
          <Panel title="Reading these results honestly">
            <ul className="plain-list">
              <li>
                <strong>QoSense removes almost all of the extra delay</strong> that a download or a
                speed drop causes, in every scenario.
              </li>
              <li>
                <strong>Fixed rules (Mode 2) and Model 1 (Mode 3) are close, but not equal.</strong>{' '}
                During the large download, rules kept the worst moments of delay lower; in the
                other two cases the gap is within the laboratory&apos;s run-to-run noise. Model 1
                sorts traffic correctly far more often and lets the download move more data. Both
                share the same capacity estimator, decision engine, Safety Guard and verifier, so
                the comparison isolates the classifier.
              </li>
              <BaselineReading scenarioId={scenarioId} />
              <li>
                <strong>The trade-off:</strong> protecting calls gives large downloads less
                bandwidth while they compete. Downloads keep moving; none stalled in any run.
              </li>
              <li>
                <strong>{modeInfo('FULL_QOSENSE')?.label}</strong> adds Model 2, the congestion
                predictor.{' '}
                {results.model_2_verdict
                  ? 'It passed its offline tests first and was then measured here like every other mode; the Model 2 panel gives the verdict.'
                  : 'It is shown only once it has passed its offline tests and been measured in the laboratory; until then its column is absent rather than estimated.'}
              </li>
              <li>
                The broadband link is emulated with Linux <code>netem</code>. These are laboratory
                measurements, not measurements of any internet provider.
              </li>
            </ul>
          </Panel>
        </div>
      </details>

      <div data-tour="session-runs">
        <SessionRuns />
      </div>
    </>
  );
}
