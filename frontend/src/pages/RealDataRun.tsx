/**
 * Real data run: the four public datasets, kept apart from the laboratory's
 * own invented scenarios so it is obvious which runs use real-world data.
 *
 * Every dataset, source, licence and link value on this page comes from
 * `GET /api/v1/results/real-world`, which reads the measured result files.
 * Nothing here is typed in by hand, and no result is shown until the run the
 * visitor starts has produced one.
 */

import { Play } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';

import { api } from '@/api/client';
import type {
  DataMode,
  ExperimentMode,
  LiveResultCell,
  RealWorldSource,
  RealWorldTest,
  ScenarioDefinition,
} from '@/api/types';
import { Badge, Button, EmptyState, Notice, PageHeader, Panel } from '@/components/primitives';
import { MODES } from '@/lib/modes';
import { formatStat, metricInfo } from '@/lib/results';
import { useQoSenseStore } from '@/store/useQoSenseStore';

/** The three figures that say most about how a run went, for a quick read. */
const COMPARED = ['added_delay_p95_ms', 'voice_mos', 'classification_accuracy'] as const;

/**
 * Short column names: the full metric labels are sentences, which would force
 * this compact table to scroll sideways and hide the figures. The full label
 * stays as the column's tooltip.
 */
const SHORT_LABEL: Record<string, string> = {
  added_delay_p95_ms: 'Worst-5% delay',
  voice_mos: 'Voice MOS',
  classification_accuracy: 'Sorted right',
};

/** Modes a visitor can start here: the CAKE baselines need their own setup. */
const RUNNABLE = MODES.filter((m) => !m.liveOnly);

/** One runnable thing a dataset offers. */
interface RunOption {
  key: string;
  label: string;
  scenarioId: string;
  /** Link speeds and delay to apply, when the dataset describes a link. */
  parameters?: Record<string, number>;
  /** How the link reads, for the visitor. */
  linkLabel?: string;
  /** What every mode already measured on this exact run, as published. */
  measured: Partial<Record<ExperimentMode, LiveResultCell>>;
  /** How many LIVE runs each published figure is a median of. */
  repeats: number | null;
}

interface Dataset {
  key: string;
  name: string;
  /** What the laboratory takes from this dataset. */
  takes: string;
  /** How the laboratory uses it. */
  uses: string;
  source: RealWorldSource;
  options: RunOption[];
  adjustments: string[];
}

/** The two kinds, in words a first-time visitor can act on. */
const TAKES = {
  trace: 'Recorded traffic: the packets themselves, with their real sizes and timing.',
  link: 'Measured line speeds and delay from a large public measurement programme.',
};

const USES = {
  fourG: 'The laboratory changes the link speed every 2 seconds, following the recording.',
  apps: 'The laboratory sends packets of exactly the recorded sizes at the recorded moments.',
  link: 'The laboratory emulates a line of that speed and delay, and runs the household on it.',
};

