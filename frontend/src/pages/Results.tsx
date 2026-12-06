/**
 * Results: the published LIVE laboratory comparison, scenario by scenario.
 *
 * Numbers come unchanged from `GET /api/v1/results/live` (the same file that
 * generates docs/RESULTS.md). A mode that was not measured is shown as not
 * measured, never estimated.
 */

import { useState } from 'react';

import type { AANoise, ExperimentMode, LiveResults, Model2Verdict, RepeatedStat } from '@/api/types';
import { DataModeBadge, EmptyState, Notice, PageHeader, Panel } from '@/components/primitives';
import { MODES, modeInfo } from '@/lib/modes';
import {
  RESULT_METRICS,
  SCENARIO_STORY,
  cell,
  formatStat,
  metricInfo,
  useLiveResults,
} from '@/lib/results';
import { useQoSenseStore } from '@/store/useQoSenseStore';

const MODE_COLOR: Record<ExperimentMode, string> = {
  NO_QOS: 'var(--critical)',
  FIXED_SHAPING: 'var(--warning)',
  FIXED_CAKE: 'var(--warning)',
  ADAPTIVE_CAKE: 'var(--info)',
  TRADITIONAL_ADAPTIVE: 'var(--info)',
  CLASSIFIER_ONLY: 'var(--success)',
  FULL_QOSENSE: 'var(--bronze)',
};

function DelayBars({ scenarioId }: { scenarioId: string }) {
  const results = useLiveResults();
  const info = metricInfo('added_delay_median_ms');
  // Laboratory-only baselines appear once they have been measured.
  const rows = MODES.map((m) => ({
    mode: m,
    value: cell(results, scenarioId, m.id)?.metrics.added_delay_median_ms,
  })).filter((r) => !r.mode.liveOnly || r.value);
  const max = Math.max(1, ...rows.map((r) => r.value?.median ?? 0));

  return (
    <div className="delay-bars" role="img" aria-label="Typical extra delay for each mode">
      {rows.map(({ mode, value }) => (
        <div className="delay-bars__row" key={mode.id}>
          <span className="delay-bars__label">{mode.label}</span>
          <span className="delay-bars__track">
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
          <span className="delay-bars__value mono">
            {value ? formatStat(value.median, info) : <span className="faint">not measured yet</span>}
          </span>
        </div>
      ))}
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
      <span className="mono">{formatStat(fixed.median, info)}</span>, against{' '}
      <span className="mono">{formatStat(mode3.median, info)}</span> for{' '}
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
      <p style={{ margin: 0 }}>
        We ran {modeInfo(noise.mode)?.label ?? noise.mode} twice on each of {noise.pairs} seeds,
        with the same code and the same traffic. The worst-5% extra delay of the two copies
        typically differed by{' '}
        <strong className="mono">{noise.p95_delay_abs_difference_median_ms.toFixed(1)} ms</strong>{' '}
        (at most {noise.p95_delay_abs_difference_max_ms.toFixed(1)} ms). That is the lab&apos;s own
        noise: a difference between two modes smaller than this does not show that one is better.
        These copies are not counted in the table above.
      </p>
    </Panel>
  );
}

