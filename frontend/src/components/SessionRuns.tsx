/**
 * The runs started in this browser session, and the report of the latest one.
 * Shown on the Results page under the published laboratory results.
 */

import { Download, RefreshCw } from 'lucide-react';

import type { ExperimentState, MetricSummary } from '@/api/types';
import { humanise, num, seconds } from '@/lib/format';
import { modeInfo, modeLabel } from '@/lib/modes';
import { useQoSenseStore } from '@/store/useQoSenseStore';
import {
  Button,
  DataModeBadge,
  DataTable,
  EmptyState,
  KeyValue,
  Notice,
  Panel,
  StatusText,
} from './primitives';

export function SessionRuns() {
  const experiments = useQoSenseStore((s) => s.experiments);
  const report = useQoSenseStore((s) => s.report);
  const experiment = useQoSenseStore((s) => s.experiment);
  const refreshReport = useQoSenseStore((s) => s.refreshReport);
  const setPage = useQoSenseStore((s) => s.setPage);

  return (
    <section className="stack" aria-labelledby="session-runs">
      <div className="toolbar toolbar--spread">
        <div>
          <h2 className="section-title" id="session-runs">
            Your runs this session
          </h2>
          <p className="section-lead">
            Runs you started from the Run page. Each one records its scenario, mode and seed, so
            it can be repeated exactly.
          </p>
        </div>
        {experiment && (
          <Button
            size="sm"
            icon={<RefreshCw size={14} strokeWidth={1.75} aria-hidden="true" />}
            onClick={() => void refreshReport()}
          >
            Refresh report
          </Button>
        )}
      </div>

      <Panel title="Runs" flush>
        <DataTable<ExperimentState>
          rows={[...experiments].reverse()}
          rowKey={(item) => item.config.experiment_id}
          empty={
            <EmptyState
              title="No runs yet."
              hint="Start one from the Run page. It will be listed here."
              action={
                <Button size="sm" onClick={() => setPage('run')}>
                  Go to Run
                </Button>
              }
            />
          }
          columns={[
            { key: 'id', header: 'Run', cell: (item) => item.config.experiment_id },
            { key: 'scenario', header: 'Scenario', cell: (item) => item.config.scenario_name },
            {
              key: 'mode',
              header: 'Mode',
              cell: (item) => (
                <>
                  {modeInfo(item.config.mode)?.short ?? item.config.mode}
                  {item.mode_availability.degraded && (
                    <>
                      {' '}
                      <StatusText tone="warning">degraded</StatusText>
                    </>
                  )}
                </>
              ),
            },
            { key: 'data', header: 'Data', cell: (item) => <DataModeBadge mode={item.config.data_mode} /> },
            { key: 'seed', header: 'Seed', numeric: true, cell: (item) => item.config.seed },
            { key: 'status', header: 'Status', cell: (item) => humanise(item.status) },
          ]}
        />
      </Panel>

      {report && <ReportPanel />}
    </section>
  );
}

function ReportPanel() {
  const report = useQoSenseStore((s) => s.report);
  if (!report) return null;

  const exportReport = () => {
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `${report.experiment_id}-report.json`;
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <Panel
      title={`Report for ${report.experiment_id}`}
      actions={
        <>
          <DataModeBadge mode={report.data_mode} />
          <Button
            size="sm"
            icon={<Download size={14} strokeWidth={1.75} aria-hidden="true" />}
            onClick={exportReport}
          >
            Download JSON
          </Button>
        </>
      }
    >
      <div className="grid grid--2">
        <KeyValue
          rows={[
            ['Scenario', report.config.scenario_name],
            ['Mode', modeLabel(report.config.mode)],
            ['Seed', String(report.config.seed)],
            ['Observed duration', seconds(report.duration_observed_seconds)],
            ['Samples', String(report.sample_count)],
          ]}
        />
        <KeyValue
          rows={[
            ['Policy changes', String(report.policy_changes)],
            ['Safety rejections', String(report.safety_rejections)],
            ['Rollbacks', String(report.rollbacks)],
            ['Seconds the download made no progress', String(report.zero_progress_windows)],
            [
              'Download transferred',
              report.bulk_transferred_megabytes === null
                ? '—'
                : `${report.bulk_transferred_megabytes.toFixed(1)} MB`,
            ],
            [
              "Jain's fairness index",
              report.jain_fairness_index === null
                ? 'Not computed'
                : report.jain_fairness_index.toFixed(4),
            ],
          ]}
        />
      </div>
      <p className="small faint">{report.fairness_basis}</p>

      <SummaryTable summaries={report.summaries} />

      <Notice tone="warning">
        <strong>Limitations</strong>
        <ul className="plain-list" style={{ marginTop: 'var(--space-1)' }}>
          {report.limitations.map((limitation) => (
            <li key={limitation}>{limitation}</li>
          ))}
        </ul>
      </Notice>
    </Panel>
  );
}

export function SummaryTable({ summaries }: { summaries: MetricSummary[] }) {
  return (
    <DataTable<MetricSummary>
      rows={summaries}
      rowKey={(s) => s.metric}
      empty={<EmptyState title="No metric samples recorded." />}
      columns={[
        { key: 'metric', header: 'Metric', cell: (s) => s.metric.replace(/_/g, ' ') },
        { key: 'unit', header: 'Unit', cell: (s) => <span className="faint">{s.unit}</span> },
        { key: 'samples', header: 'Samples', numeric: true, cell: (s) => s.samples },
        { key: 'median', header: 'Median', numeric: true, cell: (s) => num(s.median, 2) },
        { key: 'p25', header: '25th', numeric: true, cell: (s) => num(s.p25, 2) },
        { key: 'p75', header: '75th', numeric: true, cell: (s) => num(s.p75, 2) },
        { key: 'min', header: 'Min', numeric: true, cell: (s) => num(s.minimum, 2) },
        { key: 'max', header: 'Max', numeric: true, cell: (s) => num(s.maximum, 2) },
      ]}
    />
  );
}
