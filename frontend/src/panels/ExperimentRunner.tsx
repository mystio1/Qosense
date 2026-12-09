/**
 * Scenario setup and run controls.
 *
 * Every control is wired to backend state. Pressing start changes what the
 * server is doing; it does not animate a success locally and hope the backend
 * agrees. Disabled states and errors come from the API's own responses.
 */

import { useEffect, useMemo, useState } from 'react';

import { api } from '@/api/client';
import type {
  DataMode,
  ExperimentCreateRequest,
  ExperimentMode,
  LinkProfile,
  RecordingSummary,
  ScenarioDefinition,
} from '@/api/types';
import { Badge, EmptyState, Notice, Panel } from '@/components/primitives';
import { humanise } from '@/lib/format';
import { MODES, modeLabel } from '@/lib/modes';
import { useQoSenseStore } from '@/store/useQoSenseStore';

const DATA_SOURCES: { id: DataMode; label: string; blurb: string }[] = [
  {
    id: 'SIMULATION',
    label: 'Simulation',
    blurb: 'The deterministic simulator. Nothing touches a real network.',
  },
  {
    id: 'LIVE',
    label: 'Live laboratory',
    blurb:
      'Real traffic and real Linux traffic control on the connected Ubuntu laboratory. ' +
      'Offered only while a laboratory agent is connected.',
  },
  {
    id: 'REPLAY',
    label: 'Replay a recorded run',
    blurb:
      'Plays back a recorded laboratory run exactly as it happened. Nothing is measured ' +
      'or applied now.',
  },
];

const SPEEDS = [1, 2, 4, 8];

function describeRecording(r: RecordingSummary): string {
  const when = r.recorded_at ? r.recorded_at.slice(0, 16).replace('T', ' ') : 'unknown time';
  const mode = MODES.find((m) => m.id === r.mode)?.label ?? r.mode ?? 'unknown mode';
  return `${r.scenario_name ?? r.scenario_id ?? 'Unknown scenario'} · ${mode} · ${when} UTC · ${Math.round(r.duration_seconds)} s${r.curated ? ' · curated' : ''}`;
}

