/**
 * Under the hood: every internal step of the controller, for a reader who wants
 * the engineering detail. One page, five sections, and each panel appears in
 * exactly one of them.
 */

import { type MouseEvent, useEffect } from 'react';
import { useShallow } from 'zustand/react/shallow';

import type { ClassificationResult, PolicyHistoryEntry } from '@/api/types';
import {
  DelayJitterChart,
  JitterArrivalTimeline,
  QueueLossChart,
  ThroughputChart,
} from '@/components/charts';
import { EventTimeline } from '@/components/EventTimeline';
import { FlowTable } from '@/components/FlowTable';
import {
  Badge,
  DataModeBadge,
  DataTable,
  EmptyState,
  KeyValue,
  Notice,
  PageHeader,
  Panel,
  StatusText,
} from '@/components/primitives';
import { SummaryTable } from '@/components/SessionRuns';
import { CLASS_COLOR, CLASS_LABEL, modelStateTone } from '@/lib/colors';
import { clockTime, humanise, num } from '@/lib/format';
import { modelStateLabel, profileLabel, readable } from '@/lib/labels';
import { DETAILS_SECTIONS, type DetailsSection, hrefFor } from '@/lib/router';
import {
  CongestionPredictorPanel,
  NetworkHealthPanel,
  TrafficClassifierPanel,
  TrafficFlowPanel,
} from '@/panels/observation';
import {
  EnforcementPanel,
  IntentPanel,
  PriorityDecisionCentre,
  SafetyGuardPanel,
  VerificationPanel,
} from '@/panels/decision';
import { selectFlowList, selectModels, useQoSenseStore } from '@/store/useQoSenseStore';
import { useTheme } from '@/theme/useTheme';

const SECTION_INTRO: Record<DetailsSection, string> = {
  traffic: 'Every flow the observer sees, the class it was given, and the evidence behind it.',
  models:
    'The two Light Gradient Boosting Machine (LightGBM) models. A model counts as active only when it is loaded and running.',
  controller: 'How the link capacity was estimated, which policy was chosen, and whether it held.',
  safety: 'Safety rejections, rollbacks, the watchdog, and the full event trace.',
  performance: 'Delay, jitter, loss, throughput and queue depth, with each metric defined.',
};

export function Details() {
  // Charts and the scene paint with colour values rather than CSS custom
  // properties, so they repaint when the theme changes.
  useTheme();

  const section = useQoSenseStore((s) => s.detailsSection);
  const setPage = useQoSenseStore((s) => s.setPage);
  const dataMode = useQoSenseStore((s) => s.experiment?.config.data_mode ?? null);
  const current = DETAILS_SECTIONS.find((s) => s.id === section) ?? DETAILS_SECTIONS[0];

  const open = (event: MouseEvent<HTMLAnchorElement>, id: DetailsSection) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
    event.preventDefault();
    setPage('details', id);
  };

  return (
    <>
      <PageHeader
        title="Under the hood"
        description="Each step the controller takes, shown with the data behind it. Values come from the current run."
        actions={dataMode ? <DataModeBadge mode={dataMode} /> : <Badge>No run yet</Badge>}
      />
      <div className="details-layout">
        <nav className="subnav" aria-label="Sections" data-tour="details-subnav">
          {DETAILS_SECTIONS.map((item) => (
            <a
              key={item.id}
              href={hrefFor('details', item.id)}
              className="subnav__link"
              aria-current={item.id === section ? 'page' : undefined}
              onClick={(event) => open(event, item.id)}
            >
              {item.label}
            </a>
          ))}
        </nav>
        <div className="details-content" data-tour="details-body">
          <div>
            <h2 className="section-title">{current.label}</h2>
            <p className="section-lead">{SECTION_INTRO[section]}</p>
          </div>
          {section === 'traffic' && <TrafficSection />}
          {section === 'models' && <ModelsSection />}
          {section === 'controller' && <ControllerSection />}
          {section === 'safety' && <SafetySection />}
          {section === 'performance' && <PerformanceSection />}
        </div>
      </div>
    </>
  );
}

