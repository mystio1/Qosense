/**
 * The pages a visitor uses on their own: Start here, Results and the live
 * captions. Every number must be the published one, a missing result must
 * read as missing, and a simulated or replayed action must never read as a
 * live Linux change.
 */

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/api/client';
import type { EnforcementResult, LiveResults, VerificationResult } from '@/api/types';
import { captionFor } from '@/components/Captions';
import { NextStep } from '@/components/NextStep';
import { resetLiveResults } from '@/lib/results';
import { Results } from '@/pages/Results';
import { Landing } from '@/pages/Landing';
import { useQoSenseStore } from '@/store/useQoSenseStore';
import * as fx from './fixtures';

const stat = (median: number) => ({ runs: 3, median, min: median * 0.9, max: median * 1.1 });

const PUBLISHED: LiveResults = {
  available: true,
  data_mode: 'LIVE',
  generated_at: '2026-12-04T11:58:47+00:00',
  repeats_per_cell: 3,
  total_runs: 27,
  scenarios: [
    {
      scenario_id: 'iso_during_call',
      modes: {
        NO_QOS: {
          metrics: {
            added_delay_median_ms: stat(270.6),
            jitter_median_ms: stat(28.71),
            bulk_transferred_megabytes: stat(1153.4),
          },
          valid_runs: 3,
          recording_id: 'rec-no-qos',
        },
        TRADITIONAL_ADAPTIVE: {
          metrics: { added_delay_median_ms: stat(0.12), classification_accuracy: stat(0.847) },
          valid_runs: 3,
          recording_id: null,
        },
        CLASSIFIER_ONLY: {
          metrics: {
            added_delay_median_ms: stat(0.19),
            jitter_median_ms: stat(0.267),
            bulk_transferred_megabytes: stat(471.5),
            classification_accuracy: stat(0.933),
          },
          valid_runs: 3,
          recording_id: 'rec-model-1',
        },
      },
    },
  ],
};

beforeEach(() => {
  resetLiveResults();
  useQoSenseStore.setState({ busy: false, actionError: null, experiment: null });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('start here', () => {
  it('shows the published numbers, unchanged, with their cost', async () => {
    vi.spyOn(api, 'liveResults').mockResolvedValue(PUBLISHED);
    render(<Landing />);
    // The figure appears twice on purpose: in the opening claim and in the
    // measured-results row. Both must be the published value.
    expect(await screen.findAllByText('270.6 ms')).toHaveLength(2);
    expect(screen.getAllByText('0.2 ms')).toHaveLength(2);
    expect(screen.getByText('85%')).toBeInTheDocument();
    expect(screen.getByText('93%')).toBeInTheDocument();
    expect(screen.getByText(/1153 MB → 472 MB/)).toBeInTheDocument();
    expect(screen.getByText(/not a measurement of any internet provider/)).toBeInTheDocument();
  });

  it('replays the recorded run behind each demo button', async () => {
    vi.spyOn(api, 'liveResults').mockResolvedValue(PUBLISHED);
    const playRecording = vi.fn().mockResolvedValue(undefined);
    useQoSenseStore.setState({ playRecording });
    const user = userEvent.setup();
    render(<Landing />);
    const fix = await screen.findByRole('button', { name: /Watch QoSense fix it \(Mode 3/ });
    await waitFor(() => expect(fix).toBeEnabled());
    await user.click(fix);
    expect(playRecording).toHaveBeenCalledWith({
      recordingId: 'rec-model-1',
      scenarioId: 'iso_during_call',
      mode: 'CLASSIFIER_ONLY',
      speed: 2,
    });
  });

  it('shows no result at all when none is published', async () => {
    vi.spyOn(api, 'liveResults').mockResolvedValue({ available: false, reason: 'none' });
    render(<Landing />);
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /See the problem first \(Mode 1/ })).toBeDisabled(),
    );
    // The results row is absent; only the bundled, source-labelled recording chart remains.
    expect(screen.queryByText(/Measured over/)).not.toBeInTheDocument();
    expect(screen.queryByText('270.6 ms')).not.toBeInTheDocument();
  });
});

