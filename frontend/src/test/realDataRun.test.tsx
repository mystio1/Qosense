/**
 * The "Real data run" page: the four public datasets, kept apart from the
 * laboratory's own scenarios, each naming its source and running on one click.
 */
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/api/client';
import type {
  ExperimentCreateRequest,
  RealWorldResults,
  ScenarioDefinition,
  SystemStatus,
} from '@/api/types';
import { RealDataRun } from '@/pages/RealDataRun';
import { useQoSenseStore } from '@/store/useQoSenseStore';

const source = (dataset: string) => ({
  dataset,
  licence: 'CC BY 4.0',
  url: 'https://example.org/dataset',
  caveats: [`A stated limit of ${dataset}.`],
});

const stat = (median: number) => ({ runs: 3, median, min: median, max: median });

/** One scenario with every mode measured, as the results endpoint returns it. */
const scenarioRows = (id: string) => [
  {
    scenario_id: id,
    modes: {
      NO_QOS: { valid_runs: 3, recording_id: null, metrics: { added_delay_p95_ms: stat(380.2), voice_mos: stat(2.99) } },
      FIXED_SHAPING: { valid_runs: 3, recording_id: null, metrics: { added_delay_p95_ms: stat(11.9), voice_mos: stat(4.4) } },
      TRADITIONAL_ADAPTIVE: {
        valid_runs: 3,
        recording_id: null,
        metrics: { added_delay_p95_ms: stat(10.4), voice_mos: stat(4.4), classification_accuracy: stat(0.77) },
      },
      CLASSIFIER_ONLY: {
        valid_runs: 3,
        recording_id: null,
        metrics: { added_delay_p95_ms: stat(13), voice_mos: stat(4.4), classification_accuracy: stat(0.969) },
      },
    },
  },
];

const RESULTS = {
  available: true,
  tests: [
    {
      test_id: 'real_4g',
      data_mode: 'LIVE',
      generated_at: null,
      repeats_per_cell: 3,
      total_runs: 24,
      link_profile: null,
      trace_source: source('Beyond Throughput: a 4G LTE Dataset'),
      scenarios: [...scenarioRows('real_4g_steady'), ...scenarioRows('real_4g_variable')],
    },
    {
      test_id: 'real_apps',
      data_mode: 'LIVE',
      generated_at: null,
      repeats_per_cell: 3,
      total_runs: 12,
      link_profile: null,
      trace_source: source('Encrypted VPN traffic dataset'),
      scenarios: scenarioRows('real_app_traffic'),
    },
    {
      test_id: 'india_median',
      data_mode: 'LIVE',
      generated_at: null,
      repeats_per_cell: 3,
      total_runs: 12,
      link_profile: {
        label: 'Typical Indian connection (M-Lab median, Oct 2026)',
        parameters: { bottleneck_download_mbps: 30.2, bottleneck_upload_mbps: 8.2, base_rtt_ms: 26.6 },
        adjustments: [],
        source: source('Measurement Lab (M-Lab) NDT monthly statistics'),
      },
      trace_source: null,
      scenarios: scenarioRows('iso_during_call'),
    },
    {
      test_id: 'india_lower_quartile',
      data_mode: 'LIVE',
      generated_at: null,
      repeats_per_cell: 3,
      total_runs: 12,
      link_profile: {
        label: 'Slower Indian connection (M-Lab lower quarter, Oct 2026)',
        parameters: { bottleneck_download_mbps: 8.3, bottleneck_upload_mbps: 2, base_rtt_ms: 45.2 },
        adjustments: ['Upload raised from 0.63 to 2.0 Mbps.'],
        source: source('Measurement Lab (M-Lab) NDT monthly statistics'),
      },
      trace_source: null,
      scenarios: scenarioRows('iso_during_call'),
    },
    {
      test_id: 'us_dsl_fcc',
      data_mode: 'LIVE',
      generated_at: null,
      repeats_per_cell: 3,
      total_runs: 12,
      link_profile: {
        label: 'US DSL home (FCC Measuring Broadband America, 2022)',
        parameters: {
          bottleneck_download_mbps: 30.6,
          bottleneck_upload_mbps: 9.5,
          base_rtt_ms: 25.5,
          queue_limit_packets: 198,
        },
        adjustments: [],
        derived: ['Provider buffer: 198 packets of 1500 bytes.'],
        source: source('FCC Measuring Broadband America'),
      },
      trace_source: null,
      scenarios: scenarioRows('iso_during_call'),
    },
  ],
} as unknown as RealWorldResults;

const scenario = (id: string, name: string, liveOnly: boolean) =>
  ({
    scenario_id: id,
    name,
    summary: '',
    parameters: [],
    live_only: liveOnly,
  }) as unknown as ScenarioDefinition;

