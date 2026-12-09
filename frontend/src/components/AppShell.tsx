/** Application frame: sidebar, top metric strip and the active page. */

import { type ReactNode, useEffect, useRef } from 'react';

import type { PageId } from '@/store/useQoSenseStore';
import { useQoSenseStore } from '@/store/useQoSenseStore';
import { CLASS_COLOR, congestionColor } from '@/lib/colors';
import { NOT_MEASURED, elapsedLabel, humanise, num } from '@/lib/format';
import { modeInfo } from '@/lib/modes';
import { Badge, DataModeBadge, StatTile } from './primitives';

interface NavEntry {
  id: PageId;
  label: string;
  glyph: string;
}

const NAV: NavEntry[] = [
  { id: 'start', label: 'Start here', glyph: '★' },
  { id: 'overview', label: 'Network Overview', glyph: '◉' },
  { id: 'results', label: 'Results', glyph: '▤' },
  { id: 'experiments', label: 'Run a scenario', glyph: '▶' },
  { id: 'realdata', label: 'Real data run', glyph: '◆' },
];

/** Every internal step, for a reader who wants the engineering detail. */
const DETAIL_NAV: NavEntry[] = [
  { id: 'traffic', label: 'Live Traffic', glyph: '≋' },
  { id: 'intelligence', label: 'AI Models', glyph: '◈' },
  { id: 'controller', label: 'QoS Controller', glyph: '⚙' },
  { id: 'performance', label: 'Performance', glyph: '◳' },
  { id: 'safety', label: 'Safety & Logs', glyph: '⚠' },
  { id: 'settings', label: 'Settings', glyph: '⋯' },
];

function NavButton({
  entry,
  current,
  onSelect,
}: {
  entry: NavEntry;
  current: PageId;
  onSelect: (page: PageId) => void;
}) {
  return (
    <button
      type="button"
      className="sidebar__link"
      aria-current={current === entry.id ? 'page' : undefined}
      onClick={() => onSelect(entry.id)}
    >
      <span className="sidebar__link-icon" aria-hidden="true">
        {entry.glyph}
      </span>
      {entry.label}
    </button>
  );
}

function Sidebar() {
  const page = useQoSenseStore((s) => s.page);
  const setPage = useQoSenseStore((s) => s.setPage);
  const system = useQoSenseStore((s) => s.system);
  const connection = useQoSenseStore((s) => s.connection);

  return (
    <nav className="sidebar" aria-label="Main">
      <div className="sidebar__brand">
        <span className="sidebar__mark" aria-hidden="true">
          Qo
        </span>
        <span>
          <span className="sidebar__title">QoSense</span>
          <br />
          <span className="sidebar__subtitle">Adaptive intent-aware QoS</span>
        </span>
      </div>

      <div className="sidebar__nav">
        {NAV.map((entry) => (
          <NavButton key={entry.id} entry={entry} current={page} onSelect={setPage} />
        ))}
        <div className="sidebar__group">Engineering detail</div>
        {DETAIL_NAV.map((entry) => (
          <NavButton key={entry.id} entry={entry} current={page} onSelect={setPage} />
        ))}
      </div>

      <div className="sidebar__footer">
        <div>Build {system?.build_version ?? '—'}</div>
        <div>
          Event stream:{' '}
          <span
            style={{
              color:
                connection === 'open'
                  ? 'var(--success)'
                  : connection === 'connecting'
                    ? 'var(--warning)'
                    : 'var(--text-faint)',
            }}
          >
            {connection}
          </span>
        </div>
        <dl className="sidebar__glossary">
          <dt>QoS</dt>
          <dd>Quality of Service</dd>
          <dt>RTT</dt>
          <dd>Round-trip time</dd>
          <dt>LightGBM</dt>
          <dd>Light Gradient Boosting Machine</dd>
        </dl>
      </div>
    </nav>
  );
}

const QUALITY_NOTE: Record<string, string> = {
  GOOD: 'Estimate is reliable',
  LOW_CONFIDENCE: 'Still learning the link',
  STALE: 'Estimate is out of date',
  NO_DATA: 'Not measured yet',
};

const CONGESTION_LABEL: Record<string, string> = {
  CLEAR: 'Clear',
  BUILDING: 'Building up',
  CONGESTED: 'Congested',
  BUFFERBLOAT: 'Bufferbloat',
  UNKNOWN: 'Not measured',
};

const RISK_LABEL: Record<string, string> = {
  LOW: 'Low risk',
  ELEVATED: 'Elevated risk',
  HIGH: 'Alarm',
};