/** Group the measured tests into the four datasets they came from. */
function datasetsFrom(tests: RealWorldTest[], scenarios: ScenarioDefinition[]): Dataset[] {
  const nameOf = (id: string) =>
    scenarios.find((s) => s.scenario_id === id)?.name ?? id.replace(/_/g, ' ');
  const byId = new Map(tests.map((t) => [t.test_id, t]));
  const out: Dataset[] = [];

  const fourG = byId.get('real_4g');
  if (fourG?.trace_source) {
    out.push({
      key: 'real_4g',
      name: 'Real 4G connections',
      takes: TAKES.trace,
      uses: USES.fourG,
      source: fourG.trace_source,
      adjustments: [],
      options: fourG.scenarios.map((s) => ({
        key: s.scenario_id,
        label: nameOf(s.scenario_id),
        scenarioId: s.scenario_id,
        measured: s.modes,
        repeats: fourG.repeats_per_cell,
      })),
    });
  }

  const apps = byId.get('real_apps');
  if (apps?.trace_source) {
    out.push({
      key: 'real_apps',
      name: 'Real application traffic',
      takes: TAKES.trace,
      uses: USES.apps,
      source: apps.trace_source,
      adjustments: [],
      options: apps.scenarios.map((s) => ({
        key: s.scenario_id,
        label: nameOf(s.scenario_id),
        scenarioId: s.scenario_id,
        measured: s.modes,
        repeats: apps.repeats_per_cell,
      })),
    });
  }

  // Both Indian links come from the same measurement programme: one dataset,
  // two lines to choose between.
  const indian = ['india_median', 'india_lower_quartile']
    .map((id) => byId.get(id))
    .filter((t): t is RealWorldTest => Boolean(t?.link_profile));
  if (indian.length > 0) {
    const first = indian[0]!.link_profile!;
    out.push({
      key: 'mlab_india',
      name: 'Indian broadband lines',
      takes: TAKES.link,
      uses: USES.link,
      source: first.source,
      adjustments: indian.flatMap((t) => t.link_profile!.adjustments),
      options: indian.map((t) => ({
        key: t.test_id,
        label: t.link_profile!.label,
        scenarioId: t.scenarios[0]?.scenario_id ?? 'iso_during_call',
        parameters: t.link_profile!.parameters,
        linkLabel: t.link_profile!.label,
        measured: t.scenarios[0]?.modes ?? {},
        repeats: t.repeats_per_cell,
      })),
    });
  }

  const dsl = byId.get('us_dsl_fcc');
  if (dsl?.link_profile) {
    out.push({
      key: 'us_dsl_fcc',
      name: 'A US DSL home',
      takes: TAKES.link,
      uses: USES.link,
      source: dsl.link_profile.source,
      adjustments: [...dsl.link_profile.adjustments, ...(dsl.link_profile.derived ?? [])],
      options: [
        {
          key: dsl.test_id,
          label: dsl.link_profile.label,
          scenarioId: dsl.scenarios[0]?.scenario_id ?? 'iso_during_call',
          parameters: dsl.link_profile.parameters,
          linkLabel: dsl.link_profile.label,
          measured: dsl.scenarios[0]?.modes ?? {},
          repeats: dsl.repeats_per_cell,
        },
      ],
    });
  }

  return out;
}

function LinkNumbers({ parameters }: { parameters: Record<string, number> }) {
  const bits: string[] = [];
  const down = parameters.bottleneck_download_mbps;
  const up = parameters.bottleneck_upload_mbps;
  const rtt = parameters.base_rtt_ms;
  const queue = parameters.queue_limit_packets;
  if (down) bits.push(`${down} Mbps down`);
  if (up) bits.push(`${up} Mbps up`);
  if (rtt) bits.push(`${rtt} ms base round trip`);
  if (queue) bits.push(`${queue}-packet provider buffer`);
  return (
    <span className="small num" style={{ whiteSpace: 'normal' }}>
      {bits.join(', ')}
    </span>
  );
}

function SourceLine({ source }: { source: RealWorldSource }) {
  return (
    <div className="muted small">
      <strong>Source:</strong> {source.dataset}
      {source.period ? `, ${source.period}` : ''}
      {source.authors ? `, ${source.authors}` : ''}
      {source.venue ? `, ${source.venue}` : ''}. Licence: {source.licence}.{' '}
      <a href={source.url} target="_blank" rel="noreferrer">
        {source.doi ? `DOI ${source.doi}` : 'source'}
      </a>
    </div>
  );
}

