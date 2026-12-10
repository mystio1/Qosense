/**
 * Normalised application state.
 *
 * Everything the dashboard and the three-dimensional scene draw comes from
 * here, and everything here comes from a backend event or response. No widget
 * generates its own numbers, so the charts, the panels and the scene cannot
 * disagree with each other.
 */

import { create } from 'zustand';

import { ApiError, api, experimentSocketUrl } from '@/api/client';
import {
  type DetailsSection,
  type PageId,
  type PageTarget,
  parseLocation,
  pushRoute,
  resolveTarget,
} from '@/lib/router';
import type {
  ClassificationResult,
  CongestionPrediction,
  EnforcementResult,
  EventEnvelope,
  ExperimentCreateRequest,
  ExperimentMode,
  ExperimentReport,
  ExperimentState,
  FlowFeatureWindow,
  FlowState,
  IntentLease,
  IntentType,
  MetricsSnapshot,
  ModelStatus,
  PolicyHistoryEntry,
  PolicyProposal,
  RecordingSummary,
  ScenarioDefinition,
  SystemStatus,
  Topology,
  TrafficClass,
  VerificationResult,
} from '@/api/types';

/** How many metric samples the charts keep. At 5 per second this is 2 minutes. */
const SERIES_LIMIT = 600;
/** How many events the timeline keeps in memory. */
const EVENT_LIMIT = 400;

export type { PageId } from '@/lib/router';

/** Which action is in flight, so only its own button shows progress. */
export type PendingAction =
  | 'create'
  | 'start'
  | 'replay'
  | 'pause'
  | 'resume'
  | 'stop'
  | 'reset'
  | 'intent'
  | 'correct';

const PREFER_2D_KEY = 'qosense.prefer2D';

function storedPrefer2D(): boolean {
  try {
    return window.localStorage.getItem(PREFER_2D_KEY) === 'true';
  } catch {
    return false;
  }
}

export type ConnectionStatus = 'idle' | 'connecting' | 'open' | 'closed' | 'error';

export interface PolicyEvaluationInputs {
  elapsed_seconds: number;
  class_demand_mbps: Record<string, number>;
  usable_capacity_mbps: number | null;
  capacity_quality: string;
  added_delay_ms: number;
  jitter_ms: number;
  packet_loss_percent: number;
  queue_occupancy_percent: number;
  congestion_state: string;
  congestion_prediction: CongestionPrediction;
  classification_evidence: boolean;
  active_intents: IntentLease[];
  current_profile: string | null;
  seconds_since_policy_change: number;
}

/** A short-lived cue the scene plays in response to a backend event. */
export interface SceneCue {
  id: string;
  kind: 'loss' | 'classified' | 'policy' | 'rollback';
  flowId?: string;
  at: number;
}

interface QoSenseState {
  // Connection and bootstrap
  connection: ConnectionStatus;
  connectionError: string | null;
  droppedEvents: number;
  bootstrapped: boolean;
  bootstrapError: string | null;

  // Static and slow-moving
  system: SystemStatus | null;
  scenarios: ScenarioDefinition[];
  /** Recorded LIVE runs available for REPLAY. */
  recordings: RecordingSummary[];
  topology: Topology | null;

  // Experiment
  experiment: ExperimentState | null;
  experiments: ExperimentState[];
  report: ExperimentReport | null;
  busy: boolean;
  pendingAction: PendingAction | null;
  /** The recording a Watch button asked for, while it loads. */
  pendingRecordingId: string | null;
  actionError: string | null;

  // Telemetry
  snapshot: MetricsSnapshot | null;
  series: MetricsSnapshot[];
  flows: Record<string, FlowState>;
  classifications: Record<string, ClassificationResult>;
  featureWindows: Record<string, FlowFeatureWindow>;
  prediction: CongestionPrediction | null;

  // Control plane
  evaluationInputs: PolicyEvaluationInputs | null;
  proposal: PolicyProposal | null;
  lastEnforcement: EnforcementResult | null;
  lastVerification: VerificationResult | null;
  policyHistory: PolicyHistoryEntry[];
  intents: IntentLease[];

  // Events and scene cues
  events: EventEnvelope[];
  cues: SceneCue[];

  // Interface preferences
  page: PageId;
  detailsSection: DetailsSection;
  settingsOpen: boolean;
  selectedFlowId: string | null;
  selectedDeviceId: string | null;
  prefer2D: boolean;
  webglFailed: boolean;