/** Project-relative artifact path; an absolute path would expose the host's folders. */
function shortArtifactPath(path: string | null | undefined): string {
  if (!path) return 'none loaded';
  const parts = path.split(/[\\/]/);
  const app = parts.lastIndexOf('app');
  return app >= 0 ? parts.slice(app).join('/') : (parts[parts.length - 1] ?? path);
}

// -------------------------------------------------------------------- traffic

function TrafficSection() {
  const correctFlow = useQoSenseStore((s) => s.correctFlow);
  const flows = useQoSenseStore(useShallow(selectFlowList));
  const classifications = useQoSenseStore((s) => s.classifications);
  const selectedFlowId = useQoSenseStore((s) => s.selectedFlowId);
  const selectFlow = useQoSenseStore((s) => s.selectFlow);
  const featureWindows = useQoSenseStore((s) => s.featureWindows);

  return (
    <>
      <Panel title="Active flows" hint="Select a row to see its evidence">
        <FlowTable
          flows={flows}
          classifications={classifications}
          selectedFlowId={selectedFlowId}
          onSelect={selectFlow}
          showFilters
          onCorrect={(flowId, trafficClass) => void correctFlow(flowId, trafficClass)}
        />
      </Panel>
      <div className="pipeline-grid">
        <TrafficFlowPanel
          flows={flows}
          featureWindows={featureWindows}
          selectedFlowId={selectedFlowId}
        />
        <Panel title="Traffic classes">
          <ul className="check-list">
            {Object.entries(CLASS_LABEL).map(([key, label]) => (
              <li key={key} className="toolbar toolbar--spread">
                <span className="legend__item" style={{ color: 'var(--ink)' }}>
                  <span
                    className="legend__swatch"
                    style={{ background: CLASS_COLOR[key as keyof typeof CLASS_COLOR] }}
                  />
                  {label}
                </span>
                <span className="faint">
                  {flows.filter((f) => f.traffic_class === key).length} flows
                </span>
              </li>
            ))}
          </ul>
          <p className="small faint">
            Broad behaviour classes, inferred from flow metadata. QoSense does not claim to know
            which application is behind an encrypted flow.
          </p>
        </Panel>
      </div>
    </>
  );
}

// --------------------------------------------------------------------- models

