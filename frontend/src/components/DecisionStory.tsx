/**
 * The decision chain in one row: what QoSense saw, how it sorted the traffic,
 * what it predicted, what it chose, whether the Safety Guard allowed it,
 * where it was applied and what the measurement said afterwards.
 *
 * Every line is derived from a value the backend sent. A step with nothing to
 * report says so ("Waiting…", "Not used in this mode") instead of showing a
 * plausible example.
 */

import type {
  ClassificationResult,
  CongestionPrediction,
  EnforcementResult,
  ExperimentState,
  FlowState,
  PolicyProposal,
  VerificationResult,
} from '@/api/types';
import { num } from '@/lib/format';
import { profileLabel, readable } from '@/lib/labels';
import { modeInfo } from '@/lib/modes';
import { useQoSenseStore } from '@/store/useQoSenseStore';

type Tone = 'success' | 'warning' | 'critical' | 'info' | 'muted';

interface Step {
  title: string;
  status: string;
  detail: string;
  tone: Tone;
}

function detectStep(flows: FlowState[]): Step {
  // Every flow seen in this run, the same set the Classify step counts. A
  // stream between bursts is still a flow, so "sending now" is shown apart.
  if (flows.length === 0) {
    return { title: 'Detect', status: 'Waiting for traffic', detail: 'No flow seen yet.', tone: 'muted' };
  }
  const devices = new Set(flows.map((f) => f.device_id)).size;
  const sending = flows.filter((f) => f.packets_per_second > 0).length;
  return {
    title: 'Detect',
    status: `${flows.length} flows on ${devices} devices`,
    detail: `${sending} sending right now. Seen from packet sizes and timing only; no content is read.`,
    tone: 'info',
  };
}

function classifyStep(flows: FlowState[], classifications: Record<string, ClassificationResult>): Step {
  const results = flows.map((f) => classifications[f.flow_id]).filter(Boolean);
  if (results.length === 0) {
    return {
      title: 'Classify',
      status: 'Collecting evidence',
      detail: 'A flow is classified once a 2 second feature window is complete.',
      tone: 'muted',
    };
  }
  const known = results.filter((r) => r.predicted_class !== 'UNKNOWN').length;
  const byModel = results.filter((r) => r.source === 'MODEL_1').length;
  const byRules = results.filter((r) => r.source === 'DETERMINISTIC_RULES').length;
  const source = byModel > 0 ? 'Model 1 (machine learning)' : byRules > 0 ? 'fixed rules' : 'safe fallback';
  return {
    title: 'Classify',
    status: `${known} of ${results.length} flows sorted`,
    detail: `By ${source}. Unsure flows stay "unknown".`,
    tone: known > 0 ? 'success' : 'warning',
  };
}

function predictStep(prediction: CongestionPrediction | null): Step {
  if (!prediction || prediction.risk_band === 'UNAVAILABLE') {
    return {
      title: 'Predict',
      status: prediction ? readable(prediction.reason) : 'No prediction',
      detail: 'Model 2 forecasts congestion a few seconds ahead.',
      tone: 'muted',
    };
  }
  const p = prediction.congestion_probability;
  const band = prediction.risk_band;
  return {
    title: 'Predict',
    status: `${band === 'HIGH' ? 'Alarm' : band === 'ELEVATED' ? 'Elevated risk' : 'Low risk'}${
      p === null ? '' : ` (${Math.round(p * 100)}%)`
    }`,
    detail: `Chance of congestion in the next ${num(prediction.prediction_horizon_seconds, 0)} s.`,
    tone: band === 'HIGH' ? 'critical' : band === 'ELEVATED' ? 'warning' : 'success',
  };
}

function decideStep(proposal: PolicyProposal | null, experiment: ExperimentState | null): Step {
  if (!proposal) {
    return {
      title: 'Decide',
      status: experiment?.config.mode === 'NO_QOS' ? 'Never shapes in Mode 1' : 'No decision yet',
      detail: 'Scores each option on delay, download progress, fairness and churn.',
      tone: 'muted',
    };
  }
  const why = proposal.reason_codes.find((c) => !c.startsWith('SELECTED_'));
  return {
    title: 'Decide',
    status: profileLabel(proposal.profile),
    detail: proposal.preemptive
      ? 'Early switch: Model 2 expected congestion.'
      : why
        ? `Because: ${readable(why).toLowerCase()}.`
        : 'Lowest-cost option.',
    tone: proposal.preemptive ? 'warning' : 'info',
  };
}

