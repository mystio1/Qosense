/**
 * Run: set up a run, then watch it on the same page.
 *
 * Before a run, the right column is the setup form. During a run it explains
 * what is happening now, with the key numbers and the event log; the run is
 * paused or stopped from the run bar at the top. After a run, it says what to
 * look at next. The page never jumps somewhere else on its own.
 */

import { useMemo } from 'react';
import { useShallow } from 'zustand/react/shallow';

import type { FlowState, MetricsSnapshot } from '@/api/types';
import { Captions } from '@/components/Captions';
import { DelayJitterChart, ThroughputChart } from '@/components/charts';
import { DecisionStory } from '@/components/DecisionStory';
import { EventTimeline } from '@/components/EventTimeline';
import { NextStep } from '@/components/NextStep';
import {
  Button,
  DataModeBadge,
  DataTable,
  PageHeader,
  Panel,
  StatTile,
  StatusText,
} from '@/components/primitives';
import { CLASS_LABEL } from '@/lib/colors';
import { humanise, num } from '@/lib/format';
import { ExperimentRunner } from '@/panels/ExperimentRunner';
import { NetworkTopology3D } from '@/scene/NetworkTopology3D';
import { selectFlowList, useQoSenseStore } from '@/store/useQoSenseStore';

/** How long a scene cue stays visible after the event that caused it. */
const CUE_LIFETIME_MS = 1600;

const CONGESTION_LABEL: Record<string, string> = {
  CLEAR: 'Clear',
  BUILDING: 'Building up',
  CONGESTED: 'Congested',
  BUFFERBLOAT: 'Bufferbloat',
  UNKNOWN: '—',
};

const RISK_LABEL: Record<string, string> = {
  LOW: 'Low risk',
  ELEVATED: 'Elevated risk',
  HIGH: 'Alarm',
  UNAVAILABLE: 'Unavailable',
};

const CAPACITY_NOTE: Record<string, string> = {
  GOOD: 'Estimate is reliable',
  LOW_CONFIDENCE: 'Still learning the link',
  STALE: 'Estimate is out of date',
  NO_DATA: 'Not measured yet',
};

function KeyNumbers({ snapshot }: { snapshot: MetricsSnapshot | null }) {
  const congestion = snapshot?.congestion_state ?? 'UNKNOWN';
  const risk = snapshot?.congestion_prediction ?? 'UNAVAILABLE';
  const congested = congestion === 'CONGESTED' || congestion === 'BUFFERBLOAT';
  return (
    <Panel title="Key numbers" hint="Measured this interval" tour="key-numbers">
      <div className="key-numbers">
        <StatTile label="Download" value={num(snapshot?.download_mbps, 1)} unit="Mbps" />
        <StatTile label="Upload" value={num(snapshot?.upload_mbps, 1)} unit="Mbps" />
        <StatTile
          label="Link capacity"
          value={num(snapshot?.usable_capacity_mbps, 1)}
          unit="Mbps"
          note={CAPACITY_NOTE[snapshot?.capacity_quality ?? 'NO_DATA']}
          hint="QoSense's own estimate of how fast the link really is. It is never told the true speed."
        />
        <StatTile
          label="Extra delay"
          value={num(snapshot?.added_delay_ms, 1)}
          unit="ms"
          note="Over an idle link"
          hint="Round-trip time under load minus the idle round-trip time, from the same probe."
        />
        <StatTile label="Jitter" value={num(snapshot?.jitter_ms, 1)} unit="ms" />
        <StatTile label="Packet loss" value={num(snapshot?.packet_loss_percent, 2)} unit="%" />
        <StatTile
          label="Congestion now"
          value={CONGESTION_LABEL[congestion] ?? humanise(congestion)}
          text
          accent={congested ? 'var(--critical)' : congestion === 'BUILDING' ? 'var(--warning)' : undefined}
          note="Measured, not predicted"
        />
        <StatTile
          label="Congestion forecast"
          value={RISK_LABEL[risk] ?? humanise(risk)}
          text
          accent={risk === 'HIGH' ? 'var(--critical)' : risk === 'ELEVATED' ? 'var(--warning)' : undefined}
          note={risk === 'UNAVAILABLE' ? 'Model 2 runs only in Mode 4' : 'Model 2, next few seconds'}
        />
      </div>
    </Panel>
  );
}

function DeviceDetail({ deviceId, flows }: { deviceId: string; flows: FlowState[] }) {
  const classifications = useQoSenseStore((s) => s.classifications);
  return (
    <DataTable<FlowState>
      rows={flows.filter((f) => f.device_id === deviceId)}
      rowKey={(f) => f.flow_id}
      empty={<p className="faint">This device has no active flow right now.</p>}
      columns={[
        { key: 'flow', header: 'Flow', cell: (f) => f.flow_id },
        { key: 'dir', header: 'Direction', cell: (f) => (f.direction === 'DOWNLOAD' ? 'Download' : 'Upload') },
        { key: 'class', header: 'Class', cell: (f) => CLASS_LABEL[f.traffic_class] },
        {
          key: 'why',
          header: 'Why',
          cell: (f) => (
            <span className="faint">{classifications[f.flow_id]?.reason ?? 'not classified yet'}</span>
          ),
        },
        { key: 'mbps', header: 'Mbps', numeric: true, cell: (f) => ((f.bytes_per_second * 8) / 1e6).toFixed(2) },
        { key: 'delay', header: 'Flow delay', numeric: true, cell: (f) => `${f.flow_rtt_ms?.toFixed(1) ?? '—'} ms` },
        { key: 'served', header: 'Served', numeric: true, cell: (f) => `${(f.served_fraction * 100).toFixed(0)}%` },
      ]}
    />
  );
}