describe('results page', () => {
  it('lists measured modes and marks the unmeasured one as not measured', async () => {
    vi.spyOn(api, 'liveResults').mockResolvedValue(PUBLISHED);
    const { container } = render(<Results />);
    expect(await screen.findByText('Results from the Linux laboratory')).toBeInTheDocument();
    // The fixed baseline and Mode 4 have no runs in this fixture.
    const bars = container.querySelector('.delay-bars') as HTMLElement;
    expect(within(bars).getAllByText('not measured yet')).toHaveLength(2);
    expect(screen.getAllByText('270.6 ms').length).toBeGreaterThan(0);
    expect(screen.getAllByRole('button', { name: /^Replay Mode/ })).toHaveLength(2);
  });

  it('shows the testbed noise from A/A runs when the batch has them', async () => {
    vi.spyOn(api, 'liveResults').mockResolvedValue({
      ...PUBLISHED,
      aa_noise: {
        iso_during_call: {
          mode: 'CLASSIFIER_ONLY',
          pairs: 10,
          p95_delay_abs_difference_median_ms: 2.71,
          p95_delay_abs_difference_max_ms: 6.07,
        },
      },
    });
    render(<Results />);
    expect(await screen.findByText(/testbed noise/)).toBeInTheDocument();
    expect(screen.getByText('2.7 ms')).toBeInTheDocument();
    expect(screen.getByText(/at most 6.1 ms/)).toBeInTheDocument();
  });

  it('shows no CAKE panel until CAKE has been measured', async () => {
    vi.spyOn(api, 'liveResults').mockResolvedValue({ ...PUBLISHED, cake: null });
    render(<Results />);
    expect(await screen.findByText('Results from the Linux laboratory')).toBeInTheDocument();
    expect(screen.queryByText(/what home routers already ship/)).not.toBeInTheDocument();
  });

  it('shows the CAKE baselines from their own batch', async () => {
    vi.spyOn(api, 'liveResults').mockResolvedValue({
      ...PUBLISHED,
      cake: {
        generated_at: '2026-12-06T03:30:00+00:00',
        repeats_per_cell: 10,
        scenarios: [
          {
            scenario_id: 'iso_during_call',
            modes: {
              FIXED_CAKE: {
                metrics: { added_delay_p95_ms: stat(3.3) },
                valid_runs: 10,
                recording_id: null,
              },
              ADAPTIVE_CAKE: {
                metrics: { added_delay_p95_ms: stat(41.2) },
                valid_runs: 10,
                recording_id: null,
              },
            },
          },
        ],
      },
    });
    render(<Results />);
    expect(await screen.findByText(/what home routers already ship/)).toBeInTheDocument();
    expect(screen.getByText('Baseline: Fixed CAKE')).toBeInTheDocument();
    expect(screen.getByText('41.2 ms')).toBeInTheDocument();
    expect(screen.getByText(/10 runs per case/)).toBeInTheDocument();
  });

  it('says plainly when the fixed baseline did as well as QoSense', async () => {
    const scenario = PUBLISHED.scenarios![0];
    vi.spyOn(api, 'liveResults').mockResolvedValue({
      ...PUBLISHED,
      scenarios: [
        {
          ...scenario,
          modes: {
            ...scenario.modes,
            FIXED_SHAPING: {
              metrics: { added_delay_p95_ms: stat(2.8) },
              valid_runs: 10,
              recording_id: null,
            },
            CLASSIFIER_ONLY: {
              ...scenario.modes.CLASSIFIER_ONLY!,
              metrics: { ...scenario.modes.CLASSIFIER_ONLY!.metrics, added_delay_p95_ms: stat(10.4) },
            },
          },
        },
      ],
    });
    render(<Results />);
    expect(await screen.findByText('Why not just switch on a fair queue?')).toBeInTheDocument();
    expect(screen.getByText(/the fixed queue did as well or better/)).toBeInTheDocument();
  });

  it('has no baseline reading when the baseline was not measured', async () => {
    vi.spyOn(api, 'liveResults').mockResolvedValue(PUBLISHED);
    render(<Results />);
    expect(await screen.findByText('Results from the Linux laboratory')).toBeInTheDocument();
    expect(screen.queryByText('Why not just switch on a fair queue?')).not.toBeInTheDocument();
  });

  it('gives the Model 2 verdict exactly as the server computed it', async () => {
    vi.spyOn(api, 'liveResults').mockResolvedValue({
      ...PUBLISHED,
      model_2_verdict: {
        metric: 'added_delay_p95_ms',
        min_paired_seeds: 10,
        model_2_kept: false,
        scenarios: [
          {
            scenario_id: 'iso_during_call',
            paired_seeds: 3,
            median_difference_ms: 7.9,
            interval_ms: [-2.8, 7.9],
            mode_4_better: false,
          },
        ],
      },
    });
    render(<Results />);
    expect(
      await screen.findByText(/Mode 4 did not beat Mode 3, so QoSense uses Mode 3/),
    ).toBeInTheDocument();
    expect(screen.getByText('7.9 ms')).toBeInTheDocument();
    expect(screen.getByText(/which is not a clear improvement/)).toBeInTheDocument();
  });

  it('shows no verdict before Mode 4 is measured', async () => {
    vi.spyOn(api, 'liveResults').mockResolvedValue(PUBLISHED);
    render(<Results />);
    await screen.findByText('Results from the Linux laboratory');
    expect(screen.queryByText(/Does Model 2 help/)).not.toBeInTheDocument();
  });

  it('says so when nothing is published', async () => {
    vi.spyOn(api, 'liveResults').mockResolvedValue({ available: false, reason: 'none' });
    render(<Results />);
    expect(
      await screen.findByText('No laboratory results are published on this server.'),
    ).toBeInTheDocument();
  });
});