export function ExperimentRunner({ compact = false }: { compact?: boolean }) {
  const scenarios = useQoSenseStore((s) => s.scenarios);
  const recordings = useQoSenseStore((s) => s.recordings);
  const loadRecordings = useQoSenseStore((s) => s.loadRecordings);
  const system = useQoSenseStore((s) => s.system);
  const experiment = useQoSenseStore((s) => s.experiment);
  const setPage = useQoSenseStore((s) => s.setPage);
  const busy = useQoSenseStore((s) => s.busy);
  const actionError = useQoSenseStore((s) => s.actionError);
  const clearActionError = useQoSenseStore((s) => s.clearActionError);

  const createExperiment = useQoSenseStore((s) => s.createExperiment);
  const startExperiment = useQoSenseStore((s) => s.startExperiment);
  const pauseExperiment = useQoSenseStore((s) => s.pauseExperiment);
  const resumeExperiment = useQoSenseStore((s) => s.resumeExperiment);
  const stopExperiment = useQoSenseStore((s) => s.stopExperiment);
  const resetExperiment = useQoSenseStore((s) => s.resetExperiment);

  const [scenarioId, setScenarioId] = useState('iso_during_call');
  const [mode, setMode] = useState<ExperimentMode>('TRADITIONAL_ADAPTIVE');
  const [seed, setSeed] = useState(42);
  const [overrides, setOverrides] = useState<Record<string, number>>({});
  const [chosenSource, setDataSource] = useState<DataMode>('SIMULATION');
  const [recordingId, setRecordingId] = useState('');
  const [speed, setSpeed] = useState(1);
  const [linkProfiles, setLinkProfiles] = useState<LinkProfile[]>([]);
  const [linkProfileId, setLinkProfileId] = useState('');

  // Links taken from public measurements (M-Lab India, FCC US DSL). Optional:
  // if the list cannot be loaded the Run page works exactly as before.
  useEffect(() => {
    api.linkProfiles().then(setLinkProfiles, () => setLinkProfiles([]));
  }, []);

  // A source the backend does not currently support is never offered or used:
  // LIVE disappears when the laboratory agent does, REPLAY until a recording exists.
  const supported = system?.supported_data_modes ?? ['SIMULATION'];
  const dataSource: DataMode = supported.includes(chosenSource) ? chosenSource : 'SIMULATION';
  const replayable = useMemo(() => recordings.filter((r) => r.complete), [recordings]);
  const recording = replayable.find((r) => r.recording_id === recordingId) ?? replayable[0];
  const replaying = dataSource === 'REPLAY';

  useEffect(() => {
    if (replaying) void loadRecordings();
  }, [replaying, loadRecordings]);

  const scenario: ScenarioDefinition | undefined = useMemo(
    () => scenarios.find((s) => s.scenario_id === scenarioId),
    [scenarios, scenarioId],
  );

  // A scenario with scheduled link changes (a speed drop, a 4G trace) keeps its own link.
  const linkFixed = (scenario?.impairments?.length ?? 0) > 0;
  const linkProfile = linkFixed
    ? undefined
    : linkProfiles.find((l) => l.profile_id === linkProfileId);

  const chooseLink = (profileId: string) => {
    setLinkProfileId(profileId);
    if (!scenario) return;
    const profile = linkProfiles.find((l) => l.profile_id === profileId);
    const names = new Set(scenario.parameters.map((p) => p.name));
    setOverrides({
      ...Object.fromEntries(scenario.parameters.map((p) => [p.name, p.default])),
      ...Object.fromEntries(
        Object.entries(profile?.parameters ?? {}).filter(([name]) => names.has(name)),
      ),
    });
  };

  // Reset parameter overrides to the chosen scenario's declared defaults.
  useEffect(() => {
    if (!scenario) return;
    setLinkProfileId('');
    setOverrides(
      Object.fromEntries(scenario.parameters.map((p) => [p.name, p.default])),
    );
  }, [scenario]);

  const availability = system?.modes.find((m) => m.mode === mode);
  const status = experiment?.status;
  const running = status === 'RUNNING';
  const paused = status === 'PAUSED';
  const finished = status === 'COMPLETED' || status === 'STOPPED';
  const created = status === 'CREATED';
  const active = experiment !== null && !finished;
  const shownSource: DataMode = active ? experiment.config.data_mode : dataSource;

  const request = (): ExperimentCreateRequest =>
    replaying && recording
      ? {
          scenario_id: recording.scenario_id ?? scenarioId,
          mode: recording.mode ?? mode,
          data_mode: 'REPLAY',
          recording_id: recording.recording_id,
          replay_speed: speed,
        }
      : { scenario_id: scenarioId, mode, data_mode: dataSource, seed, parameters: overrides };

  // The CAKE baselines and the dual-stack scenario exist only on the laboratory link.
  const modeNeedsLab = Boolean(MODES.find((m) => m.id === mode)?.liveOnly);
  const scenarioNeedsLab = Boolean(scenario?.live_only);
  const needsLab = !replaying && (modeNeedsLab || scenarioNeedsLab) && dataSource !== 'LIVE';
  const ipv6Flows = (scenario?.flows ?? []).filter((f) => f.address_family === 'IPv6');
  const canCreate = (!replaying || recording !== undefined) && !needsLab;
  const create = () => createExperiment(request());

  const configureAndStart = async () => {
    const next = await createExperiment(request());
    if (!next) return;
    await startExperiment();
    // The run is watched on the overview; jump there unless already on it.
    if (!compact) setPage('overview');
  };

  if (scenarios.length === 0) {
    return (
      <Panel title="Start experiment">
        <EmptyState
          title="No scenarios loaded."
          hint="The dashboard could not reach the QoSense API."
        />
      </Panel>
    );
  }

  return (
    <Panel
      title="Experiment"
      actions={
        experiment ? (
          <Badge tone={running ? 'success' : finished ? 'muted' : 'warning'} dot>
            {humanise(status ?? 'none')}
          </Badge>
        ) : (
          <Badge tone="muted">Not created</Badge>
        )
      }
    >
      {actionError && (
        <Notice tone="critical">
          {actionError}{' '}
          <button
            type="button"
            className="btn"
            style={{ marginLeft: 8, padding: '2px 8px' }}
            onClick={clearActionError}
          >
            Dismiss
          </button>
        </Notice>
      )}

      {active ? (
        // While a run is going, show what is actually running, not the next run's settings.
        <dl className="run-summary">
          <dt>Now running</dt>
          <dd>{experiment.config.scenario_name ?? experiment.config.scenario_id}</dd>
          <dt>Mode</dt>
          <dd>{modeLabel(experiment.config.mode)}</dd>
          <dt>Data</dt>
          <dd>
            {DATA_SOURCES.find((d) => d.id === experiment.config.data_mode)?.label ??
              experiment.config.data_mode}
          </dd>
        </dl>
      ) : (
      <>
      <label className="field">
        <span className="field__label">Data source</span>
        <select
          value={dataSource}
          onChange={(e) => setDataSource(e.target.value as DataMode)}
          disabled={busy || running}
        >
          {DATA_SOURCES.filter((d) => supported.includes(d.id)).map((d) => (
            <option key={d.id} value={d.id}>
              {d.label}
            </option>
          ))}
        </select>
        <span className="field__hint">{DATA_SOURCES.find((d) => d.id === dataSource)?.blurb}</span>
      </label>

      {replaying ? (
        <>
          <label className="field">
            <span className="field__label">Recorded run</span>
            <select
              value={recording?.recording_id ?? ''}
              onChange={(e) => setRecordingId(e.target.value)}
              disabled={busy || running}
            >
              {replayable.map((r) => (
                <option key={r.recording_id} value={r.recording_id}>
                  {describeRecording(r)}
                </option>
              ))}
            </select>
            <span className="field__hint">
              Recorded from experiment {recording?.source_experiment_id ?? '—'} on the Linux
              laboratory. Scenario and mode are the recording&apos;s own.
            </span>
          </label>
          <label className="field">
            <span className="field__label">Playback speed</span>
            <select
              value={speed}
              onChange={(e) => setSpeed(Number(e.target.value))}
              disabled={busy || running}
            >
              {SPEEDS.map((s) => (
                <option key={s} value={s}>
                  {s}×
                </option>
              ))}
            </select>
          </label>
        </>
      ) : (
      <>
      <label className="field">
        <span className="field__label">Scenario</span>
        <select
          value={scenarioId}
          onChange={(e) => setScenarioId(e.target.value)}
          disabled={busy || running}
        >
          {scenarios.map((s) => (
            <option key={s.scenario_id} value={s.scenario_id}>
              {s.live_only ? `${s.name} (laboratory only)` : s.name}
            </option>
          ))}
        </select>
        {scenario && <span className="field__hint">{scenario.summary}</span>}
        {ipv6Flows.length > 0 && (
          <span className="field__hint">
            Over IPv6: {ipv6Flows.map((f) => f.flow_id).join(', ')}. Every other flow uses IPv4.
          </span>
        )}
      </label>

      <label className="field">
        <span className="field__label">Comparison mode</span>
        <select
          value={mode}
          onChange={(e) => setMode(e.target.value as ExperimentMode)}
          disabled={busy || running}
        >
          {MODES.map((m) => (
            <option key={m.id} value={m.id}>
              {m.liveOnly ? `${m.label} (laboratory only)` : m.label}
            </option>
          ))}
        </select>
        <span className="field__hint">{MODES.find((m) => m.id === mode)?.blurb}</span>
      </label>

      <label className="field">
        <span className="field__label">Network link</span>
        <select
          value={linkProfile ? linkProfileId : ''}
          onChange={(e) => chooseLink(e.target.value)}
          disabled={busy || running || linkFixed || linkProfiles.length === 0}
        >
          <option value="">Scenario's own laboratory link</option>
          {linkProfiles.map((l) => (
            <option key={l.profile_id} value={l.profile_id}>
              {l.label}
            </option>
          ))}
        </select>
        {linkFixed ? (
          <span className="field__hint">
            This scenario changes its link on a schedule, so it keeps its own link.
          </span>
        ) : linkProfile ? (
          <span className="field__hint">
            {linkProfile.parameters.bottleneck_download_mbps} Mbps down,{' '}
            {linkProfile.parameters.bottleneck_upload_mbps} Mbps up,{' '}
            {linkProfile.parameters.base_rtt_ms} ms base round trip
            {linkProfile.parameters.queue_limit_packets
              ? `, ${linkProfile.parameters.queue_limit_packets}-packet provider buffer`
              : ''}
            . Source: {linkProfile.dataset}, {linkProfile.period}.
            {linkProfile.adjustments.length > 0 && ` ${linkProfile.adjustments.join(' ')}`}
          </span>
        ) : (
          <span className="field__hint">
            Or run on a link taken from public measurements: M-Lab speed tests from India or
            the FCC's US DSL figures.
          </span>
        )}
      </label>

      {needsLab && modeNeedsLab && (
        <Notice tone="info">
          This baseline runs only on the laboratory link: choose the LIVE data source. The
          simulator has no model of CAKE, so a simulated run would only be the fixed FQ-CoDel
          baseline under another name.
        </Notice>
      )}
      {needsLab && !modeNeedsLab && scenarioNeedsLab && (
        <Notice tone="info">
          This scenario runs only on the laboratory link: choose the LIVE data source. The
          simulator has no IPv4 or IPv6, so a simulated run would only be the disc-image
          scenario under another name.
        </Notice>
      )}

      {availability?.degraded && (
        <Notice tone="warning">{availability.detail}</Notice>
      )}

      {!compact && scenario && (
        <details className="disclosure">
          <summary>Advanced settings: link speed, base delay, queue size, seed</summary>
          <div className="field-row">
            {scenario.parameters.map((parameter) => (
              <label className="field" key={parameter.name}>
                <span className="field__label">
                  {parameter.label} ({parameter.unit})
                </span>
                <input
                  type="number"
                  min={parameter.minimum}
                  max={parameter.maximum}
                  step={(parameter.maximum - parameter.minimum) / 100 > 1 ? 1 : 0.5}
                  value={overrides[parameter.name] ?? parameter.default}
                  disabled={busy || running}
                  onChange={(e) =>
                    setOverrides((prev) => ({
                      ...prev,
                      [parameter.name]: Number(e.target.value),
                    }))
                  }
                />
                <span className="field__hint">
                  {parameter.minimum} to {parameter.maximum} {parameter.unit}
                </span>
              </label>
            ))}
            <label className="field">
              <span className="field__label">Seed</span>
              <input
                type="number"
                min={0}
                value={seed}
                disabled={busy || running}
                onChange={(e) => setSeed(Number(e.target.value))}
              />
              <span className="field__hint">The same seed reproduces the same run.</span>
            </label>
          </div>
        </details>
      )}
      </>
      )}
      </>
      )}

      <div className="btn-row">
        {!experiment || finished ? (
          <>
            <button
              type="button"
              className="btn btn--primary"
              disabled={busy || !canCreate}
              onClick={configureAndStart}
            >
              {busy ? 'Working…' : replaying ? '▶ Start replay' : '▶ Start'}
            </button>
            <button type="button" className="btn" disabled={busy || !canCreate} onClick={create}>
              Set up only
            </button>
          </>
        ) : (
          <>
            {created && (
              <button
                type="button"
                className="btn btn--primary"
                disabled={busy}
                onClick={startExperiment}
              >
                Start
              </button>
            )}
            {running && (
              <button type="button" className="btn" disabled={busy} onClick={pauseExperiment}>
                Pause
              </button>
            )}
            {paused && (
              <button
                type="button"
                className="btn btn--primary"
                disabled={busy}
                onClick={resumeExperiment}
              >
                Resume
              </button>
            )}
            <button
              type="button"
              className="btn btn--danger"
              disabled={busy}
              onClick={stopExperiment}
            >
              Stop safely
            </button>
          </>
        )}
        {experiment && (
          <button type="button" className="btn" disabled={busy} onClick={resetExperiment}>
            Reset to baseline
          </button>
        )}
      </div>

      {experiment && experiment.notes.length > 0 && (
        <Notice tone="warning">
          {experiment.notes.map((note) => (
            <div key={note}>{note}</div>
          ))}
        </Notice>
      )}

      <p className="small faint" style={{ margin: 0 }}>
        {shownSource === 'REPLAY'
          ? 'A replay shows a recorded laboratory run. It measures nothing and applies nothing; every value is labelled REPLAY.'
          : shownSource === 'LIVE'
            ? 'Real traffic on the isolated Ubuntu laboratory with an emulated broadband link. Stopping removes the shaping and verifies it. Values are labelled LIVE.'
            : 'Laboratory emulation. Stopping removes any shaping and returns the emulated link to its baseline. All values are labelled SIMULATION.'}
      </p>
    </Panel>
  );
}