const CAKE_ROWS = [
  'added_delay_median_ms',
  'added_delay_p95_ms',
  'recovery_seconds_after_drop',
  'qoo_interactive',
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
    <Panel title="Against what home routers already ship (CAKE)">
      <p style={{ marginTop: 0 }}>
        CAKE is the smart queue in many home routers. <strong>Fixed CAKE</strong> runs at 95% of
        the plan rate and never changes. <strong>CAKE + autorate</strong> adds cake-autorate, an
        open-source script that moves CAKE&apos;s rate from its own delay pings, with its default
        settings. Neither sorts traffic. These were measured in their own batch (
        {cake.repeats_per_cell ?? '?'} runs per cell), with two modes from above run again
        alongside, because the lab&apos;s speed varies slightly between sessions: compare the
        columns in this table with each other, not with the table above.
      </p>
      <div className="table-wrap">
        <table className="data results-table">
          <thead>
            <tr>
              <th />
              {modes.map((m) => (
                <th key={m.id}>{m.label}</th>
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
                    <td key={m.id} className="mono">
                      {value ? formatStat(value.median, info) : key === 'recovery_seconds_after_drop' ? 'never' : '—'}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted" style={{ marginBottom: 0 }}>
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
      <p style={{ marginTop: 0 }}>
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
        <p className="muted" style={{ marginBottom: 0 }}>
          In this case, over {row.paired_seeds} runs with the same traffic, Mode 4&apos;s worst
          moments were typically{' '}
          <span className="mono">{Math.abs(diff).toFixed(1)} ms</span>{' '}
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
    <div className="faint small">
      {(value.min * scale).toFixed(digits)}–{(value.max * scale).toFixed(digits)}
    </div>
  );
}

export function Results() {
  const results = useLiveResults();
  const busy = useQoSenseStore((s) => s.busy);
  const actionError = useQoSenseStore((s) => s.actionError);
  const playRecording = useQoSenseStore((s) => s.playRecording);
  const scenarios = results?.scenarios ?? [];
  const [chosen, setChosen] = useState<string | null>(null);
  const scenarioId = chosen ?? scenarios[0]?.scenario_id ?? null;

  if (!results) {
    return <EmptyState title="Loading the measured results…" />;
  }
  if (!results.available || !scenarioId) {
    return (
      <EmptyState
        title="No laboratory results are published on this server."
        hint={results.reason ?? 'Run the LIVE comparison to publish them.'}
      />
    );
  }

  const story = SCENARIO_STORY[scenarioId];
  const measuredModes = MODES.filter((m) => cell(results, scenarioId, m.id));
  const metrics = RESULT_METRICS.filter((info) =>
    measuredModes.some((m) => cell(results, scenarioId, m.id)?.metrics[info.key]),
  );

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--gap-md)' }}>
      <PageHeader
        title="Results from the Linux laboratory"
        description={`Each case was run ${results.repeats_per_cell ?? '—'} times in every mode on real Linux networking (${results.total_runs ?? '—'} runs in all). Values are medians; the small grey range underneath is the lowest and highest run.`}
        actions={
          <DataModeBadge mode="LIVE" title="Measured on the Ubuntu laboratory, then published." />
        }
      />

      <div className="segmented" role="tablist" aria-label="Scenario">
        {scenarios.map((s) => (
          <button
            key={s.scenario_id}
            type="button"
            role="tab"
            aria-selected={s.scenario_id === scenarioId}
            className="segmented__item"
            onClick={() => setChosen(s.scenario_id)}
          >
            {SCENARIO_STORY[s.scenario_id]?.title ?? s.scenario_id}
          </button>
        ))}
      </div>

      {story && <p className="muted" style={{ margin: 0 }}>{story.story}</p>}

      <Panel title="Extra delay for calls and games (lower is better)">
        <DelayBars scenarioId={scenarioId} />
      </Panel>

      {actionError && <Notice tone="critical">{actionError}</Notice>}

      <Panel title="Every measured value" flush>
        <div className="table-wrap">
          <table className="data results-table">
            <thead>
              <tr>
                <th scope="col">Measure</th>
                {measuredModes.map((m) => (
                  <th scope="col" className="num" key={m.id}>
                    {m.number}
                    <div className="faint small" style={{ textTransform: 'none', letterSpacing: 0 }}>
                      {m.short}
                    </div>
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
                      <span className="faint small">
                        {' '}
                        · {info.lowerIsBetter ? 'lower is better' : 'higher is better'}
                      </span>
                    )}
                  </td>
                  {measuredModes.map((m) => {
                    const value = cell(results, scenarioId, m.id)?.metrics[info.key];
                    return (
                      <td className="num" key={m.id}>
                        {value ? (
                          <>
                            <span className="mono">{formatStat(value.median, info)}</span>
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
              <tr>
                <td>Watch a recorded run</td>
                {measuredModes.map((m) => {
                  const recordingId = cell(results, scenarioId, m.id)?.recording_id;
                  return (
                    <td className="num" key={m.id}>
                      {recordingId ? (
                        <button
                          type="button"
                          className="btn"
                          style={{ padding: '3px 10px' }}
                          disabled={busy}
                          onClick={() =>
                            void playRecording({
                              recordingId,
                              scenarioId,
                              mode: m.id,
                              speed: 2,
                            })
                          }
                        >
                          ▶ Replay
                        </button>
                      ) : (
                        <span className="faint small">not available</span>
                      )}
                    </td>
                  );
                })}
              </tr>
            </tbody>
          </table>
        </div>
      </Panel>

      {results.model_2_verdict && (
        <Model2VerdictPanel verdict={results.model_2_verdict} scenarioId={scenarioId} />
      )}

      {results.aa_noise?.[scenarioId] && <NoisePanel noise={results.aa_noise[scenarioId]!} />}

      {results.cake && <CakePanel cake={results.cake} scenarioId={scenarioId} />}

      <Panel title="Reading these results honestly">
        <ul className="plain-list">
          <li>
            <strong>QoSense removes almost all of the extra delay</strong> that a download or a
            speed drop causes, in every scenario.
          </li>
          <li>
            <strong>Fixed rules (Mode 2) and Model 1 (Mode 3) are close, but not equal.</strong>{' '}
            During the large download, rules kept the worst moments of delay lower; in the other
            two cases the gap is within the lab&apos;s run-to-run noise. Model 1 sorts traffic correctly far more
            often, and it lets the large download move more data. Both use the same capacity estimator, decision engine,
            Safety Guard and verifier, so the comparison isolates the classifier.
          </li>
          <BaselineReading scenarioId={scenarioId} />
          <li>
            <strong>The trade-off:</strong> protecting calls gives large downloads less bandwidth
            while they compete. Downloads keep moving; none stalled in any run.
          </li>
          <li>
            <strong>{modeInfo('FULL_QOSENSE')?.label}</strong> adds Model 2, the congestion
            predictor.{' '}
            {results.model_2_verdict
              ? 'It passed its offline tests first and was then measured here like every other mode; the panel above gives the verdict.'
              : 'It is shown here only once it has passed its offline tests and been measured in the laboratory; until then its column is absent rather than estimated.'}
          </li>
          <li>
            The broadband link is emulated with Linux <span className="mono">netem</span>. These are
            laboratory measurements, not measurements of any internet provider.
          </li>
        </ul>
      </Panel>
    </div>
  );
}