describe('captions', () => {
  const enforcement = (overrides: Partial<EnforcementResult>): EnforcementResult => ({
    policy_id: 'policy-0007',
    transaction_id: 'tx',
    status: 'SIMULATED',
    data_mode: 'SIMULATION',
    requested_at: '2026-01-01T00:00:21Z',
    completed_at: '2026-01-01T00:00:21Z',
    apply_duration_ms: 0.1,
    snapshot_id: null,
    read_back: null,
    error: null,
    ...overrides,
  });
  const history = [{ proposal: fx.proposal(), enforcement: null, verification: null }];

  it('never describes a simulated change as a Linux install', () => {
    const caption = captionFor(fx.event('policy.applied', enforcement({})), history);
    expect(caption?.text).toBe(
      'QoSense switched to "Protect calls and games", applied to the simulator.',
    );
  });

  it('marks a replayed install as recorded', () => {
    const caption = captionFor(
      fx.event('policy.applied', enforcement({ status: 'APPLIED', data_mode: 'REPLAY' })),
      history,
    );
    expect(caption?.text).toMatch(/at recording time/);
  });

  it('reports a verification with its measured numbers', () => {
    const verification = {
      policy_id: 'policy-0007',
      outcome: 'ACCEPTABLE',
      before_added_delay_ms: 250.4,
      after_added_delay_ms: 3.2,
    } as VerificationResult;
    const caption = captionFor(fx.event('verification.completed', verification), history);
    expect(caption?.text).toBe('Checked: extra delay 250.4 → 3.2 ms. The change is kept.');
  });

  it('ignores events that tell no story on their own', () => {
    expect(captionFor(fx.event('metrics.snapshot', fx.snapshot()), history)).toBeNull();
  });
});

describe('after a run ends', () => {
  const finished = (mode: 'NO_QOS' | 'CLASSIFIER_ONLY') =>
    ({
      config: { experiment_id: 'replay-0001', scenario_id: 'iso_during_call', mode, data_mode: 'REPLAY' },
      status: 'COMPLETED',
    }) as unknown as import('@/api/types').ExperimentState;

  it('offers the fix right after the problem', async () => {
    vi.spyOn(api, 'liveResults').mockResolvedValue(PUBLISHED);
    const playRecording = vi.fn().mockResolvedValue(undefined);
    useQoSenseStore.setState({ experiment: finished('NO_QOS'), playRecording });
    const user = userEvent.setup();
    render(<NextStep />);
    await user.click(await screen.findByRole('button', { name: /Watch QoSense fix it/ }));
    expect(playRecording).toHaveBeenCalledWith(
      expect.objectContaining({ recordingId: 'rec-model-1', mode: 'CLASSIFIER_ONLY' }),
    );
  });

  it('stays out of the way while a run is going', () => {
    useQoSenseStore.setState({ experiment: { ...finished('NO_QOS'), status: 'RUNNING' } });
    const { container } = render(<NextStep />);
    expect(container).toBeEmptyDOMElement();
  });
});