function ModelsSection() {
  const models = useQoSenseStore(useShallow(selectModels));
  const flows = useQoSenseStore(useShallow(selectFlowList));
  const classifications = useQoSenseStore((s) => s.classifications);
  const prediction = useQoSenseStore((s) => s.prediction);
  const snapshot = useQoSenseStore((s) => s.snapshot);
  const selectedFlowId = useQoSenseStore((s) => s.selectedFlowId);

  const selectedFlow =
    flows.find((f) => f.flow_id === selectedFlowId) ??
    [...flows].sort((a, b) => b.bytes_per_second - a.bytes_per_second)[0];

  return (
    <>
      <div className="pipeline-grid">
        {models.map((model) => (
          <Panel
            key={model.key}
            title={model.display_name}
            actions={
              <Badge tone={modelStateTone(model.state)} dot>
                {modelStateLabel(model.state)}
              </Badge>
            }
          >
            <p className="muted">{model.purpose}</p>
            <KeyValue
              rows={[
                ['Algorithm', model.algorithm],
                ['Target', model.target],
                ['Version', model.version],
                ['File', <code key="artifact">{shortArtifactPath(model.artifact_path)}</code>],
                ['Feature schema', model.feature_schema_version ?? 'not applicable'],
                ['Calibration', model.calibration_available ? 'Available' : 'Not available'],
                ['Predictions made', String(model.inference_count)],
                [
                  'Last prediction',
                  model.last_inference_at ? clockTime(model.last_inference_at) : 'never',
                ],
              ]}
            />
            <Notice tone={model.state === 'READY' ? 'success' : 'warning'}>{model.detail}</Notice>
          </Panel>
        ))}
      </div>

      <div className="pipeline-grid">
        <TrafficClassifierPanel
          status={models.find((m) => m.key === 'traffic_classifier')}
          classification={selectedFlow ? classifications[selectedFlow.flow_id] : undefined}
          flow={selectedFlow}
        />
        <CongestionPredictorPanel
          status={models.find((m) => m.key === 'congestion_predictor')}
          prediction={prediction}
          measured={snapshot}
        />
      </div>

      <Panel title="What the classifier produced for each flow" flush>
        <DataTable<ClassificationResult>
          rows={Object.values(classifications)}
          rowKey={(r) => r.flow_id}
          empty={<EmptyState title="No classification has run yet." hint="Start a run to see one." />}
          columns={[
            { key: 'flow', header: 'Flow', cell: (r) => r.flow_id },
            {
              key: 'class',
              header: 'Class',
              cell: (r) => (
                <span className="legend__item" style={{ color: 'var(--ink)' }}>
                  <span
                    className="legend__swatch"
                    style={{ background: CLASS_COLOR[r.predicted_class] }}
                  />
                  {CLASS_LABEL[r.predicted_class]}
                </span>
              ),
            },
            {
              key: 'source',
              header: 'Produced by',
              cell: (r) =>
                r.source === 'MODEL_1'
                  ? 'Model 1'
                  : r.source === 'DETERMINISTIC_RULES'
                    ? 'Rule set'
                    : 'Safe fallback',
            },
            { key: 'decision', header: 'Decision', cell: (r) => humanise(r.decision) },
            {
              key: 'reason',
              header: 'Reason',
              cell: (r) => <span className="faint">{readable(r.reason)}</span>,
            },
            {
              key: 'confidence',
              header: 'Calibrated confidence',
              numeric: true,
              cell: (r) =>
                r.calibrated_confidence === null ? (
                  <span className="faint">not produced</span>
                ) : (
                  `${(r.calibrated_confidence * 100).toFixed(0)}%`
                ),
            },
            {
              key: 'time',
              header: 'Time',
              numeric: true,
              cell: (r) => (r.inference_ms === null ? '—' : `${r.inference_ms.toFixed(3)} ms`),
            },
          ]}
        />
      </Panel>
      <p className="small faint">
        A boosted-tree probability is not automatically a calibrated confidence, and the rule set
        produces no probability at all. Neither is invented to fill the column.
      </p>
    </>
  );
}

// ----------------------------------------------------------------- controller