function setUp(
  modes: ('SIMULATION' | 'LIVE')[],
  createExperiment = vi.fn(async (_request: ExperimentCreateRequest) => null),
) {
  vi.spyOn(api, 'realWorldResults').mockResolvedValue(RESULTS);
  useQoSenseStore.setState({
    system: { supported_data_modes: modes, modes: [] } as unknown as SystemStatus,
    scenarios: [
      scenario('iso_during_call', 'Disc image download during a work call', false),
      scenario('real_4g_steady', 'Real 4G link, steady (Irish operator A, 2017)', true),
      scenario('real_4g_variable', 'Real 4G link, fluctuating (Irish operator B, 2018)', true),
      scenario('real_app_traffic', 'Real application traffic during a disc-image download', true),
    ],
    busy: false,
    actionError: null,
    page: 'realdata',
    createExperiment: createExperiment as never,
    startExperiment: (async () => {}) as never,
  });
  return createExperiment;
}

const card = async (title: RegExp) => {
  const heading = await screen.findByRole('heading', { name: title, level: 2 });
  return heading.closest('section') as HTMLElement;
};

describe('Real data run page', () => {
  afterEach(() => vi.restoreAllMocks());

  it('shows all four datasets, each with its source and licence', async () => {
    setUp(['SIMULATION', 'LIVE']);
    render(<RealDataRun />);

    for (const name of [
      /Real 4G connections/i,
      /Real application traffic/i,
      /Indian broadband lines/i,
      /A US DSL home/i,
    ]) {
      expect(await card(name)).toBeTruthy();
    }

    // Each names where its data came from, rather than presenting it as ours.
    const dsl = await card(/A US DSL home/i);
    // Named in the source line (and again on the run option itself).
    expect(within(dsl).getAllByText(/FCC Measuring Broadband America/).length).toBeGreaterThan(0);
    expect(within(dsl).getByText(/CC BY 4.0/)).toBeInTheDocument();
    // The measured link values are shown, not invented ones.
    expect(within(dsl).getByText(/30\.6 Mbps down/)).toBeInTheDocument();
    expect(within(dsl).getByText(/198-packet provider buffer/)).toBeInTheDocument();
    // A stated adjustment is shown as an adjustment.
    const india = await card(/Indian broadband lines/i);
    expect(within(india).getByText(/Upload raised from 0.63 to 2.0 Mbps/)).toBeInTheDocument();
  });

  it('blocks the recorded-packet datasets until the laboratory is the data source', async () => {
    setUp(['SIMULATION']);
    render(<RealDataRun />);

    const fourG = await card(/Real 4G connections/i);
    expect(within(fourG).getByText(/Needs the laboratory/i)).toBeInTheDocument();
    for (const button of within(fourG).getAllByRole('button', { name: /Run this/ })) {
      expect(button).toBeDisabled();
    }

    // A link profile is only scenario settings, so it runs in the simulator.
    const india = await card(/Indian broadband lines/i);
    expect(within(india).getByText(/Runs in the simulator too/i)).toBeInTheDocument();
    for (const button of within(india).getAllByRole('button', { name: /Run this/ })) {
      expect(button).toBeEnabled();
    }
  });

  it('shows what every mode already measured on each dataset', async () => {
    setUp(['SIMULATION', 'LIVE']);
    render(<RealDataRun />);

    const apps = await card(/Real application traffic/i);
    const table = within(apps).getByRole('table');
    // Every mode a visitor can run is listed, so performance is visible at once.
    for (const mode of [/No QoS/, /Fixed FQ-CoDel/, /Rule-based QoS/, /Model 1 classifier/]) {
      expect(within(table).getByText(mode)).toBeInTheDocument();
    }
    // The published figures themselves, not a claim about them.
    expect(within(table).getByText('380.2 ms')).toBeInTheDocument();
    expect(within(table).getByText('2.99')).toBeInTheDocument();
    expect(within(table).getByText('96.9%')).toBeInTheDocument();
    // And it says what those figures are, so one run is not mistaken for them.
    expect(within(apps).getByText(/Medians of 3 LIVE laboratory runs per mode/)).toBeInTheDocument();
  });

  it('runs the mode chosen beside that dataset, not a page-wide one', async () => {
    const create = setUp(['SIMULATION', 'LIVE']);
    const user = userEvent.setup();
    render(<RealDataRun />);

    const apps = await card(/Real application traffic/i);
    await user.selectOptions(within(apps).getByLabelText(/Mode to run/i), 'NO_QOS');
    await user.click(within(apps).getByRole('button', { name: /Run this/ }));

    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0]![0].mode).toBe('NO_QOS');
  });

  it('runs the chosen dataset with its measured link values', async () => {
    const create = setUp(['SIMULATION', 'LIVE']);
    const user = userEvent.setup();
    render(<RealDataRun />);

    const india = await card(/Indian broadband lines/i);
    const rows = within(india).getAllByRole('button', { name: /Run this/ });
    await user.click(rows[1]!); // the slower line

    await waitFor(() => expect(create).toHaveBeenCalled());
    const request = create.mock.calls[0]![0];
    expect(request.scenario_id).toBe('iso_during_call');
    expect(request.mode).toBe('CLASSIFIER_ONLY');
    expect(request.parameters).toEqual({
      bottleneck_download_mbps: 8.3,
      bottleneck_upload_mbps: 2,
      base_rtt_ms: 45.2,
    });
  });
});