  // Actions
  bootstrap: () => Promise<void>;
  loadRecordings: () => Promise<void>;
  /** Navigate. Pushes a browser history entry, so Back and Forward work. */
  setPage: (page: PageTarget, section?: DetailsSection) => void;
  /** Follow the address bar after Back or Forward. */
  syncFromLocation: () => void;
  setSettingsOpen: (open: boolean) => void;
  selectFlow: (flowId: string | null) => void;
  selectDevice: (deviceId: string | null) => void;
  setPrefer2D: (value: boolean) => void;
  reportWebglFailure: () => void;

  createExperiment: (request: ExperimentCreateRequest) => Promise<ExperimentState | null>;
  /** Replay a recorded laboratory run and open the Run page to watch it. */
  playRecording: (input: {
    recordingId: string;
    scenarioId: string;
    mode: ExperimentMode;
    speed?: number;
  }) => Promise<void>;
  startExperiment: () => Promise<void>;
  pauseExperiment: () => Promise<void>;
  resumeExperiment: () => Promise<void>;
  stopExperiment: () => Promise<void>;
  resetExperiment: () => Promise<void>;
  refreshReport: () => Promise<void>;
  refreshPolicy: () => Promise<void>;

  createIntent: (input: {
    targetId: string;
    intentType: IntentType;
    durationSeconds: number;
    reason: string;
  }) => Promise<void>;
  cancelIntent: (intentId: string) => Promise<void>;
  correctFlow: (flowId: string, trafficClass: TrafficClass | null) => Promise<void>;

  attachTo: (experimentId: string) => void;
  disconnect: () => void;
  ingest: (event: EventEnvelope) => void;
  clearActionError: () => void;
}

let socket: WebSocket | null = null;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
let reconnectAttempts = 0;
let cueCounter = 0;
// Flow rates change every tick but the server publishes a flow only when it is
// first detected, so the flow list is re-read from the server at this interval
// while a run produces snapshots.
const FLOW_REFRESH_MS = 2000;
let lastFlowRefresh = 0;
let flowRefreshInFlight = false;

/**
 * Put each flow on its device in the topology.
 *
 * Laboratory recordings name a flow's device after the flow ("call" for
 * "call-down") because the agent reports no device. The scenario definition
 * says which device each planned flow belongs to, so that is used whenever the
 * reported device is not in the topology. Nothing else about the flow changes.
 */
export function placeFlow(
  flow: FlowState,
  topology: Topology | null,
  scenario: ScenarioDefinition | undefined,
): FlowState {
  const devices = topology?.devices ?? [];
  if (devices.length === 0 || devices.some((d) => d.device_id === flow.device_id)) return flow;
  const planned = scenario?.flows?.find((f) => f.flow_id === flow.flow_id)?.device_id;
  const device = planned ? devices.find((d) => d.device_id === planned) : undefined;
  return device ? { ...flow, device_id: device.device_id, device_label: device.label } : flow;
}

function currentScenario(state: {
  experiment: ExperimentState | null;
  scenarios: ScenarioDefinition[];
}): ScenarioDefinition | undefined {
  const id = state.experiment?.config.scenario_id;
  return state.scenarios.find((s) => s.scenario_id === id);
}

function flowMap(
  flows: FlowState[],
  state: { topology: Topology | null; experiment: ExperimentState | null; scenarios: ScenarioDefinition[] },
): Record<string, FlowState> {
  const scenario = currentScenario(state);
  return Object.fromEntries(
    flows.map((f) => [f.flow_id, placeFlow(f, state.topology, scenario)]),
  );
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return String(error);
}

function pushCue(cues: SceneCue[], cue: Omit<SceneCue, 'id' | 'at'>): SceneCue[] {
  cueCounter += 1;
  const next = [...cues, { ...cue, id: `cue-${cueCounter}`, at: Date.now() }];
  return next.slice(-24);
}

const initialRoute = typeof window === 'undefined' ? { page: 'start' as const, section: 'traffic' as const } : parseLocation();