function ControllerSection() {
  const snapshot = useQoSenseStore((s) => s.snapshot);
  const proposal = useQoSenseStore((s) => s.proposal);
  const inputs = useQoSenseStore((s) => s.evaluationInputs);
  const enforcement = useQoSenseStore((s) => s.lastEnforcement);
  const verification = useQoSenseStore((s) => s.lastVerification);
  const intents = useQoSenseStore((s) => s.intents);
  const topology = useQoSenseStore((s) => s.topology);
  const busy = useQoSenseStore((s) => s.busy);
  const createIntent = useQoSenseStore((s) => s.createIntent);
  const cancelIntent = useQoSenseStore((s) => s.cancelIntent);
  const refreshPolicy = useQoSenseStore((s) => s.refreshPolicy);
  const history = useQoSenseStore((s) => s.policyHistory);

  useEffect(() => {
    void refreshPolicy();
  }, [refreshPolicy]);

  const devices =
    topology?.devices
      .filter((d) => d.device_id !== 'gateway' && d.device_id !== 'internet')
      .map((d) => ({ device_id: d.device_id, label: d.label })) ?? [];

  const installedRates = enforcement?.read_back?.observed_class_rates_mbps ?? {};

  return (
    <>
      <div className="pipeline-grid">
        <Panel title="Usable capacity estimate" hint="Calculated, not learned">
          <KeyValue
            rows={[
              ['Estimate', `${num(snapshot?.usable_capacity_mbps, 2)} Mbps`],
              ['Quality', humanise(snapshot?.capacity_quality ?? 'NO_DATA')],
              ['Measured download', `${num(snapshot?.download_mbps, 2)} Mbps`],
              ['Measured upload', `${num(snapshot?.upload_mbps, 2)} Mbps`],
            ]}
          />
          <p className="small faint">
            Worked out from delivered rate and delay only. The estimator is never told the
            emulated link speed; finding it is its job.
          </p>
        </Panel>

        <IntentPanel
          intents={intents}
          devices={devices}
          busy={busy}
          onCreate={(targetId, duration) =>
            void createIntent({
              targetId,
              intentType: 'PRIORITIZE_INTERACTIVE',
              durationSeconds: duration,
              reason: 'Requested from Under the hood',
            })
          }
          onCancel={(id) => void cancelIntent(id)}
        />
      </div>

      <PriorityDecisionCentre inputs={inputs} proposal={proposal} />

      <div className="pipeline-grid">
        <EnforcementPanel
          enforcement={enforcement}
          proposal={proposal}
          installedRates={installedRates}
        />
        <VerificationPanel verification={verification} />
      </div>

      <Panel title="Policy history" flush>
        <DataTable<PolicyHistoryEntry>
          rows={[...history].reverse()}
          rowKey={(e) => e.proposal.policy_id}
          empty={<EmptyState title="No policy has been proposed yet." />}
          columns={[
            { key: 'policy', header: 'Policy', cell: (e) => e.proposal.policy_id },
            { key: 'profile', header: 'Profile', cell: (e) => profileLabel(e.proposal.profile) },
            {
              key: 'guard',
              header: 'Safety check',
              cell: (e) => (
                <StatusText tone={e.proposal.status === 'ACCEPTED' ? 'success' : 'critical'}>
                  {humanise(e.proposal.status)}
                </StatusText>
              ),
            },
            {
              key: 'enforcement',
              header: 'Applied',
              cell: (e) => (e.enforcement ? humanise(e.enforcement.status) : '—'),
            },
            {
              key: 'verification',
              header: 'Verified',
              cell: (e) => (e.verification ? humanise(e.verification.outcome) : '—'),
            },
            {
              key: 'reasons',
              header: 'Reasons',
              cell: (e) => (
                <span className="faint">
                  {e.proposal.reason_codes.slice(0, 3).map(readable).join(', ')}
                </span>
              ),
            },
          ]}
        />
      </Panel>
    </>
  );
}

// --------------------------------------------------------------------- safety

