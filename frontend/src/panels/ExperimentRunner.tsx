/**
 * Set up a run: where the data comes from, which scenario, which mode, and one
 * Start button. Once a run is going it is controlled from the run bar at the
 * top of every page, so this panel only ever sets up the next run.
 *
 * Every control is wired to backend state. Disabled states and errors come
 * from the API's own answers, and a disabled Start button says why.
 */

import { Play } from 'lucide-react';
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
import { Button, EmptyState, Notice, Panel } from '@/components/primitives';
import { MODES } from '@/lib/modes';
import { useQoSenseStore } from '@/store/useQoSenseStore';

const DATA_SOURCES: { id: DataMode; label: string; blurb: string }[] = [
  {
    id: 'SIMULATION',
    label: 'Simulation',
    blurb: 'The built-in simulator. Nothing touches a real network.',
  },
  {
    id: 'REPLAY',
    label: 'Replay',
    blurb: 'Play back a recorded laboratory run exactly as it happened.',
  },
  {
    id: 'LIVE',
    label: 'Live laboratory',
    blurb: 'Real traffic and real Linux traffic control on the connected Ubuntu laboratory.',
  },
];

const SPEEDS = [1, 2, 4, 8];

function describeRecording(r: RecordingSummary): string {
  const when = r.recorded_at ? r.recorded_at.slice(0, 16).replace('T', ' ') : 'unknown time';
  const mode = MODES.find((m) => m.id === r.mode)?.short ?? r.mode ?? 'unknown mode';
  return `${r.scenario_name ?? r.scenario_id ?? 'Unknown scenario'}, ${mode} (${when} UTC, ${Math.round(r.duration_seconds)} s)`;
}