function TopMetricStrip() {
  const snapshot = useQoSenseStore((s) => s.snapshot);
  const system = useQoSenseStore((s) => s.system);
  const experiment = useQoSenseStore((s) => s.experiment);
  const capacityQuality = snapshot?.capacity_quality ?? 'NO_DATA';

  const congestion = snapshot?.congestion_state ?? 'UNKNOWN';
  const risk = snapshot?.congestion_prediction ?? 'UNAVAILABLE';
  const mode = experiment?.config.mode;
  const modeAvailability = experiment?.mode_availability;
  const delay = snapshot?.added_delay_ms;

  return (
    <div className="metric-strip">
      <StatTile
        label="Download"
        value={num(snapshot?.download_mbps, 1)}
        unit="Mbps"
        accent={CLASS_COLOR.INTERACTIVE}
        note="Measured now"
        hint="Data actually delivered to the home in the last interval, all devices together."
      />
      <StatTile
        label="Upload"
        value={num(snapshot?.upload_mbps, 1)}
        unit="Mbps"
        accent={CLASS_COLOR.GAMING_LIKE}
        note="Measured now"
        hint="Data actually sent from the home in the last interval, all devices together."
      />
      <StatTile
        label="Link capacity"
        value={num(snapshot?.usable_capacity_mbps, 1)}
        unit="Mbps"
        accent="var(--bronze)"
        hint="QoSense's own estimate of how fast the broadband link really is, worked out from measured delivery and delay. It is never told the true speed."
        note={
          <span
            style={{
              color:
                capacityQuality === 'GOOD'
                  ? 'var(--success)'
                  : capacityQuality === 'NO_DATA'
                    ? 'var(--text-faint)'
                    : 'var(--warning)',
            }}
          >
            {QUALITY_NOTE[capacityQuality] ?? humanise(capacityQuality)}
          </span>
        }
      />
      <StatTile
        label="Congestion now"
        value={CONGESTION_LABEL[congestion] ?? humanise(congestion)}
        accent={congestionColor(congestion)}
        text
        hint="Measured, not predicted: how much longer packets wait than on an idle link."
        note={
          delay !== undefined && delay !== null
            ? `Calls wait +${num(delay, 1)} ms extra`
            : 'No delay measurement yet'
        }
      />
      <StatTile
        label="Congestion forecast"
        value={risk === 'UNAVAILABLE' ? 'Off' : (RISK_LABEL[risk] ?? humanise(risk))}
        accent={risk === 'HIGH' ? 'var(--critical)' : risk === 'ELEVATED' ? 'var(--warning)' : risk === 'LOW' ? 'var(--success)' : 'var(--text-faint)'}
        text
        hint="Model 2 predicts congestion a few seconds ahead. It runs only in Mode 4 on live laboratory data, and only once it has passed its tests."
        note={risk === 'UNAVAILABLE' ? 'Model 2 not active in this run' : 'Model 2, next few seconds'}
      />
      <StatTile
        label="Data"
        value={snapshot?.data_mode ?? experiment?.config.data_mode ?? system?.data_mode ?? '—'}
        accent="var(--bronze)"
        text
        hint="SIMULATION: computed by the simulator. REPLAY: a recorded laboratory run played back. LIVE: measured now on the Linux laboratory."
        note={
          experiment
            ? `${elapsedLabel(experiment.elapsed_seconds)} of ${elapsedLabel(
                experiment.config.duration_seconds,
              )}`
            : 'No run yet'
        }
      />
      <StatTile
        label={modeInfo(mode)?.number ?? 'Mode'}
        value={modeInfo(mode)?.short ?? (mode ? humanise(mode) : NOT_MEASURED)}
        accent={modeAvailability?.degraded ? 'var(--warning)' : 'var(--champagne)'}
        text
        hint={modeInfo(mode)?.blurb}
        note={
          modeAvailability?.degraded ? (
            <span style={{ color: 'var(--warning)' }}>Degraded: models unavailable</span>
          ) : (
            experiment?.config.scenario_name ?? 'No scenario selected'
          )
        }
      />
    </div>
  );
}

/** Pages about the project rather than a run: no live metric strip there. */
const STATIC_PAGES: PageId[] = ['start', 'results'];

export function AppShell({ children }: { children: ReactNode }) {
  const experiment = useQoSenseStore((s) => s.experiment);
  const page = useQoSenseStore((s) => s.page);
  const content = useRef<HTMLElement>(null);

  // Each page opens at its top, not at the previous page's scroll position.
  useEffect(() => {
    if (content.current) content.current.scrollTop = 0;
  }, [page]);

  const connection = useQoSenseStore((s) => s.connection);
  const dropped = useQoSenseStore((s) => s.droppedEvents);
  const dataMode = experiment?.config.data_mode ?? 'SIMULATION';

  return (
    <div className="app-shell">
      <Sidebar />
      <div className="app-main">
        <header
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 'var(--gap)',
            padding: '8px var(--gap-md)',
            borderBottom: '1px solid var(--border)',
            background: 'var(--surface)',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--gap-sm)' }}>
            {experiment ? (
              <DataModeBadge mode={dataMode} />
            ) : (
              <span className="small faint">No run active</span>
            )}
            {experiment && (
              <span className="small faint mono">
                {experiment.config.experiment_id} · seed {experiment.config.seed}
              </span>
            )}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--gap-sm)' }}>
            {dropped > 0 && (
              <Badge tone="warning" title="Events were dropped for this client.">
                {dropped} events dropped
              </Badge>
            )}
            {experiment && connection !== 'open' && (
              <Badge tone={connection === 'connecting' ? 'warning' : 'critical'} dot>
                Stream {connection}
              </Badge>
            )}
            {experiment && (
              <Badge
                tone={
                  experiment.status === 'RUNNING'
                    ? 'success'
                    : experiment.status === 'FAILED'
                      ? 'critical'
                      : 'muted'
                }
                dot
              >
                {humanise(experiment.status)}
              </Badge>
            )}
          </div>
        </header>
        {!STATIC_PAGES.includes(page) && <TopMetricStrip />}
        <main className="app-content" ref={content}>
          {children}
        </main>
      </div>
    </div>
  );
}