function SafetySection() {
  const events = useQoSenseStore((s) => s.events);
  const proposal = useQoSenseStore((s) => s.proposal);
  const system = useQoSenseStore((s) => s.system);
  const history = useQoSenseStore((s) => s.policyHistory);

  const rejections = history.filter((entry) => entry.proposal.status === 'REJECTED');
  const rollbacks = events.filter(
    (e) => e.type === 'rollback.started' || e.type === 'rollback.completed',
  );

  return (
    <>
      <div className="pipeline-grid">
        <SafetyGuardPanel proposal={proposal} />

        <Panel title="Watchdog">
          <KeyValue
            rows={[
              ['Last heartbeat', system?.watchdog_last_heartbeat ?? 'never'],
              ['Alerts raised', String(system?.watchdog_alerts ?? 0)],
            ]}
          />
          <p className="small faint">
            The watchdog checks the controller independently. It can only switch to the
            known-safe profile, and it does not rely on the controller reporting its own failure.
          </p>
        </Panel>

        <Panel title="Laboratory agent">
          <KeyValue
            rows={[
              ['Configured', system?.lab_agent.configured ? 'Yes' : 'No'],
              ['Reachable', system?.lab_agent.reachable ? 'Yes' : 'No'],
              [
                'Live enforcement',
                system?.lab_agent.live_enforcement_enabled ? 'Enabled' : 'Disabled',
              ],
            ]}
          />
          {system?.lab_agent.detail && <Notice tone="warning">{system.lab_agent.detail}</Notice>}
        </Panel>
      </div>

      <div className="pipeline-grid">
        <Panel title={`Safety rejections (${rejections.length})`} flush>
          <DataTable<PolicyHistoryEntry>
            rows={[...rejections].reverse()}
            rowKey={(e) => e.proposal.policy_id}
            empty={
              <EmptyState
                title="No proposal has been rejected."
                hint="Every rejection is logged and listed here."
              />
            }
            columns={[
              { key: 'policy', header: 'Policy', cell: (e) => e.proposal.policy_id },
              { key: 'profile', header: 'Profile', cell: (e) => profileLabel(e.proposal.profile) },
              {
                key: 'failed',
                header: 'Failed checks',
                cell: (e) => (
                  <StatusText tone="critical">
                    {e.proposal.safety?.rejection_reasons.map(readable).join(', ')}
                  </StatusText>
                ),
              },
            ]}
          />
        </Panel>

        <Panel title={`Rollbacks (${rollbacks.length})`} flush style={{ maxHeight: 320 }}>
          <EventTimeline
            events={events}
            types={['rollback.started', 'rollback.completed', 'watchdog.alert']}
            emptyHint="A rollback is listed only when the backend starts one."
          />
        </Panel>
      </div>

      <Panel title="Full event trace" flush style={{ maxHeight: 480 }}>
        <EventTimeline events={events} limit={300} />
      </Panel>
    </>
  );
}

// ---------------------------------------------------------------- performance

const DEFINITIONS: [string, string][] = [
  [
    'Round-trip time (RTT)',
    'Time for a probe to reach the far end and come back. It is not one-way latency and not a call-quality score.',
  ],
  [
    'Added delay under load',
    'Round-trip time under load minus the round-trip time on an idle link, both measured by the same probe.',
  ],
  [
    'Jitter',
    'Packet delay variation: a moving average of the difference between consecutive probe round-trip times. The same definition is used everywhere.',
  ],
  ['Packet loss', 'Dropped packets divided by offered packets over the sampling interval.'],
  [
    'Queue depth',
    'Read from the Linux queue in the laboratory; from the simulator queue in simulation, and labelled as such.',
  ],
  [
    "Jain's fairness index",
    'Computed only across comparable flows: the same class with the same entitlement, over bytes delivered in the run.',
  ],
];

function PerformanceSection() {
  const series = useQoSenseStore((s) => s.series);
  const snapshot = useQoSenseStore((s) => s.snapshot);
  const report = useQoSenseStore((s) => s.report);
  const refreshReport = useQoSenseStore((s) => s.refreshReport);

  useEffect(() => {
    void refreshReport();
  }, [refreshReport]);

  return (
    <>
      <div className="pipeline-grid">
        <NetworkHealthPanel snapshot={snapshot} />
        <Panel title="Queue occupancy and packet loss">
          <QueueLossChart series={series} height={200} />
        </Panel>
        <Panel title="Packet arrival spacing">
          <JitterArrivalTimeline
            jitterMs={snapshot?.jitter_ms ?? null}
            rttMs={snapshot?.rtt_ms ?? null}
            height={64}
          />
        </Panel>
        <Panel title="Throughput and capacity estimate">
          <ThroughputChart series={series} height={200} />
        </Panel>
        <Panel title="Round-trip time, added delay and jitter">
          <DelayJitterChart series={series} targetMs={30} height={200} />
        </Panel>
      </div>

      {report && (
        <Panel title="Summary of the current run" flush>
          <SummaryTable summaries={report.summaries} />
        </Panel>
      )}

      <Panel title="How each metric is defined">
        <dl className="def-list">
          {DEFINITIONS.map(([term, definition]) => (
            <div key={term} style={{ display: 'contents' }}>
              <dt>{term}</dt>
              <dd>{definition}</dd>
            </div>
          ))}
        </dl>
      </Panel>
    </>
  );
}
