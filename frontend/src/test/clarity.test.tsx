/**
 * The plain-language layer: readable names for backend codes, one naming of
 * the four modes, the decision chain summary, and the store keeping the flow
 * list in step with the classifier.
 */

import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';

import type { EnforcementResult, ExperimentState } from '@/api/types';
import { DecisionStory } from '@/components/DecisionStory';
import { modelStateLabel, profileLabel, readable } from '@/lib/labels';
import { MODES, modeLabel } from '@/lib/modes';
import { ExperimentRunner } from '@/panels/ExperimentRunner';
import { placeFlow, useQoSenseStore } from '@/store/useQoSenseStore';
import * as fx from './fixtures';

function experiment(mode: ExperimentState['config']['mode'] = 'CLASSIFIER_ONLY'): ExperimentState {
  return {
    config: {
      experiment_id: 'exp-0001',
      scenario_id: 'iso_during_call',
      scenario_name: 'Disc image download during a work call',
      mode,
      data_mode: 'SIMULATION',
      seed: 42,
      duration_seconds: 120,
      tick_seconds: 0.2,
      parameters: {},
      repeat_label: null,
      created_at: '2026-01-01T00:00:00Z',
      weights_version: 'qosense-policy-weights-v1',
      feature_schema_version: 'flow-features-v1',
      model_versions: {},
    },
    status: 'RUNNING',
    mode_availability: { mode, degraded: false, detail: '' } as ExperimentState['mode_availability'],
    started_at: '2026-01-01T00:00:00Z',
    stopped_at: null,
    elapsed_seconds: 0,
    tick_count: 0,
    event_count: 0,
    last_sequence: 0,
    notes: [],
  };
}

function simulatedEnforcement(): EnforcementResult {
  return {
    policy_id: 'policy-0007',
    transaction_id: 'tx-1',
    status: 'SIMULATED',
    data_mode: 'SIMULATION',
    requested_at: '2026-01-01T00:00:21Z',
    completed_at: '2026-01-01T00:00:21Z',
    apply_duration_ms: 0.1,
    snapshot_id: null,
    read_back: null,
    error: null,
  };
}

function resetStore() {
  useQoSenseStore.setState({
    experiment: null,
    snapshot: null,
    series: [],
    flows: {},
    classifications: {},
    featureWindows: {},
    prediction: null,
    proposal: null,
    lastEnforcement: null,
    lastVerification: null,
    policyHistory: [],
    events: [],
    cues: [],
    intents: [],
  });
}

describe('backend codes read as plain language', () => {
  it('names hard constraints and profiles', () => {
    expect(readable('VIOLATION_MIN_HOLD_NOT_SATISFIED')).toBe('Too soon after the last change');
    expect(readable('SELECTED_LIMIT_BULK')).toBe('Chose: Limit large downloads');
    expect(profileLabel('PROTECT_INTERACTIVE')).toBe('Protect calls and games');
    expect(modelStateLabel('NOT_CONFIGURED')).toBe('Not trained yet');
  });

  it('turns a low-confidence code into a percentage', () => {
    expect(readable('LOW_CONFIDENCE_0.42')).toMatch(/42%/);
  });

  it('falls back to the code itself rather than inventing a meaning', () => {
    expect(readable('SOME_NEW_CODE')).toBe('Some new code');
    expect(readable(null)).toBe('—');
  });
});

describe('the four modes have one name each', () => {
  it('uses the numbered names from the published results', () => {
    expect(modeLabel('NO_QOS')).toBe('Mode 1 · No QoS');
    expect(modeLabel('CLASSIFIER_ONLY')).toBe('Mode 3 · Model 1 classifier');
    expect(modeLabel('FULL_QOSENSE')).toBe('Mode 4 · Models 1 + 2');
  });

  it('names the fixed baseline as a baseline, not a QoSense mode', () => {
    expect(modeLabel('FIXED_SHAPING')).toBe('Baseline · Fixed FQ-CoDel');
  });

  it('shows an unknown mode as sent', () => {
    expect(modeLabel('SOMETHING_ELSE')).toBe('SOMETHING_ELSE');
  });
});

describe('the flow list follows the classifier', () => {
  beforeEach(resetStore);

  it('gives a detected flow its new class as soon as it is classified', () => {
    const store = useQoSenseStore.getState();
    store.ingest(
      fx.event('flow.detected', fx.flow({ traffic_class: 'UNKNOWN', classification_source: 'SAFE_FALLBACK' })),
    );
    store.ingest(
      fx.event('flow.classified', {
        window: { flow_id: 'call-down' },
        classification: fx.classification({
          source: 'MODEL_1',
          predicted_class: 'INTERACTIVE',
          calibrated_confidence: 0.97,
        }),
      }),
    );
    const flow = useQoSenseStore.getState().flows['call-down'];
    expect(flow.traffic_class).toBe('INTERACTIVE');
    expect(flow.classification_source).toBe('MODEL_1');
    expect(flow.confidence).toBe(0.97);
  });

  it('never overwrites a class a person corrected', () => {
    const store = useQoSenseStore.getState();
    store.ingest(
      fx.event('flow.detected', fx.flow({ traffic_class: 'GAMING_LIKE', classification_source: 'USER_CORRECTION' })),
    );
    store.ingest(
      fx.event('flow.classified', {
        window: { flow_id: 'call-down' },
        classification: fx.classification({ predicted_class: 'BULK' }),
      }),
    );
    expect(useQoSenseStore.getState().flows['call-down'].traffic_class).toBe('GAMING_LIKE');
  });

  it('applies a re-delivered event only once', () => {
    const event = fx.event('policy.proposed', fx.proposal());
    useQoSenseStore.getState().ingest(event);
    useQoSenseStore.getState().ingest(event);
    expect(useQoSenseStore.getState().events).toHaveLength(1);
  });

  it('advances the run clock from the snapshot', () => {
    useQoSenseStore.setState({ experiment: experiment() });
    useQoSenseStore
      .getState()
      .ingest(fx.event('metrics.snapshot', fx.snapshot({ elapsed_seconds: 44 })));
    expect(useQoSenseStore.getState().experiment?.elapsed_seconds).toBe(44);
  });
});

