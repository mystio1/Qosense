/**
 * One naming of the comparison modes, used on every page: the four QoSense
 * modes plus three baselines that answer "why not just turn on what routers
 * already ship?": fixed FQ-CoDel, fixed CAKE, and CAKE with cake-autorate.
 *
 * The names match the published results (docs/RESULTS.md) so a reader can
 * move between the dashboard and the report without translating.
 */

import type { ExperimentMode } from '@/api/types';

export interface ModeInfo {
  id: ExperimentMode;
  /** "Mode 3". */
  number: string;
  /** "Model 1 classifier". Fits a narrow card. */
  short: string;
  /** "Mode 3 · Model 1 classifier". */
  label: string;
  /** One plain sentence on what the mode does. */
  blurb: string;
  /** Runs only on the laboratory link (LIVE): the simulator has no model of it. */
  liveOnly?: boolean;
}

export const MODES: ModeInfo[] = [
  {
    id: 'NO_QOS',
    number: 'Mode 1',
    short: 'No QoS',
    label: 'Mode 1 · No QoS',
    blurb: 'Reference condition. QoSense measures the network and never changes it.',
  },
  {
    id: 'FIXED_SHAPING',
    number: 'Baseline',
    short: 'Fixed FQ-CoDel',
    label: 'Baseline · Fixed FQ-CoDel',
    blurb:
      'What a good router setting does on its own: every flow shares one fair queue (FQ-CoDel) at 95% of the plan rate, set once and never changed. No classification, no adaptation.',
  },
  {
    id: 'FIXED_CAKE',
    number: 'Baseline',
    short: 'Fixed CAKE',
    label: 'Baseline · Fixed CAKE',
    blurb:
      'The smart queue many home routers ship (CAKE), at 95% of the plan rate, set once and never changed. No classification, no adaptation. Laboratory only.',
    liveOnly: true,
  },
  {
    id: 'ADAPTIVE_CAKE',
    number: 'Baseline',
    short: 'CAKE + autorate',
    label: 'Baseline · CAKE + autorate',
    blurb:
      'CAKE whose rate the open-source cake-autorate script moves up and down from its own delay pings. The established adaptive answer, with no classification. Laboratory only.',
    liveOnly: true,
  },
  {
    id: 'TRADITIONAL_ADAPTIVE',
    number: 'Mode 2',
    short: 'Rule-based QoS',
    label: 'Mode 2 · Rule-based QoS',
    blurb:
      'Fixed rules sort the traffic. Same capacity estimator, policy engine and verifier as Modes 3 and 4.',
  },
  {
    id: 'CLASSIFIER_ONLY',
    number: 'Mode 3',
    short: 'Model 1 classifier',
    label: 'Mode 3 · Model 1 classifier',
    blurb:
      'The Model 1 machine-learning classifier sorts the traffic instead of the rules. Everything else is unchanged.',
  },
  {
    id: 'FULL_QOSENSE',
    number: 'Mode 4',
    short: 'Models 1 + 2',
    label: 'Mode 4 · Models 1 + 2',
    blurb:
      'Experimental. Adds Model 2, which tries to predict congestion a few seconds ahead so protection can start early. The Results page shows whether it helps.',
  },
];

export function modeInfo(mode: ExperimentMode | string | null | undefined): ModeInfo | null {
  return MODES.find((m) => m.id === mode) ?? null;
}

/** The full label, or the raw value when the mode is unknown to this build. */
export function modeLabel(mode: ExperimentMode | string | null | undefined): string {
  return modeInfo(mode)?.label ?? (mode ? String(mode) : '—');
}