/** What every mode already measured here, so performance is visible at once. */
function MeasuredTable({ option }: { option: RunOption }) {
  const rows = RUNNABLE.filter((m) => option.measured[m.id]);
  if (rows.length === 0) return null;
  const columns = COMPARED.filter((key) =>
    rows.some((m) => option.measured[m.id]?.metrics[key]?.median !== undefined),
  );
  if (columns.length === 0) return null;

  // The best value per column, so the strongest mode is visible at a glance.
  const best = new Map<string, number>();
  for (const key of columns) {
    const info = metricInfo(key);
    const values = rows
      .map((m) => option.measured[m.id]?.metrics[key]?.median)
      .filter((v): v is number => typeof v === 'number');
    if (values.length > 0 && info.lowerIsBetter !== null) {
      best.set(key, info.lowerIsBetter ? Math.min(...values) : Math.max(...values));
    }
  }

  return (
    <div className="table-wrap">
      <table className="data">
        <thead>
          <tr>
            <th scope="col">Already measured</th>
            {columns.map((key) => (
              <th scope="col" className="num" key={key} title={metricInfo(key).label}>
                {SHORT_LABEL[key] ?? metricInfo(key).label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((m) => (
            <tr key={m.id}>
              <td className="small">
                {m.number}
                <div className="faint">{m.short}</div>
              </td>
              {columns.map((key) => {
                const stat = option.measured[m.id]?.metrics[key];
                const isBest = stat?.median !== undefined && best.get(key) === stat.median;
                return (
                  <td className="num" key={key}>
                    <strong style={isBest ? undefined : { fontWeight: 400 }}>
                      {formatStat(stat?.median, metricInfo(key))}
                    </strong>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function DatasetCard({
  dataset,
  dataSource,
  scenarios,
  onRun,
  modeFor,
  onModeChange,
  busy,
}: {
  dataset: Dataset;
  dataSource: DataMode;
  scenarios: ScenarioDefinition[];
  onRun: (option: RunOption) => void;
  modeFor: (optionKey: string) => ExperimentMode;
  onModeChange: (optionKey: string, mode: ExperimentMode) => void;
  busy: boolean;
}) {
  const needsLab = dataset.options.some(
    (o) => scenarios.find((s) => s.scenario_id === o.scenarioId)?.live_only,
  );
  const blocked = needsLab && dataSource !== 'LIVE';

  return (
    <Panel
      title={dataset.name}
      actions={
        !needsLab ? (
          <Badge tone="muted">Runs in the simulator too</Badge>
        ) : blocked ? (
          <Badge tone="warning">Needs the laboratory</Badge>
        ) : (
          <Badge tone="success">Laboratory connected</Badge>
        )
      }
    >
      <p className="small" style={{ marginTop: 0 }}>
        <strong>What we take from it.</strong> {dataset.takes}
      </p>
      <p className="small">
        <strong>How the laboratory uses it.</strong> {dataset.uses}
      </p>
      <SourceLine source={dataset.source} />

      {dataset.source.caveats.length > 0 && (
        <ul className="muted small" style={{ marginBottom: 0 }}>
          {dataset.source.caveats.map((c) => (
            <li key={c}>{c}</li>
          ))}
        </ul>
      )}
      {dataset.adjustments.length > 0 && (
        <ul className="muted small" style={{ marginBottom: 0 }}>
          {dataset.adjustments.map((a) => (
            <li key={a}>
              <strong>Adjusted:</strong> {a}
            </li>
          ))}
        </ul>
      )}

      {blocked && (
        <Notice tone="info">
          This dataset replays recorded packets, which only the real Ubuntu laboratory can send.
          Choose the LIVE data source above; without a laboratory agent it cannot run.
        </Notice>
      )}

      {dataset.options.map((option) => (
        <div className="run-option" key={option.key}>
          <div className="run-option__head">
            <div>{option.label}</div>
            {option.parameters && <LinkNumbers parameters={option.parameters} />}
          </div>

          <MeasuredTable option={option} />
          {option.repeats !== null && (
            <div className="muted small">
              Medians of {option.repeats} LIVE laboratory runs per mode, as published. Run one
              yourself below to see the same thing happen.
            </div>
          )}

          <div className="run-option__action">
            <label className="field run-option__mode">
              <span className="field__label">Mode to run</span>
              <select
                value={modeFor(option.key)}
                onChange={(e) => onModeChange(option.key, e.target.value as ExperimentMode)}
                disabled={busy || blocked}
              >
                {RUNNABLE.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.label}
                  </option>
                ))}
              </select>
            </label>
            <Button
              variant="primary"
              icon={<Play size={16} strokeWidth={2} aria-hidden="true" />}
              disabled={busy || blocked}
              onClick={() => onRun(option)}
            >
              Run this
            </Button>
          </div>
        </div>
      ))}
    </Panel>
  );
}

export function RealDataRun() {
  const scenarios = useQoSenseStore((s) => s.scenarios);
  const system = useQoSenseStore((s) => s.system);
  const busy = useQoSenseStore((s) => s.busy);
  const actionError = useQoSenseStore((s) => s.actionError);
  const createExperiment = useQoSenseStore((s) => s.createExperiment);
  const startExperiment = useQoSenseStore((s) => s.startExperiment);
  const setPage = useQoSenseStore((s) => s.setPage);

  const [tests, setTests] = useState<RealWorldTest[] | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  // One mode per run option, so two datasets can be set to different modes.
  const [modes, setModes] = useState<Record<string, ExperimentMode>>({});
  const [chosenSource, setDataSource] = useState<DataMode>('LIVE');
  const [seed, setSeed] = useState(42);

  useEffect(() => {
    api.realWorldResults().then(
      (r) => (r.available && r.tests ? setTests(r.tests) : setFailed(r.reason ?? 'No results')),
      (e: Error) => setFailed(e.message),
    );
  }, []);

  // LIVE is offered only when the backend has a laboratory agent.
  const supported: DataMode[] = (system?.supported_data_modes ?? ['SIMULATION']).filter(
    (m) => m !== 'REPLAY',
  );
  const dataSource: DataMode = supported.includes(chosenSource) ? chosenSource : 'SIMULATION';

  const datasets = useMemo(
    () => (tests ? datasetsFrom(tests, scenarios) : []),
    [tests, scenarios],
  );

  const modeFor = (optionKey: string): ExperimentMode => modes[optionKey] ?? 'CLASSIFIER_ONLY';

  const run = async (option: RunOption) => {
    const created = await createExperiment({
      scenario_id: option.scenarioId,
      mode: modeFor(option.key),
      data_mode: dataSource,
      seed,
      parameters: option.parameters ?? {},
    });
    if (!created) return;
    await startExperiment();
    // Same as the Run page: watch the run happen on the Network Overview.
    setPage('overview');
  };

  return (
    <>
      <PageHeader
        title="Real data run"
        description="Four public datasets, kept separate from our own invented scenarios. Pick one and run it yourself: the conditions are real recordings and real measurements, and every result is measured here, in our laboratory."
      />

      <Panel title="How to run one" tour="realdata-how">
        <div className="field-row">
          <label className="field">
            <span className="field__label">Data source</span>
            <select
              value={dataSource}
              onChange={(e) => setDataSource(e.target.value as DataMode)}
              disabled={busy}
            >
              {supported.map((m) => (
                <option key={m} value={m}>
                  {m === 'LIVE' ? 'Live Ubuntu laboratory' : 'Simulation'}
                </option>
              ))}
            </select>
            <span className="field__hint">
              {dataSource === 'LIVE'
                ? 'Real packets through real Linux traffic control. Values are labelled LIVE.'
                : 'The deterministic simulator. Recorded-packet datasets need the laboratory.'}
            </span>
          </label>

          <label className="field">
            <span className="field__label">Seed</span>
            <input
              type="number"
              min={0}
              value={seed}
              disabled={busy}
              onChange={(e) => setSeed(Number(e.target.value))}
            />
            <span className="field__hint">The same seed reproduces the same run.</span>
          </label>
        </div>
        <p className="muted small" style={{ marginBottom: 0 }}>
          Each dataset below lists what every mode already measured on it, so you can see how
          QoSense performs without waiting. Pick a mode beside any dataset to run that same
          comparison yourself: one run is a single sample, while the published figures are
          medians over repeats.
        </p>
      </Panel>

      {actionError && <Notice tone="critical">{actionError}</Notice>}

      {failed && (
        <Notice tone="warning">
          The datasets could not be listed: {failed}. The Run page still offers every scenario and
          link.
        </Notice>
      )}

      {!tests && !failed && <EmptyState title="Loading the datasets…" />}

      <div className="dataset-grid" data-tour="realdata-sets">
        {datasets.map((dataset) => (
          <DatasetCard
            key={dataset.key}
            dataset={dataset}
            dataSource={dataSource}
            scenarios={scenarios}
            onRun={(option) => void run(option)}
            modeFor={modeFor}
            onModeChange={(optionKey, next) =>
              setModes((prev) => ({ ...prev, [optionKey]: next }))
            }
            busy={busy}
          />
        ))}
      </div>
    </>
  );
}
