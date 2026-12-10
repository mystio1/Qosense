/**
 * The Run page's "Network link" option: choosing a link taken from public
 * measurements fills the scenario's link parameters and sends them, and a
 * scenario with a scheduled link change keeps its own link.
 */
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/api/client';
import type { ExperimentCreateRequest, LinkProfile, ScenarioDefinition, SystemStatus } from '@/api/types';
import { ExperimentRunner } from '@/panels/ExperimentRunner';
import { useQoSenseStore } from '@/store/useQoSenseStore';

const bound = (name: string, label: string, unit: string, min: number, max: number, def: number) => ({
  name,
  label,
  unit,
  minimum: min,
  maximum: max,
  default: def,
});

const PARAMETERS = [
  bound('bottleneck_download_mbps', 'Download', 'Mbps', 5, 500, 100),
  bound('bottleneck_upload_mbps', 'Upload', 'Mbps', 2, 200, 20),
  bound('base_rtt_ms', 'Base delay', 'ms', 5, 200, 18),
  bound('queue_limit_packets', 'Queue', 'packets', 150, 3000, 1000),
];

const PROFILES: LinkProfile[] = [
  {
    profile_id: 'india_median',
    label: 'Typical Indian connection (M-Lab median, Oct 2026)',
    parameters: { bottleneck_download_mbps: 30.2, bottleneck_upload_mbps: 8.2, base_rtt_ms: 26.6 },
    dataset: 'Measurement Lab (M-Lab) NDT monthly statistics',
    period: 'October 2026',
    licence: 'CC0',
    url: 'https://www.measurementlab.net/data/monthly-stats',
    adjustments: [],
  },
  {
    profile_id: 'us_dsl_fcc',
    label: 'US DSL home (FCC Measuring Broadband America, 2022)',
    parameters: {
      bottleneck_download_mbps: 30.6,
      bottleneck_upload_mbps: 9.5,
      base_rtt_ms: 25.5,
      queue_limit_packets: 198,
    },
    dataset: 'FCC Measuring Broadband America',
    period: '2022',
    licence: 'public domain',
    url: 'https://data.fcc.gov/',
    adjustments: [],
  },
];

function setUp(createExperiment: (r: ExperimentCreateRequest) => Promise<null>) {
  vi.spyOn(api, 'linkProfiles').mockResolvedValue(PROFILES);
  useQoSenseStore.setState({
    system: { supported_data_modes: ['SIMULATION'], modes: [] } as unknown as SystemStatus,
    scenarios: [
      {
        scenario_id: 'iso_during_call',
        name: 'Disc image during a call',
        summary: 'A large download starts during a work call.',
        parameters: PARAMETERS,
        impairments: [],
      } as unknown as ScenarioDefinition,
      {
        scenario_id: 'bottleneck_drop',
        name: 'Bottleneck drop',
        summary: 'The link falls from 100 to 20 Mbps.',
        parameters: PARAMETERS,
        impairments: [{ at_seconds: 45 }],
      } as unknown as ScenarioDefinition,
    ],
    recordings: [],
    loadRecordings: async () => {},
    experiment: null,
    busy: false,
    createExperiment: createExperiment as never,
    // The panel starts the run it just created; the run itself is not under
    // test here, only the parameters the chosen link produces.
    startExperiment: (async () => {}) as never,
  });
}

const value = (label: RegExp) => (screen.getByLabelText(label) as HTMLInputElement).value;

describe('Network link on the Run page', () => {
  afterEach(() => vi.restoreAllMocks());

  it('lists every public link and fills the link fields when one is clicked', async () => {
    const create = vi.fn(async () => null);
    setUp(create);
    const user = userEvent.setup();
    render(<ExperimentRunner />);
    const select = screen.getByLabelText(/Network link/i) as HTMLSelectElement;
    await waitFor(() => expect(select.options).toHaveLength(3));
    expect(Array.from(select.options).map((o) => o.text)).toEqual([
      "Scenario's own laboratory link",
      PROFILES[0].label,
      PROFILES[1].label,
    ]);

    await user.selectOptions(select, 'us_dsl_fcc');
    expect(value(/^Download/)).toBe('30.6');
    expect(value(/^Upload/)).toBe('9.5');
    expect(value(/^Base delay/)).toBe('25.5');
    expect(value(/^Queue/)).toBe('198');
    expect(screen.getByText(/Source: FCC Measuring Broadband America/)).toBeInTheDocument();

    // Switching to a profile without a buffer size puts the queue back to the default.
    await user.selectOptions(select, 'india_median');
    expect(value(/^Download/)).toBe('30.2');
    expect(value(/^Queue/)).toBe('1000');

    await user.click(screen.getByRole('button', { name: 'Start run' }));
    expect(create).toHaveBeenCalledWith(
      expect.objectContaining({
        scenario_id: 'iso_during_call',
        parameters: {
          bottleneck_download_mbps: 30.2,
          bottleneck_upload_mbps: 8.2,
          base_rtt_ms: 26.6,
          queue_limit_packets: 1000,
        },
      }),
    );

    // Back to the scenario's own link restores every default.
    await user.selectOptions(select, '');
    expect(value(/^Download/)).toBe('100');
  });

  it('keeps the scenario link when the scenario changes speed on a schedule', async () => {
    setUp(vi.fn(async () => null));
    const user = userEvent.setup();
    render(<ExperimentRunner />);
    await user.selectOptions(screen.getByLabelText(/Scenario/i), 'bottleneck_drop');
    expect(screen.getByLabelText(/Network link/i)).toBeDisabled();
    expect(screen.getByText(/keeps its own link/)).toBeInTheDocument();
  });
});
