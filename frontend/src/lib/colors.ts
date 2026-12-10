/**
 * Semantic colours, all taken from `theme/palette.ts`.
 *
 * Traffic class colours mean the same thing on every page and in the
 * three-dimensional scene. The accent is never substituted for a class colour.
 */

import type {
  CongestionState,
  DataMode,
  DataQuality,
  EventSeverity,
  ModelState,
  TrafficClass,
} from '@/api/types';
import { fromPalette } from '@/theme/palette';

export const CLASS_COLOR: Record<TrafficClass, string> = fromPalette({
  INTERACTIVE: 'classInteractive',
  GAMING_LIKE: 'classGaming',
  STREAMING_LIKE: 'classStreaming',
  BULK: 'classBulk',
  WEB_VOICE: 'classWebVoice',
  UNKNOWN: 'classUnknown',
});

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

/** Named roles for charts and the scene, following whichever theme is showing. */
export const THEME = fromPalette({
  ink: 'ink',
  accent: 'accent',
  success: 'success',
  warning: 'warning',
  critical: 'critical',
  info: 'info',
  muted: 'inkMuted',
  faint: 'inkTertiary',
  grid: 'hairlineSoft',
  hairline: 'hairline',
  surface: 'surface',
  canvas: 'canvas',
});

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