export function ExperimentRunner() {
  const scenarios = useQoSenseStore((s) => s.scenarios);
  const recordings = useQoSenseStore((s) => s.recordings);
  const loadRecordings = useQoSenseStore((s) => s.loadRecordings);
  const system = useQoSenseStore((s) => s.system);
  const busy = useQoSenseStore((s) => s.busy);
  const pending = useQoSenseStore((s) => s.pendingAction);
  const createExperiment = useQoSenseStore((s) => s.createExperiment);
  const startExperiment = useQoSenseStore((s) => s.startExperiment);

  const [scenarioId, setScenarioId] = useState('iso_during_call');
  const [mode, setMode] = useState<ExperimentMode>('CLASSIFIER_ONLY');
  const [seed, setSeed] = useState(42);
  const [overrides, setOverrides] = useState<Record<string, number>>({});
  const [chosenSource, setDataSource] = useState<DataMode>('SIMULATION');
  const [linkProfiles, setLinkProfiles] = useState<LinkProfile[]>([]);
  const [linkProfileId, setLinkProfileId] = useState('');
  const [recordingId, setRecordingId] = useState('');
  const [speed, setSpeed] = useState(2);

  // A source the backend does not support right now is never offered or used:
  // LIVE disappears with the laboratory agent, REPLAY until a recording exists.
  const supported = system?.supported_data_modes ?? ['SIMULATION'];
  const dataSource: DataMode = supported.includes(chosenSource) ? chosenSource : 'SIMULATION';
  const replayable = useMemo(() => recordings.filter((r) => r.complete), [recordings]);
  const recording = replayable.find((r) => r.recording_id === recordingId) ?? replayable[0];
  const replaying = dataSource === 'REPLAY';

  useEffect(() => {
    if (replaying) void loadRecordings();
  }, [replaying, loadRecordings]);

  // Links taken from public measurements (M-Lab India, the FCC's US DSL
  // figures). Optional: if the list cannot be loaded this panel works exactly
  // as it did before.
  useEffect(() => {
    api.linkProfiles().then(setLinkProfiles, () => setLinkProfiles([]));
  }, []);

  const scenario: ScenarioDefinition | undefined = useMemo(
    () => scenarios.find((s) => s.scenario_id === scenarioId),
    [scenarios, scenarioId],
  );

  // Reset parameter overrides to the chosen scenario's declared defaults.
  useEffect(() => {
    if (!scenario) return;
    setLinkProfileId('');
    setOverrides(Object.fromEntries(scenario.parameters.map((p) => [p.name, p.default])));
  }, [scenario]);

  if (scenarios.length === 0) {
    return (
      <Panel title="Set up a run">
        <EmptyState
          title="No scenarios loaded."
          hint="The dashboard could not get the scenario list from the QoSense server."
        />
      </Panel>
    );
  }

  const availability = system?.modes.find((m) => m.mode === mode);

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

  // A scenario with scheduled link changes (a speed drop, a 4G trace) keeps its own link.
  const linkFixed = (scenario?.impairments?.length ?? 0) > 0;
  const linkProfile = linkFixed
    ? undefined
    : linkProfiles.find((l) => l.profile_id === linkProfileId);

  // Choosing a link only sets scenario parameters; the server validates them
  // against the scenario's own bounds like any other parameter.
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

  // The CAKE baselines and the dual-stack scenario exist only on the laboratory link.
  const modeNeedsLab = Boolean(MODES.find((m) => m.id === mode)?.liveOnly);
  const scenarioNeedsLab = Boolean(scenario?.live_only);
  const needsLab = !replaying && (modeNeedsLab || scenarioNeedsLab) && dataSource !== 'LIVE';
  const ipv6Flows = (scenario?.flows ?? []).filter((f) => f.address_family === 'IPv6');

  const blockedReason =
    replaying && !recording
      ? 'No recorded run is available on this server.'
      : needsLab && modeNeedsLab
        ? 'This baseline runs only on the live laboratory. The simulator has no model of CAKE.'
        : needsLab
          ? 'This scenario runs only on the live laboratory. The simulator has no IPv4 or IPv6.'
          : null;

  const start = async () => {
    const next = await createExperiment(request());
    if (next) await startExperiment();
  };

  const sources = DATA_SOURCES.filter((d) => supported.includes(d.id));

  return (
    <Panel title="Set up a run" tour="runner">
      <div className="field">
        <span className="field__label" id="data-source-label">
          Data source
        </span>
        <div className="segmented" role="radiogroup" aria-labelledby="data-source-label">
          {sources.map((d) => (
            <button
              key={d.id}
              type="button"
              role="radio"
              aria-checked={dataSource === d.id}
              className="segmented__item"
              disabled={busy}
              onClick={() => setDataSource(d.id)}
            >
              {d.label}
            </button>
          ))}
        </div>
        <span className="field__hint">{DATA_SOURCES.find((d) => d.id === dataSource)?.blurb}</span>
      </div>

      {replaying ? (
        <>
          <label className="field">
            <span className="field__label">Recorded run</span>
            <select
              value={recording?.recording_id ?? ''}
              onChange={(e) => setRecordingId(e.target.value)}
              disabled={busy}
            >
              {replayable.map((r) => (
                <option key={r.recording_id} value={r.recording_id}>
                  {describeRecording(r)}
                </option>
              ))}
            </select>
            <span className="field__hint">
              The scenario and mode are the recording&apos;s own. Nothing is measured or applied.
            </span>
          </label>
          <label className="field">
            <span className="field__label">Playback speed</span>
            <select
              value={speed}
              onChange={(e) => setSpeed(Number(e.target.value))}
              disabled={busy}
            >
              {SPEEDS.map((s) => (
                <option key={s} value={s}>
                  {s}× speed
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
              disabled={busy}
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
                Over IPv6: {ipv6Flows.map((f) => f.flow_id).join(', ')}. Every other flow uses
                IPv4.
              </span>
            )}
          </label>

          <label className="field">
            <span className="field__label">Network link</span>
            <select
              value={linkProfile ? linkProfileId : ''}
              onChange={(e) => chooseLink(e.target.value)}
              disabled={busy || linkFixed || linkProfiles.length === 0}
            >
              <option value="">Scenario&apos;s own laboratory link</option>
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
                the FCC&apos;s US DSL figures.
              </span>
            )}
          </label>

          <label className="field">
            <span className="field__label">Mode</span>
            <select
              value={mode}
              onChange={(e) => setMode(e.target.value as ExperimentMode)}
              disabled={busy}
            >
              {MODES.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.liveOnly ? `${m.label} (laboratory only)` : m.label}
                </option>
              ))}
            </select>
            <span className="field__hint">{MODES.find((m) => m.id === mode)?.blurb}</span>
          </label>

          {availability?.degraded && <Notice tone="warning">{availability.detail}</Notice>}

          {scenario && (
            <details className="disclosure">
              <summary>Link speed, delay, queue size and seed</summary>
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
                      disabled={busy}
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
                    disabled={busy}
                    onChange={(e) => setSeed(Number(e.target.value))}
                  />
                  <span className="field__hint">The same seed repeats the same run.</span>
                </label>
              </div>
            </details>
          )}
        </>
      )}

      <Button
        variant="primary"
        icon={<Play size={16} strokeWidth={2} aria-hidden="true" />}
        disabled={busy}
        disabledReason={blockedReason}
        pending={pending === 'create' || pending === 'start'}
        pendingLabel="Starting…"
        onClick={() => void start()}
      >
        {replaying ? 'Start replay' : 'Start run'}
      </Button>
    </Panel>
  );
}
