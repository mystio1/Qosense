/**
 * Semantic colours.
 *
 * Traffic class colours are fixed by `docs/UI_SPEC.md` and mean the same thing
 * on every page and in the three-dimensional scene. Bronze is the brand accent
 * and is never substituted for a class colour.
 */

import type {
  CongestionState,
  DataMode,
  DataQuality,
  EventSeverity,
  ModelState,
  TrafficClass,
} from '@/api/types';

export const CLASS_COLOR: Record<TrafficClass, string> = {
  INTERACTIVE: '#49c6d1',
  GAMING_LIKE: '#a58acb',
  STREAMING_LIKE: '#e59a4d',
  BULK: '#669fc2',
  WEB_VOICE: '#58b99d',
  UNKNOWN: '#748682',
};

export const CLASS_LABEL: Record<TrafficClass, string> = {
  INTERACTIVE: 'Interactive',
  GAMING_LIKE: 'Gaming',
  STREAMING_LIKE: 'Streaming',
  BULK: 'Bulk download',
  WEB_VOICE: 'Web / voice',
  UNKNOWN: 'Unknown',
};

export const CLASS_ORDER: TrafficClass[] = [
  'INTERACTIVE',
  'GAMING_LIKE',
  'STREAMING_LIKE',
  'BULK',
  'WEB_VOICE',
  'UNKNOWN',
];

export const THEME = {
  bronze: '#c69a5b',
  champagne: '#e7ece7',
  success: '#58b99d',
  warning: '#e59a4d',
  critical: '#d65c54',
  info: '#49c6d1',
  muted: '#9faeaa',
  faint: '#748682',
  grid: '#274340',
  surface: '#102827',
} as const;

export function congestionColor(state: CongestionState): string {
  switch (state) {
    case 'CLEAR':
      return THEME.success;
    case 'BUILDING':
      return THEME.warning;
    case 'CONGESTED':
    case 'BUFFERBLOAT':
      return THEME.critical;
    default:
      return THEME.faint;
  }
}

export function severityColor(severity: EventSeverity): string {
  switch (severity) {
    case 'SUCCESS':
      return THEME.success;
    case 'WARNING':
      return THEME.warning;
    case 'CRITICAL':
      return THEME.critical;
    default:
      return THEME.info;
  }
}

export function qualityTone(quality: DataQuality): 'success' | 'warning' | 'muted' {
  if (quality === 'GOOD') return 'success';
  if (quality === 'LOW_CONFIDENCE' || quality === 'STALE') return 'warning';
  return 'muted';
}

export function modeBadgeClass(mode: DataMode): string {
  if (mode === 'LIVE') return 'badge badge--live';
  if (mode === 'REPLAY') return 'badge badge--replay';
  return 'badge badge--sim';
}

export function modelStateTone(
  state: ModelState,
): 'success' | 'warning' | 'critical' | 'muted' {
  switch (state) {
    case 'READY':
      return 'success';
    case 'TRAINING':
      return 'warning';
    case 'FAILED':
      return 'critical';
    default:
      return 'muted';
  }
}
