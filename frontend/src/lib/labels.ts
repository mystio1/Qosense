/**
 * Plain-language names for the codes the backend sends.
 *
 * The backend speaks in stable codes (PROTECT_INTERACTIVE,
 * VIOLATION_MIN_HOLD_NOT_SATISFIED, MODEL_NOT_READY) so logs and tests can
 * match them exactly. People reading the dashboard get these names instead.
 * The raw code stays available as a tooltip. An unknown code falls back to a
 * readable version of itself, never to an invented meaning.
 */

import { humanise } from './format';

export const PROFILE_LABEL: Record<string, string> = {
  KEEP_CURRENT: 'Keep current settings',
  PROTECT_INTERACTIVE: 'Protect calls and games',
  LIMIT_BULK: 'Limit large downloads',
  REBALANCE_CLASSES: 'Rebalance all classes',
  CONSERVATIVE_SAFE: 'Known-safe profile',
};

export const PROFILE_BLURB: Record<string, string> = {
  KEEP_CURRENT: 'Leave the installed traffic shaping as it is.',
  PROTECT_INTERACTIVE:
    'Give calls and games a guaranteed share and a short queue; downloads use what is left.',
  LIMIT_BULK: 'Cap large downloads so they cannot fill the queue.',
  REBALANCE_CLASSES: 'Share capacity between every active class in proportion to demand.',
  CONSERVATIVE_SAFE: 'A fixed, tested profile used when the controller cannot decide safely.',
};

const CODE_LABEL: Record<string, string> = {
  // Why the policy engine chose what it chose
  ADDED_DELAY_ABOVE_TARGET: 'Delay above the 30 ms target',
  ADDED_DELAY_APPROACHING_TARGET: 'Delay approaching the target',
  QUEUE_OCCUPANCY_HIGH: 'Queue more than half full',
  PACKET_LOSS_OBSERVED: 'Packet loss measured',
  BULK_FLOW_PRESENT: 'A large download is active',
  DELAY_SENSITIVE_FLOW_PRESENT: 'A call or game is active',
  CLASS_EVIDENCE_INSUFFICIENT: 'Not enough traffic evidence yet',
  CONGESTION_PREDICTION_UNAVAILABLE: 'No congestion prediction',
  CONGESTION_RISK_ELEVATED: 'Congestion predicted',
  CONGESTION_ALARM: 'Model 2 alarm: congestion expected',
  PREEMPTIVE_SWITCH: 'Early switch before congestion',
  USER_INTENT_ACTIVE: 'A user priority request is active',
  CAPACITY_ESTIMATE_UNRELIABLE: 'Capacity estimate not reliable yet',
  CURRENT_PROFILE_REFRESHED_TO_CAPACITY: 'Rates refreshed to the new capacity',
  NO_ELIGIBLE_CANDIDATE: 'No option passed the hard limits',
  RETAINING_CURRENT_SAFE_STATE: 'Keeping the current safe state',

  // Hard constraints that rule a candidate out
  VIOLATION_MIN_HOLD_NOT_SATISFIED: 'Too soon after the last change',
  VIOLATION_BULK_MINIMUM_SERVICE: 'Would starve downloads',
  VIOLATION_CAPACITY_ESTIMATE_UNRELIABLE: 'Capacity estimate not reliable',
  VIOLATION_CLASS_EVIDENCE_INSUFFICIENT: 'Not enough traffic evidence',
  VIOLATION_FLOORS_EXCEED_CAPACITY: 'Guarantees exceed capacity',
  VIOLATION_FLOOR_ABOVE_CEILING: 'A guarantee above its cap',
  VIOLATION_NO_BULK_FLOW_TO_LIMIT: 'No download to limit',

  // Why a model gave no answer
  MODEL_NOT_READY: 'No trained model has passed its tests yet',
  NOT_USED_IN_THIS_MODE: 'Not used in this mode',
  TRAINED_ON_LABORATORY_DATA_ONLY: 'Runs on live laboratory data only',
  NO_MEASUREMENT_YET: 'Waiting for the first measurement',
  INVALID_FEATURES: 'Flow features were incomplete',
  MODEL_1_ACCEPTED: 'Model 1, confident',
};

/** A readable name for a backend code. */
export function readable(code: string | null | undefined): string {
  if (!code) return '—';
  if (CODE_LABEL[code]) return CODE_LABEL[code];
  if (code.startsWith('SELECTED_')) {
    const profile = code.slice('SELECTED_'.length);
    return `Chose: ${PROFILE_LABEL[profile] ?? humanise(profile)}`;
  }
  const low = /^LOW_CONFIDENCE_([\d.]+)$/.exec(code);
  if (low) return `Model 1 unsure (${Math.round(Number(low[1]) * 100)}%), treated as unknown`;
  if (code.startsWith('RULE_')) return `Rule: ${humanise(code.slice('RULE_'.length))}`;
  return humanise(code);
}

export function profileLabel(profile: string | null | undefined): string {
  if (!profile) return '—';
  return PROFILE_LABEL[profile] ?? humanise(profile);
}

const MODEL_STATE_LABEL: Record<string, string> = {
  READY: 'Ready',
  NOT_CONFIGURED: 'Not trained yet',
  TRAINING: 'Training',
  FAILED: 'Failed to load',
  DISABLED: 'Disabled',
};

export function modelStateLabel(state: string | null | undefined): string {
  if (!state) return 'Unknown';
  return MODEL_STATE_LABEL[state] ?? humanise(state);
}