export const useQoSenseStore = create<QoSenseState>((set, get) => ({
  connection: 'idle',
  connectionError: null,
  droppedEvents: 0,
  bootstrapped: false,
  bootstrapError: null,

  system: null,
  scenarios: [],
  recordings: [],
  topology: null,

  experiment: null,
  experiments: [],
  report: null,
  busy: false,
  pendingAction: null,
  pendingRecordingId: null,
  actionError: null,

  snapshot: null,
  series: [],
  flows: {},
  classifications: {},
  featureWindows: {},
  prediction: null,

  evaluationInputs: null,
  proposal: null,
  lastEnforcement: null,
  lastVerification: null,
  policyHistory: [],
  intents: [],

  events: [],
  cues: [],

  page: initialRoute.page,
  detailsSection: initialRoute.section,
  settingsOpen: false,
  selectedFlowId: null,
  selectedDeviceId: null,
  prefer2D: storedPrefer2D(),
  webglFailed: false,

  // ---------------------------------------------------------------- setup

  bootstrap: async () => {
    try {
      const [system, scenarios, experiments] = await Promise.all([
        api.systemStatus(),
        api.scenarios(),
        api.listExperiments(),
      ]);
      set({ system, scenarios, experiments, bootstrapped: true, bootstrapError: null });
      void get().loadRecordings();

      const active = system.active_experiment_id;
      if (active) {
        set({ experiment: system.experiment });
        get().attachTo(active);
        await Promise.allSettled([
          api.topology(active).then((topology) => set({ topology })),
          api.flows(active).then((flows) =>
            set({ flows: flowMap(flows, get()) }),
          ),
          get().refreshPolicy(),
        ]);
      }
    } catch (error) {
      set({ bootstrapError: errorMessage(error), bootstrapped: true });
    }
  },

  loadRecordings: async () => {
    try {
      set({ recordings: await api.recordings() });
    } catch {
      // Recordings are optional: a backend without any simply offers no replay.
      set({ recordings: [] });
    }
  },

  setPage: (target, section) => {
    const route = resolveTarget(target, section ?? get().detailsSection);
    if (route.openSettings) {
      set({ settingsOpen: true });
      return;
    }
    pushRoute(route.page, route.section);
    set({ page: route.page, detailsSection: route.section });
  },
  syncFromLocation: () => {
    const route = parseLocation();
    set({ page: route.page, detailsSection: route.section });
  },
  setSettingsOpen: (settingsOpen) => set({ settingsOpen }),
  selectFlow: (selectedFlowId) => set({ selectedFlowId }),
  selectDevice: (selectedDeviceId) => set({ selectedDeviceId }),
  setPrefer2D: (prefer2D) => {
    try {
      window.localStorage.setItem(PREFER_2D_KEY, String(prefer2D));
    } catch {
      // Private browsing can refuse storage; the choice then lasts for this visit.
    }
    set({ prefer2D });
  },
  // Idempotent: repeated reports must not keep producing store updates.
  reportWebglFailure: () => {
    if (!get().webglFailed) set({ webglFailed: true });
  },
  clearActionError: () => set({ actionError: null }),

  // ----------------------------------------------------------- experiment

  createExperiment: async (request) => {
    set({ busy: true, pendingAction: 'create', actionError: null });
    try {
      const experiment = await api.createExperiment(request);
      const id = experiment.config.experiment_id;
      const [topology, experiments] = await Promise.all([
        api.topology(id),
        api.listExperiments(),
      ]);
      set({
        experiment,
        experiments,
        topology,
        report: null,
        snapshot: null,
        series: [],
        flows: {},
        classifications: {},
        featureWindows: {},
        prediction: null,
        evaluationInputs: null,
        proposal: null,
        lastEnforcement: null,
        lastVerification: null,
        policyHistory: [],
        intents: [],
        events: [],
        cues: [],
        droppedEvents: 0,
        selectedFlowId: null,
      });
      get().attachTo(id);
      return experiment;
    } catch (error) {
      set({ actionError: errorMessage(error) });
      return null;
    } finally {
      set({ busy: false, pendingAction: null });
    }
  },

  playRecording: async ({ recordingId, scenarioId, mode, speed = 2 }) => {
    // The person asked to watch, so going to the Run page is what they expect.
    get().setPage('run');
    set({ pendingRecordingId: recordingId });
    try {
      const created = await get().createExperiment({
        scenario_id: scenarioId,
        mode,
        data_mode: 'REPLAY',
        recording_id: recordingId,
        replay_speed: speed,
      });
      if (created) await get().startExperiment();
    } finally {
      set({ pendingRecordingId: null });
    }
  },

  startExperiment: async () => {
    const id = get().experiment?.config.experiment_id;
    if (!id) return;
    set({ busy: true, pendingAction: 'start', actionError: null });
    try {
      set({ experiment: await api.startExperiment(id) });
      get().attachTo(id);
    } catch (error) {
      set({ actionError: errorMessage(error) });
    } finally {
      set({ busy: false, pendingAction: null });
    }
  },

  pauseExperiment: async () => {
    const id = get().experiment?.config.experiment_id;
    if (!id) return;
    set({ busy: true, pendingAction: 'pause', actionError: null });
    try {
      set({ experiment: await api.pauseExperiment(id) });
    } catch (error) {
      set({ actionError: errorMessage(error) });
    } finally {
      set({ busy: false, pendingAction: null });
    }
  },

  resumeExperiment: async () => {
    const id = get().experiment?.config.experiment_id;
    if (!id) return;
    set({ busy: true, pendingAction: 'resume', actionError: null });
    try {
      set({ experiment: await api.resumeExperiment(id) });
    } catch (error) {
      set({ actionError: errorMessage(error) });
    } finally {
      set({ busy: false, pendingAction: null });
    }
  },

  stopExperiment: async () => {
    const id = get().experiment?.config.experiment_id;
    if (!id) return;
    set({ busy: true, pendingAction: 'stop', actionError: null });
    try {
      set({ experiment: await api.stopExperiment(id) });
      await get().refreshReport();
    } catch (error) {
      set({ actionError: errorMessage(error) });
    } finally {
      set({ busy: false, pendingAction: null });
    }
  },

  resetExperiment: async () => {
    const id = get().experiment?.config.experiment_id;
    if (!id) return;
    set({ busy: true, pendingAction: 'reset', actionError: null });
    try {
      const experiment = await api.resetExperiment(id);
      const nextId = experiment.config.experiment_id;
      set({
        experiment,
        report: null,
        snapshot: null,
        series: [],
        flows: {},
        classifications: {},
        featureWindows: {},
        prediction: null,
        evaluationInputs: null,
        proposal: null,
        lastEnforcement: null,
        lastVerification: null,
        policyHistory: [],
        intents: [],
        events: [],
        cues: [],
        droppedEvents: 0,
        experiments: await api.listExperiments(),
      });
      get().attachTo(nextId);
    } catch (error) {
      set({ actionError: errorMessage(error) });
    } finally {
      set({ busy: false, pendingAction: null });
    }
  },

  refreshReport: async () => {
    const id = get().experiment?.config.experiment_id;
    if (!id) return;
    try {
      set({ report: await api.report(id) });
    } catch (error) {
      set({ actionError: errorMessage(error) });
    }
  },

  refreshPolicy: async () => {
    const id = get().experiment?.config.experiment_id;
    if (!id) return;
    try {
      const view = await api.currentPolicy(id);
      set({
        proposal: view.current_proposal ?? get().proposal,
        prediction: view.predicted_congestion,
        policyHistory: view.history,
        intents: view.active_intents,
      });
    } catch {
      // A policy view is optional context; failing to fetch it must not break
      // the page that asked for it.
    }
  },

  // --------------------------------------------------------------- intent

  createIntent: async (input) => {
    const id = get().experiment?.config.experiment_id ?? null;
    set({ busy: true, pendingAction: 'intent', actionError: null });
    try {
      await api.createIntent({
        target_type: 'DEVICE',
        target_id: input.targetId,
        intent_type: input.intentType,
        duration_seconds: input.durationSeconds,
        reason: input.reason,
        experiment_id: id,
      });
      await get().refreshPolicy();
    } catch (error) {
      set({ actionError: errorMessage(error) });
    } finally {
      set({ busy: false, pendingAction: null });
    }
  },

  cancelIntent: async (intentId) => {
    const id = get().experiment?.config.experiment_id ?? null;
    set({ busy: true, pendingAction: 'intent', actionError: null });
    try {
      await api.cancelIntent(intentId, id);
      await get().refreshPolicy();
    } catch (error) {
      set({ actionError: errorMessage(error) });
    } finally {
      set({ busy: false, pendingAction: null });
    }
  },

  correctFlow: async (flowId, trafficClass) => {
    const id = get().experiment?.config.experiment_id ?? null;
    if (!id) return;
    set({ busy: true, pendingAction: 'correct', actionError: null });
    try {
      if (trafficClass === null) {
        await api.cancelCorrection(id, flowId);
      } else {
        await api.correctFlow(id, flowId, trafficClass, 'Corrected from the flow table');
      }
      const flows = await api.flows(id);
      set({ flows: flowMap(flows, get()) });
    } catch (error) {
      set({ actionError: errorMessage(error) });
    } finally {
      set({ busy: false, pendingAction: null });
    }
  },

  // ------------------------------------------------------------ streaming

  attachTo: (experimentId) => {
    get().disconnect();
    set({ connection: 'connecting', connectionError: null });

    const open = () => {
      const next = new WebSocket(experimentSocketUrl(experimentId));
      socket = next;

      next.onopen = () => {
        reconnectAttempts = 0;
        set({ connection: 'open', connectionError: null });
      };

      next.onmessage = (message) => {
        let parsed: unknown;
        try {
          parsed = JSON.parse(message.data as string);
        } catch {
          return;
        }
        if (!parsed || typeof parsed !== 'object') return;
        if ((parsed as { type?: string }).type === 'keepalive') {
          const dropped = (parsed as { dropped?: number }).dropped ?? 0;
          if (dropped > get().droppedEvents) set({ droppedEvents: dropped });
          return;
        }
        get().ingest(parsed as EventEnvelope);
      };

      next.onerror = () => {
        set({ connection: 'error', connectionError: 'The event stream reported an error.' });
      };

      next.onclose = () => {
        if (socket !== next) return;
        socket = null;
        set({ connection: 'closed' });
        // Back off up to roughly eight seconds, then keep retrying at that
        // interval so a restarted backend is picked up without a page reload.
        reconnectAttempts += 1;
        const delay = Math.min(8000, 400 * 2 ** Math.min(reconnectAttempts, 5));
        reconnectTimer = setTimeout(open, delay);
      };
    };

    open();
  },

  disconnect: () => {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    reconnectAttempts = 0;
    if (socket) {
      const closing = socket;
      socket = null;
      closing.onclose = null;
      closing.close();
    }
    set({ connection: 'idle' });
  },

  // -------------------------------------------------------------- ingest

  ingest: (event) => {
    const state = get();
    // A reconnect can deliver an event this client already holds. Applying it
    // twice would duplicate the timeline and repeat its scene cue.
    if (event.type !== 'metrics.snapshot' && state.events.some((e) => e.event_id === event.event_id)) {
      return;
    }
    const patch: Partial<QoSenseState> = {};

    // Metrics snapshots are high frequency and carry no narrative, so they are
    // kept out of the event timeline.
    if (event.type !== 'metrics.snapshot') {
      patch.events = [...state.events, event].slice(-EVENT_LIMIT);
    }

    switch (event.type) {
      case 'metrics.snapshot': {
        const snapshot = event.payload as unknown as MetricsSnapshot;
        patch.snapshot = snapshot;
        patch.series = [...state.series, snapshot].slice(-SERIES_LIMIT);
        // The experiment record is fetched once; the snapshot carries the clock.
        const running = state.experiment;
        const current = running !== null && running.config.experiment_id === event.experiment_id;
        if (current) {
          patch.experiment = {
            ...running,
            elapsed_seconds: Math.max(running.elapsed_seconds, snapshot.elapsed_seconds),
          };
        }
        const now = Date.now();
        if (current && !flowRefreshInFlight && now - lastFlowRefresh >= FLOW_REFRESH_MS) {
          lastFlowRefresh = now;
          flowRefreshInFlight = true;
          const id = event.experiment_id;
          api
            .flows(id)
            .then((flows) => {
              if (get().experiment?.config.experiment_id === id) set({ flows: flowMap(flows, get()) });
            })
            .catch(() => {
              // A missed refresh is replaced by the next one.
            })
            .finally(() => {
              flowRefreshInFlight = false;
            });
        }
        break;
      }

      case 'flow.detected': {
        const flow = placeFlow(
          event.payload as unknown as FlowState,
          state.topology,
          currentScenario(state),
        );
        patch.flows = { ...state.flows, [flow.flow_id]: flow };
        break;
      }

      case 'flow.classified': {
        const payload = event.payload as unknown as {
          window: FlowFeatureWindow;
          classification: ClassificationResult;
        };
        patch.classifications = {
          ...state.classifications,
          [payload.classification.flow_id]: payload.classification,
        };
        // Show the new class at once rather than at the next flow refresh.
        const known = state.flows[payload.classification.flow_id];
        if (known && known.classification_source !== 'USER_CORRECTION') {
          patch.flows = {
            ...state.flows,
            [known.flow_id]: {
              ...known,
              traffic_class: payload.classification.predicted_class,
              classification_source: payload.classification.source,
              confidence: payload.classification.calibrated_confidence,
            },
          };
        }
        patch.featureWindows = {
          ...state.featureWindows,
          [payload.window.flow_id]: payload.window,
        };
        patch.cues = pushCue(state.cues, {
          kind: 'classified',
          flowId: payload.classification.flow_id,
        });
        break;
      }

      case 'congestion.predicted': {
        patch.prediction = event.payload as unknown as CongestionPrediction;
        break;
      }

      case 'policy.evaluating': {
        patch.evaluationInputs = event.payload as unknown as PolicyEvaluationInputs;
        break;
      }

      case 'policy.proposed':
      case 'policy.rejected': {
        const proposal = event.payload as unknown as PolicyProposal;
        patch.proposal = proposal;
        patch.policyHistory = [
          ...state.policyHistory.filter((e) => e.proposal.policy_id !== proposal.policy_id),
          { proposal, enforcement: null, verification: null },
        ].slice(-80);
        break;
      }

      case 'policy.applied': {
        const enforcement = event.payload as unknown as EnforcementResult;
        patch.lastEnforcement = enforcement;
        patch.policyHistory = state.policyHistory.map((entry) =>
          entry.proposal.policy_id === enforcement.policy_id
            ? { ...entry, enforcement }
            : entry,
        );
        patch.cues = pushCue(state.cues, { kind: 'policy' });
        break;
      }

      case 'verification.completed': {
        const verification = event.payload as unknown as VerificationResult;
        patch.lastVerification = verification;
        patch.policyHistory = state.policyHistory.map((entry) =>
          entry.proposal.policy_id === verification.policy_id
            ? { ...entry, verification }
            : entry,
        );
        break;
      }

      case 'rollback.completed': {
        patch.cues = pushCue(state.cues, { kind: 'rollback' });
        break;
      }

      case 'packet.loss_observed': {
        patch.cues = pushCue(state.cues, { kind: 'loss' });
        break;
      }

      case 'intent.updated': {
        const lease = event.payload as unknown as IntentLease;
        const others = state.intents.filter((i) => i.intent_id !== lease.intent_id);
        patch.intents = lease.status === 'ACTIVE' ? [...others, lease] : others;
        break;
      }

      case 'experiment.status':
      case 'experiment.completed': {
        const payload = event.payload as { state?: ExperimentState; status?: string };
        if (payload.state) patch.experiment = payload.state;
        else if (payload.status && state.experiment) {
          patch.experiment = {
            ...state.experiment,
            status: payload.status as ExperimentState['status'],
          };
        }
        if (event.type === 'experiment.completed') {
          const report = (event.payload as { report?: ExperimentReport }).report;
          if (report) patch.report = report;
        }
        break;
      }

      default:
        break;
    }

    set(patch);
  },
}));