describe('decision chain summary', () => {
  beforeEach(resetStore);

  it('tells a first-time visitor how to start', () => {
    render(<DecisionStory flows={[]} />);
    expect(screen.getByText('No run yet')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Choose a scenario' })).toBeInTheDocument();
  });

  it('reads the chosen profile and never claims a Linux install for a simulated one', () => {
    useQoSenseStore.setState({
      experiment: experiment(),
      proposal: fx.proposal(),
      lastEnforcement: simulatedEnforcement(),
    });
    render(<DecisionStory flows={[fx.flow()]} />);
    expect(screen.getByText('Protect calls and games')).toBeInTheDocument();
    expect(screen.getByText('Passed 2 of 2 checks')).toBeInTheDocument();
    expect(screen.getByText('Applied to the simulator')).toBeInTheDocument();
    expect(screen.queryByText('Installed on Linux')).not.toBeInTheDocument();
    expect(screen.getByText(/Mode 3 · Model 1 classifier/)).toBeInTheDocument();
  });

  it('counts the same flows in Detect as in Classify, and says how many are sending', () => {
    useQoSenseStore.setState({ experiment: experiment() });
    const flows = [
      fx.flow(),
      fx.flow({ flow_id: 'tv1-stream', device_id: 'tv1', packets_per_second: 0 }),
    ];
    render(<DecisionStory flows={flows} />);
    expect(screen.getByText('2 flows on 2 devices')).toBeInTheDocument();
    expect(screen.getByText(/^1 sending right now/)).toBeInTheDocument();
  });

  it('explains an inconclusive check instead of just naming it', () => {
    useQoSenseStore.setState({
      experiment: experiment(),
      lastVerification: {
        policy_id: 'policy-0007',
        outcome: 'INCONCLUSIVE',
        before_added_delay_ms: 1.5,
        after_added_delay_ms: 0.3,
      } as import('@/api/types').VerificationResult,
    });
    render(<DecisionStory flows={[fx.flow()]} />);
    expect(screen.getByText('Kept, check too short')).toBeInTheDocument();
    expect(screen.getByText(/Too few measurements to judge/)).toBeInTheDocument();
  });

  it('says Mode 1 never shapes instead of showing an empty decision', () => {
    useQoSenseStore.setState({ experiment: experiment('NO_QOS') });
    render(<DecisionStory flows={[]} />);
    expect(screen.getByText('Never shapes in Mode 1')).toBeInTheDocument();
  });
});

describe('laboratory flows land on their devices', () => {
  const scenario = {
    scenario_id: 'iso_during_call',
    flows: [{ flow_id: 'call-down', device_id: 'laptop' }],
  } as unknown as import('@/api/types').ScenarioDefinition;

  it('uses the scenario plan when the reported device is not in the topology', () => {
    const placed = placeFlow(fx.flow({ device_id: 'call', device_label: 'call' }), fx.topology(), scenario);
    expect(placed.device_id).toBe('laptop');
    expect(placed.device_label).toBe('Laptop');
  });

  it('leaves a flow alone when its device is already known', () => {
    const flow = fx.flow();
    expect(placeFlow(flow, fx.topology(), scenario)).toBe(flow);
  });

  it('leaves an unplanned flow as reported rather than guessing', () => {
    const flow = fx.flow({ flow_id: 'mystery', device_id: 'nowhere' });
    expect(placeFlow(flow, fx.topology(), scenario)).toBe(flow);
  });
});

describe('the experiment panel during a run', () => {
  beforeEach(resetStore);

  it('shows the run that is going, not the settings for the next one', () => {
    const replay = experiment('CLASSIFIER_ONLY');
    replay.config.data_mode = 'REPLAY';
    useQoSenseStore.setState({
      experiment: replay,
      scenarios: [
        { scenario_id: 'iso_during_call', name: 'Disc image download', summary: '', parameters: [] },
      ] as unknown as import('@/api/types').ScenarioDefinition[],
    });
    render(<ExperimentRunner compact />);
    expect(screen.getByText('Now running')).toBeInTheDocument();
    expect(screen.getByText('Mode 3 · Model 1 classifier')).toBeInTheDocument();
    expect(screen.getByText('Replay a recorded run')).toBeInTheDocument();
    expect(screen.queryByLabelText(/Data source/i)).not.toBeInTheDocument();
  });
});

describe('CAKE baselines', () => {
  it('are named as baselines and marked laboratory only', () => {
    expect(modeLabel('FIXED_CAKE')).toBe('Baseline · Fixed CAKE');
    expect(modeLabel('ADAPTIVE_CAKE')).toBe('Baseline · CAKE + autorate');
    const liveOnly = MODES.filter((m) => m.liveOnly).map((m) => m.id);
    expect(liveOnly).toEqual(['FIXED_CAKE', 'ADAPTIVE_CAKE']);
  });
});
