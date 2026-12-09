/**
 * Real-world conditions: our household and controller on internet links taken
 * from public measurements (M-Lab India, a published 4G trace dataset).
 *
 * Numbers come unchanged from `GET /api/v1/results/real-world`. The links are
 * real-world recordings replayed in the laboratory; the traffic, the controller
 * and every result are ours. Each panel names its source, licence and caveats.
 */

import { useEffect, useState } from 'react';

import { api } from '@/api/client';
import type { RealWorldResults, RealWorldSource, RealWorldTest } from '@/api/types';
import { DataModeBadge, Panel } from '@/components/primitives';
import { MODES } from '@/lib/modes';
import { formatStat, metricInfo } from '@/lib/results';

const ROWS = [
  'added_delay_p95_ms',
  'voice_mos',
  'added_delay_median_ms',
  'streaming_delivery',
  'bulk_transferred_megabytes',
  'classification_accuracy',
] as const;

const TITLES: Record<string, string> = {
  real_4g: 'Real 4G connections (speed changes every 2 s, as measured)',
  india_median: 'A typical Indian connection',
  india_lower_quartile: 'A slower Indian connection',
  us_dsl_fcc: 'A US DSL home, with the delay real homes measured (FCC)',
  real_apps: 'Real application traffic (a recorded call, video stream and web browsing)',
};

const SCENARIO_TITLES: Record<string, string> = {
  real_4g_steady: 'Steady 4G link',
  real_4g_variable: 'Fluctuating 4G link',
  iso_during_call: 'Large download during a video call',
  real_app_traffic: 'Large download during a real recorded call, stream and browsing',
};

function SourceNote({
  source,
  adjustments,
}: {
  source: RealWorldSource;
  adjustments?: string[];
}) {
  return (
    <div className="muted small">
      <p style={{ margin: '0 0 4px' }}>
        <strong>Source:</strong> {source.dataset}
        {source.authors ? `, ${source.authors}` : ''}
        {source.venue ? `, ${source.venue}` : ''}
        {source.period ? `, ${source.period}` : ''}
        {source.download_tests ? `, ${source.download_tests.toLocaleString('en-IN')} tests` : ''}.
        Licence {source.licence}.{' '}
        <a href={source.url} target="_blank" rel="noreferrer">
          {source.doi ?? source.url}
        </a>
      </p>
      <ul className="plain-list" style={{ margin: 0 }}>
        {[...(adjustments ?? []), ...source.caveats].map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </div>
  );
}

function TestPanel({ test }: { test: RealWorldTest }) {
  const source = test.trace_source ?? test.link_profile?.source;
  const link = test.link_profile?.parameters;
  return (
    <Panel title={TITLES[test.test_id] ?? test.test_id}>
      {link && (
        <p style={{ marginTop: 0 }}>
          Link: <span className="mono">{link.bottleneck_download_mbps} Mbps</span> down,{' '}
          <span className="mono">{link.bottleneck_upload_mbps} Mbps</span> up,{' '}
          <span className="mono">{link.base_rtt_ms} ms</span> round trip
          {link.queue_limit_packets ? (
            <>
              , provider buffer <span className="mono">{link.queue_limit_packets}</span> packets
            </>
          ) : null}
          .
        </p>
      )}
      {test.scenarios.map((scenario) => {
        const modes = MODES.filter((m) => scenario.modes[m.id]);
        return (
          <div key={scenario.scenario_id} style={{ marginBottom: 'var(--gap-md)' }}>
            <h4 style={{ margin: '0 0 6px' }}>
              {SCENARIO_TITLES[scenario.scenario_id] ?? scenario.scenario_id}
            </h4>
            <div className="table-wrap">
              <table className="data results-table">
                <thead>
                  <tr>
                    <th scope="col">Measure</th>
                    {modes.map((m) => (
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
                  {ROWS.map((key) => {
                    const info = metricInfo(key);
                    if (!modes.some((m) => scenario.modes[m.id]?.metrics[key])) return null;
                    return (
                      <tr key={key}>
                        <td>{info.label}</td>
                        {modes.map((m) => {
                          const value = scenario.modes[m.id]?.metrics[key];
                          return (
                            <td className="num mono" key={m.id}>
                              {value ? formatStat(value.median, info) : '—'}
                            </td>
                          );
                        })}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        );
      })}
      <p className="faint small">
        {test.repeats_per_cell ?? '—'} runs per cell, {test.total_runs} in all; values are medians.
      </p>
      {source && (
        <SourceNote
          source={source}
          adjustments={[...(test.link_profile?.derived ?? []), ...(test.link_profile?.adjustments ?? [])]}
        />
      )}
    </Panel>
  );
}

export function RealWorldSection() {
  const [results, setResults] = useState<RealWorldResults | null>(null);
  useEffect(() => {
    let alive = true;
    api
      .realWorldResults()
      .then((value) => {
        if (alive) setResults(value);
      })
      .catch(() => {
        if (alive) setResults({ available: false, reason: 'The server did not answer.' });
      });
    return () => {
      alive = false;
    };
  }, []);

  if (!results?.available || !results.tests?.length) return null;
  return (
    <section
      aria-label="Real-world conditions"
      style={{ display: 'flex', flexDirection: 'column', gap: 'var(--gap-md)' }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <h2 style={{ margin: 0 }}>Real-world conditions</h2>
        <DataModeBadge
          mode="LIVE"
          title="Real-world link recordings replayed in the laboratory; results measured by us."
        />
      </div>
      <p className="muted" style={{ margin: 0 }}>
        The same household and controller, on internet links taken from public measurements of
        real connections, and with application traffic replayed packet by packet from public
        recordings of real use. The recordings are replayed in our laboratory; every result
        below was measured by us. No home router or internet provider was tested.
      </p>
      {results.tests.map((test) => (
        <TestPanel key={test.test_id} test={test} />
      ))}
    </section>
  );
}
