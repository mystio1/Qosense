/**
 * Whole-application smoke test.
 *
 * Mounts the real App against a stubbed API and event stream and walks every
 * page. This is what catches a composition error that unit tests on individual
 * panels would miss.
 *
 * The three-dimensional canvas is not exercised here: jsdom has no WebGL, so
 * the application's own two-dimensional fallback is used, which is exactly the
 * path a viewer without WebGL gets.
 */

import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import App from '@/App';
import { resetLiveResults } from '@/lib/results';
import { useQoSenseStore } from '@/store/useQoSenseStore';
import * as fx from './fixtures';

const systemStatus = {
  build_version: '0.1.0-phase1',
  data_mode: 'SIMULATION',
  supported_data_modes: ['SIMULATION'],
  controller_running: false,
  models: [
    {
      key: 'traffic_classifier',
      model_name: 'traffic_classifier',
      display_name: 'Model 1 - Traffic classifier',
      purpose: 'Predicts a broad traffic behaviour class.',
      algorithm: 'LightGBM multiclass',
      target: 'INTERACTIVE, BULK',
      state: 'NOT_CONFIGURED',
      version: 'not-trained',
      artifact_path: null,
      feature_schema_version: 'flow-features-v1',
      calibration_available: false,
      last_inference_at: null,
      inference_count: 0,
      implementation_phase: 'Phase 4',
      round_allocation: 'Round 1',
      detail: 'No artifact configured, so this model is not producing any prediction.',
    },
    {
      key: 'congestion_predictor',
      model_name: 'congestion_predictor',
      display_name: 'Model 2 - Congestion-risk predictor',
      purpose: 'Predicts a congestion event in a future horizon.',
      algorithm: 'LightGBM binary',
      target: 'Congestion event',
      state: 'NOT_CONFIGURED',
      version: 'not-trained',
      artifact_path: null,
      feature_schema_version: null,
      calibration_available: false,
      last_inference_at: null,
      inference_count: 0,
      implementation_phase: 'Phase 5',
      round_allocation: 'Round 2',
      detail: 'Scheduled for Round 2, so this model is not producing any prediction.',
    },
  ],
  lab_agent: {
    configured: false,
    reachable: false,
    live_enforcement_enabled: false,
    detail: 'No Ubuntu laboratory agent is connected.',
  },
  modes: [
    { mode: 'NO_QOS', available: true, degraded: false, requires: [], detail: 'Reference.' },
    {
      mode: 'TRADITIONAL_ADAPTIVE',
      available: true,
      degraded: false,
      requires: [],
      detail: 'Runs end to end.',
    },
    {
      mode: 'CLASSIFIER_ONLY',
      available: true,
      degraded: true,
      requires: ['Model 1'],
      detail: 'Model 1 is not trained in this build.',
    },
    {
      mode: 'FULL_QOSENSE',
      available: true,
      degraded: true,
      requires: ['Model 1', 'Model 2'],
      detail: 'Model 1 and Model 2 are not trained in this build.',
    },
  ],
  active_experiment_id: null,
  experiment: null,
  watchdog_last_heartbeat: null,
  watchdog_alerts: 0,
  subscriber_count: 0,
  server_time: '2026-01-01T00:00:00Z',
};

const scenarios = [
  {
    scenario_id: 'iso_during_call',
    name: 'Disc image download during a work call',
    summary: 'Primary demonstrator scenario.',
    is_laboratory_emulation: true,
    default_duration_seconds: 120,
    default_download_mbps: 100,
    default_upload_mbps: 20,
    default_base_rtt_ms: 18,
    queue_limit_packets: 900,
    parameters: [
      {
        name: 'bottleneck_download_mbps',
        label: 'Bottleneck download rate',
        unit: 'Mbps',
        minimum: 5,
        maximum: 500,
        default: 100,
        description: 'Emulated downstream bottleneck.',
      },
    ],
  },
];