export function Run() {
  const experiment = useQoSenseStore((s) => s.experiment);
  const topology = useQoSenseStore((s) => s.topology);
  const flows = useQoSenseStore(useShallow(selectFlowList));
  const snapshot = useQoSenseStore((s) => s.snapshot);
  const series = useQoSenseStore((s) => s.series);
  const events = useQoSenseStore((s) => s.events);
  const cues = useQoSenseStore((s) => s.cues);
  const enforcement = useQoSenseStore((s) => s.lastEnforcement);
  const selectedDeviceId = useQoSenseStore((s) => s.selectedDeviceId);
  const selectDevice = useQoSenseStore((s) => s.selectDevice);
  const prefer2D = useQoSenseStore((s) => s.prefer2D);
  const setPrefer2D = useQoSenseStore((s) => s.setPrefer2D);
  const reportWebglFailure = useQoSenseStore((s) => s.reportWebglFailure);

  const now = Date.now();
  const recentCues = cues.filter((cue) => now - cue.at < CUE_LIFETIME_MS);
  const highlightedFlowIds = useMemo(
    () =>
      new Set(
        recentCues
          .filter((cue) => cue.kind === 'classified' && cue.flowId)
          .map((cue) => cue.flowId as string),
      ),
    [recentCues],
  );
  const policyPulse = recentCues.some((cue) => cue.kind === 'policy');
  const shapingActive = Boolean(
    enforcement?.read_back && Object.keys(enforcement.read_back.observed_class_rates_mbps).length,
  );

  const status = experiment?.status;
  const finished = status === 'COMPLETED' || status === 'STOPPED' || status === 'FAILED';
  const active = experiment !== null && !finished;
  const selectedDevice = topology?.devices.find((d) => d.device_id === selectedDeviceId);

  return (
    <>
      <PageHeader
        title={experiment ? (experiment.config.scenario_name ?? 'Run') : 'Run a scenario'}
        description={
          experiment
            ? undefined
            : 'Choose where the data comes from, a scenario and a mode, then start. You watch the run on this page.'
        }
        actions={experiment ? <DataModeBadge mode={experiment.config.data_mode} /> : undefined}
      />

      <div className="run-layout">
        <div className="run-main">
          <Panel
            title="Home network"
            className="map-frame"
            tour="map"
            flush
            actions={
              experiment && (
                <>
                  <StatusText tone={shapingActive ? 'success' : 'muted'}>
                    {shapingActive ? 'Shaping installed' : 'No shaping'}
                  </StatusText>
                  <Button size="sm" aria-pressed={prefer2D} onClick={() => setPrefer2D(!prefer2D)}>
                    {prefer2D ? 'Show 3D map' : 'Show 2D map'}
                  </Button>
                </>
              )
            }
          >
            {experiment ? (
              <NetworkTopology3D
                topology={topology}
                flows={flows}
                snapshot={snapshot}
                shapingActive={shapingActive}
                highlightedFlowIds={highlightedFlowIds}
                policyPulse={policyPulse}
                selectedDeviceId={selectedDeviceId}
                onSelectDevice={selectDevice}
                prefer2D={prefer2D}
                onWebglFailure={reportWebglFailure}
              />
            ) : (
              <div className="scene-empty">
                <p>
                  Start a run to see each device in the home, its traffic, and where QoSense
                  shapes it.
                </p>
              </div>
            )}
          </Panel>

          {selectedDeviceId && (
            <Panel
              title={`Selected device: ${selectedDevice?.label ?? selectedDeviceId}`}
              flush
              actions={
                <Button size="sm" variant="ghost" onClick={() => selectDevice(null)}>
                  Clear selection
                </Button>
              }
            >
              <DeviceDetail deviceId={selectedDeviceId} flows={flows} />
            </Panel>
          )}

          {experiment && (
            <div className="grid grid--2" data-tour="charts">
              <Panel title="Throughput" hint="Delivered rate">
                <ThroughputChart series={series} height={180} />
              </Panel>
              <Panel title="Latency and jitter" hint="Probe measurements">
                <DelayJitterChart series={series} targetMs={30} height={180} />
              </Panel>
            </div>
          )}
        </div>

        <aside className="run-side" aria-label={active ? 'What is happening now' : 'Set up a run'}>
          {active ? (
            <>
              <Panel title="What is happening now" tour="now">
                <Captions />
                <DecisionStory flows={flows} />
              </Panel>
              <KeyNumbers snapshot={snapshot} />
              <Panel title="Recent events" flush style={{ maxHeight: 360 }}>
                <EventTimeline events={events} limit={40} />
              </Panel>
            </>
          ) : (
            <>
              <NextStep />
              {finished && <KeyNumbers snapshot={snapshot} />}
              <ExperimentRunner />
            </>
          )}
        </aside>
      </div>
    </>
  );
}