function safetyStep(proposal: PolicyProposal | null): Step {
  const safety = proposal?.safety;
  if (!safety) {
    return { title: 'Safety check', status: 'Not run yet', detail: 'Every decision is checked before it is applied.', tone: 'muted' };
  }
  if (safety.accepted) {
    return {
      title: 'Safety check',
      status: `Passed ${safety.checks.length} of ${safety.checks.length} checks`,
      detail: 'Capacity, minimum service, rate of change, hold time and rollback.',
      tone: 'success',
    };
  }
  return {
    title: 'Safety check',
    status: 'Blocked',
    detail: `${safety.rejection_reasons.map(readable).join(', ')}. The previous safe state is kept.`,
    tone: 'critical',
  };
}

function applyStep(enforcement: EnforcementResult | null): Step {
  if (!enforcement) {
    return { title: 'Apply', status: 'Nothing installed', detail: 'No traffic shaping is active.', tone: 'muted' };
  }
  if (enforcement.data_mode === 'REPLAY') {
    return {
      title: 'Apply',
      status: 'Recorded install',
      detail: 'What the Linux laboratory installed and read back at recording time.',
      tone: 'info',
    };
  }
  switch (enforcement.status) {
    case 'APPLIED':
      return {
        title: 'Apply',
        status: 'Installed on Linux',
        detail: enforcement.read_back?.matches_intent
          ? 'Kernel state read back and matches the plan.'
          : 'Kernel state read back.',
        tone: 'success',
      };
    case 'SIMULATED':
      return {
        title: 'Apply',
        status: 'Applied to the simulator',
        detail: 'Simulation only. No real network was changed.',
        tone: 'warning',
      };
    default:
      return {
        title: 'Apply',
        status: 'Not applied',
        detail: enforcement.error ?? 'Enforcement did not succeed.',
        tone: 'critical',
      };
  }
}

function verifyStep(verification: VerificationResult | null): Step {
  if (!verification) {
    return { title: 'Verify', status: 'Waiting', detail: 'Delay is re-measured after each change.', tone: 'muted' };
  }
  const before = verification.before_added_delay_ms;
  const after = verification.after_added_delay_ms;
  const delay =
    before !== null && after !== null
      ? `Added delay ${num(before, 1)} → ${num(after, 1)} ms.`
      : 'Delay could not be compared.';
  const outcome = verification.outcome;
  return {
    title: 'Verify',
    status:
      outcome === 'ACCEPTABLE'
        ? 'Kept: it worked'
        : outcome === 'DEGRADED'
          ? 'Made it worse: undone'
          : outcome === 'PENDING'
            ? 'Measuring'
            : 'Kept, check too short',
    detail:
      outcome === 'INCONCLUSIVE'
        ? `${delay} Too few measurements to judge, so the change stays until the next check.`
        : delay,
    tone: outcome === 'ACCEPTABLE' ? 'success' : outcome === 'DEGRADED' ? 'critical' : 'warning',
  };
}

export function DecisionStory({ flows }: { flows: FlowState[] }) {
  const experiment = useQoSenseStore((s) => s.experiment);
  const classifications = useQoSenseStore((s) => s.classifications);
  const prediction = useQoSenseStore((s) => s.prediction);
  const proposal = useQoSenseStore((s) => s.proposal);
  const enforcement = useQoSenseStore((s) => s.lastEnforcement);
  const verification = useQoSenseStore((s) => s.lastVerification);
  const setPage = useQoSenseStore((s) => s.setPage);

  if (!experiment) {
    return (
      <section className="story story--empty" aria-label="How QoSense works">
        <div>
          <div className="story__heading">No run yet</div>
          <p className="story__lead">
            Pick a scenario and press <strong>Start</strong>. QoSense then detects each flow,
            sorts it, decides a traffic-shaping profile, checks it for safety, applies it and
            measures whether it helped. Every step below updates live.
          </p>
        </div>
        <button type="button" className="btn btn--primary" onClick={() => setPage('experiments')}>
          Choose a scenario
        </button>
      </section>
    );
  }

  const steps = [
    detectStep(flows),
    classifyStep(flows, classifications),
    predictStep(prediction),
    decideStep(proposal, experiment),
    safetyStep(proposal),
    applyStep(enforcement),
    verifyStep(verification),
  ];
  const mode = modeInfo(experiment.config.mode);

  return (
    <section className="story" aria-label="How QoSense is handling the network right now">
      <div className="story__head">
        <span className="story__heading">How QoSense is handling the network right now</span>
        <span className="small faint">
          {mode?.label ?? experiment.config.mode} · {experiment.config.scenario_name}
        </span>
      </div>
      <ol className="story__steps">
        {steps.map((step, index) => (
          <li key={step.title} className={`story__step story__step--${step.tone}`}>
            <span className="story__num" aria-hidden="true">
              {index + 1}
            </span>
            <span className="story__title">{step.title}</span>
            <span className="story__status">{step.status}</span>
            <span className="story__detail">{step.detail}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}