class StubSocket {
  static instances: StubSocket[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: (() => void) | null = null;

  constructor(readonly url: string) {
    StubSocket.instances.push(this);
    queueMicrotask(() => this.onopen?.());
  }

  send() {}
  close() {}
}

function stubFetch(url: string) {
  const body = (payload: unknown) =>
    Promise.resolve(
      new Response(JSON.stringify(payload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
  if (url.includes('/system/status')) return body(systemStatus);
  if (url.includes('/scenarios')) return body(scenarios);
  if (url.includes('/experiments') && !url.includes('/report')) return body([]);
  if (url.includes('/health')) return body({ status: 'ok', build_version: '0.1.0-phase1' });
  return body([]);
}

describe('application shell', () => {
  beforeEach(() => {
    sessionStorage.setItem('qosense-intro-seen', '1');
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => stubFetch(String(input))));
    vi.stubGlobal('WebSocket', StubSocket as unknown as typeof WebSocket);
    StubSocket.instances = [];
    resetLiveResults();
    window.history.replaceState(null, '', '/run');
    useQoSenseStore.setState({
      bootstrapped: false,
      bootstrapError: null,
      settingsOpen: false,
      prefer2D: true,
      snapshot: null,
      series: [],
      flows: {},
      classifications: {},
      events: [],
      experiment: null,
      experiments: [],
      system: null,
      scenarios: [],
      topology: null,
      report: null,
      policyHistory: [],
      intents: [],
      proposal: null,
      lastEnforcement: null,
      lastVerification: null,
      prediction: null,
      evaluationInputs: null,
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.history.replaceState(null, '', '/');
  });

  it('boots into the run page and offers only a start button', async () => {
    render(<App />);
    expect(await screen.findByRole('button', { name: 'Start run' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'QoSense home' })).toBeInTheDocument();
    // No run exists, so there is no run bar and nothing reads as measured.
    expect(screen.queryByRole('region', { name: 'Current run' })).not.toBeInTheDocument();
    expect(screen.queryByText('68.4')).not.toBeInTheDocument();
  });

  it('moves between pages through real links and keeps the address bar in step', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole('button', { name: 'Start run' });
    const nav = screen.getByRole('navigation', { name: 'Main' });

    for (const [label, path] of [
      ['Home', '/'],
      ['Real data', '/real-data'],
      ['Results', '/results'],
      ['Under the hood', '/details'],
      ['Run', '/run'],
    ] as const) {
      await user.click(within(nav).getByRole('link', { name: label }));
      await waitFor(() =>
        expect(within(nav).getByRole('link', { name: label })).toHaveAttribute('aria-current', 'page'),
      );
      expect(window.location.pathname).toBe(path);
    }
  });

  it('follows the browser back button', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole('button', { name: 'Start run' });
    const nav = screen.getByRole('navigation', { name: 'Main' });
    await user.click(within(nav).getByRole('link', { name: 'Results' }));
    expect(useQoSenseStore.getState().page).toBe('results');

    act(() => {
      window.history.pushState(null, '', '/details?section=safety');
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    await waitFor(() => expect(useQoSenseStore.getState().page).toBe('details'));
    expect(useQoSenseStore.getState().detailsSection).toBe('safety');
  });

  it('marks the two model-dependent modes as degraded', async () => {
    window.history.replaceState(null, '', '/details?section=models');
    render(<App />);
    await waitFor(() =>
      expect(screen.getAllByText('Model 1 - Traffic classifier').length).toBeGreaterThan(0),
    );
    expect(screen.getAllByText('Model 2 - Congestion-risk predictor').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Not trained yet').length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText(/not producing any prediction/).length).toBeGreaterThan(0);
  });

  it('updates the run page from a streamed metrics snapshot', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Start run' });

    act(() => {
      useQoSenseStore.setState({ experiment: fx.experimentState() });
      useQoSenseStore.getState().ingest(fx.event('metrics.snapshot', fx.snapshot()));
    });

    await waitFor(() => expect(screen.getByText('68.4')).toBeInTheDocument());
    expect(screen.getByRole('region', { name: 'Current run' })).toBeInTheDocument();
    expect(screen.getAllByText('Congested').length).toBeGreaterThan(0);
    // Model 2 is not trained, so the forecast tile must say so, not show a number.
    expect(screen.getAllByText('Unavailable').length).toBeGreaterThan(0);
  });

  it('never offers a live data mode while no agent is connected', async () => {
    const user = userEvent.setup();
    render(<App />);
    const source = await screen.findByRole('radiogroup', { name: /Data source/i });
    expect(within(source).getAllByRole('radio').map((r) => r.textContent)).toEqual(['Simulation']);

    await user.click(screen.getByRole('button', { name: 'Settings' }));
    const drawer = await screen.findByRole('dialog', { name: 'Settings' });
    expect(within(drawer).getByText('API base URL')).toBeInTheDocument();
    expect(within(drawer).getByText(/LIVE is offered only while an Ubuntu laboratory/)).toBeInTheDocument();

    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Settings' })).not.toBeInTheDocument());
  });

  it('shows an action error wherever the person is, and lets them dismiss it', async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole('button', { name: 'Start run' });
    act(() => useQoSenseStore.setState({ actionError: 'The run could not start: scenario unknown.' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('scenario unknown');
    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('offers a preview of the pages that need a server, not a dead end', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('connection refused'))),
    );
    // The test's beforeEach opens /run, which cannot work without a server.
    render(<App />);
    expect(await screen.findByText(/The QoSense server is not answering/)).toBeInTheDocument();
    expect(screen.getByText('Offline preview')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Run', level: 1 })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'What you would do here' })).toBeInTheDocument();
    for (const name of ['See the published results', 'Back to Home', 'Try the server again']) {
      expect(screen.getByRole(name === 'Try the server again' ? 'button' : 'link', { name })).toBeInTheDocument();
    }
    // Nothing on the page may read as a live measurement.
    expect(screen.queryByRole('region', { name: 'Current run' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Start run' })).not.toBeInTheDocument();
  });

  it('still shows the published medians on Home, named as the bundled copy', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('connection refused'))),
    );
    window.history.replaceState(null, '', '/');
    render(<App />);
    // 282.2 ms is the published median in src/data/results_snapshot.json. It
    // appears twice on purpose: in the opening claim and in the results row.
    expect(await screen.findAllByText(/282.2 ms/)).toHaveLength(2);
    expect(
      screen.getAllByText(/Offline snapshot: these are the published laboratory medians/).length,
    ).toBeGreaterThan(0);
    // A step-by-step replay needs the server. Rather than offering a button
    // that cannot work, the same button redraws the recorded run on this page.
    const user = userEvent.setup();
    const watch = screen.getByRole('button', { name: /Watch QoSense fix it/ });
    expect(watch).toBeEnabled();
    await user.click(watch);
    expect(
      screen.getByRole('img', { name: /extra delay is a median of/ }),
    ).toBeInTheDocument();
  });
});