// --------------------------------------------------------------- selectors
//
// A selector that builds a new array or object on every call breaks the
// reference check `useSyncExternalStore` performs during render, which sends
// React into a re-render loop. Selectors that derive a collection are
// therefore wrapped in `useShallow` at the call site, and the ones that can
// return "nothing" hand back a shared constant rather than a fresh literal.

const NO_MODELS: ModelStatus[] = [];

export function selectFlowList(state: QoSenseState): FlowState[] {
  return Object.values(state.flows).sort((a, b) => a.flow_id.localeCompare(b.flow_id));
}

export function selectModels(state: QoSenseState): ModelStatus[] {
  return state.system?.models ?? NO_MODELS;
}

export function selectClassDemand(state: QoSenseState): Record<TrafficClass, number> {
  const totals = {} as Record<TrafficClass, number>;
  for (const flow of Object.values(state.flows)) {
    const mbps = (flow.bytes_per_second * 8) / 1_000_000;
    totals[flow.traffic_class] = (totals[flow.traffic_class] ?? 0) + mbps;
  }
  return totals;
}

export function selectModeAvailability(
  state: QoSenseState,
  mode: ExperimentMode,
): { degraded: boolean; detail: string } | null {
  const found = state.system?.modes.find((m) => m.mode === mode);
  return found ? { degraded: found.degraded, detail: found.detail } : null;
}

export function selectIsRunning(state: QoSenseState): boolean {
  return state.experiment?.status === 'RUNNING';
}
