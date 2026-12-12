/**
 * The published LIVE laboratory comparison, fetched once per page load.
 *
 * These numbers are read from the file the evaluation script wrote. The
 * dashboard never computes, rounds into a nicer number, or fills in a result;
 * a cell that was not measured is simply absent.
 */

import { useEffect, useState } from 'react';

import { api } from '@/api/client';
import type { ExperimentMode, LiveResultCell, LiveResults, RepeatedStat } from '@/api/types';
import snapshot from '@/data/results_snapshot.json';

/**
 * The published comparison, bundled with the site.
 *
 * `backend/evaluation/export_results_snapshot.py` captures the same endpoint's
 * own response, so these are the published medians themselves rather than a
 * second copy maintained by hand. It is used only when the server cannot be
 * reached at all; a server that answers is always believed over this file.
 */
export const OFFLINE_SNAPSHOT = snapshot as unknown as LiveResults;

let cached: Promise<LiveResults> | null = null;

function load(): Promise<LiveResults> {
  cached ??= api.liveResults().catch(() => {
    // The server is not there. Fall back to the published copy that shipped
    // with this page, and say so wherever its numbers are shown.
    cached = null;
    return OFFLINE_SNAPSHOT;
  });
  return cached;
}

/** True when the numbers on screen came from the bundled copy, not a server. */
export function isOfflineSnapshot(results: LiveResults | null): boolean {
  return results?.offline_snapshot === true;
}

/** The one sentence that must appear wherever bundled numbers are shown. */
export const OFFLINE_SNAPSHOT_NOTE =
  'Offline snapshot: these are the published laboratory medians bundled with this site.';

/** Forget the fetched results (tests, or after new results are published). */
export function resetLiveResults(): void {
  cached = null;
}

export function useLiveResults(): LiveResults | null {
  const [results, setResults] = useState<LiveResults | null>(null);
  useEffect(() => {
    let alive = true;
    void load().then((value) => {
      if (alive) setResults(value);
    });
    return () => {
      alive = false;
    };
  }, []);
  return results;
}

export function cell(
  results: LiveResults | null,
  scenarioId: string,
  mode: ExperimentMode,
): LiveResultCell | undefined {
  return results?.scenarios?.find((s) => s.scenario_id === scenarioId)?.modes[mode];
}

export function stat(
  results: LiveResults | null,
  scenarioId: string,
  mode: ExperimentMode,
  metric: string,
): RepeatedStat | undefined {
  return cell(results, scenarioId, mode)?.metrics[metric];
}

export interface MetricInfo {
  key: string;
  label: string;
  unit: string;
  /** Multiply before display (fractions shown as percentages). */
  scale?: number;
  digits: number;
  lowerIsBetter: boolean | null;
}

/** Plain names for the published metrics, in reading order. */
export const RESULT_METRICS: MetricInfo[] = [
  { key: 'added_delay_median_ms', label: 'Extra delay, typical', unit: 'ms', digits: 1, lowerIsBetter: true },
  { key: 'added_delay_p95_ms', label: 'Extra delay, worst 5% of moments', unit: 'ms', digits: 1, lowerIsBetter: true },
  {
    key: 'qoo_interactive',
    label: 'Calls and games: Quality of Outcome score (RFC 10084, 0 to 100)',
    unit: '',
    digits: 0,
    lowerIsBetter: false,
  },
  {
    key: 'voice_mos',
    label: 'Voice calls: estimated quality, MOS (ITU-T G.107, 1 to 5; 4 and above is good)',
    unit: '',
    digits: 2,
    lowerIsBetter: false,
  },
  { key: 'jitter_median_ms', label: 'Jitter (delay wobble)', unit: 'ms', digits: 2, lowerIsBetter: true },
  { key: 'delay_sensitive_loss_percent', label: 'Call and game packets lost', unit: '%', digits: 2, lowerIsBetter: true },
  { key: 'recovery_seconds_after_drop', label: 'Time to recover after the speed drop', unit: 's', digits: 1, lowerIsBetter: true },
  { key: 'streaming_delivery', label: 'Video streams: delivered vs planned rate', unit: '%', scale: 100, digits: 0, lowerIsBetter: false },
  { key: 'stream_fairness_jain', label: 'Fairness between streams (1 = equal)', unit: '', digits: 3, lowerIsBetter: false },
  { key: 'bulk_transferred_megabytes', label: 'Large download: data moved', unit: 'MB', digits: 0, lowerIsBetter: false },
  { key: 'bulk_share_percent', label: 'Large download: share of all delivered traffic', unit: '%', digits: 0, lowerIsBetter: null },
  { key: 'capacity_error_median_percent', label: 'Speed estimate error against the real link', unit: '%', digits: 1, lowerIsBetter: true },
  { key: 'classification_accuracy', label: 'Traffic sorted correctly', unit: '%', scale: 100, digits: 1, lowerIsBetter: false },
  { key: 'policy_changes_per_minute', label: 'Policy changes per minute', unit: '', digits: 2, lowerIsBetter: null },
  { key: 'safety_rejections', label: 'Unsafe changes blocked by the Safety Guard', unit: '', digits: 0, lowerIsBetter: null },
  { key: 'rollbacks', label: 'Rollbacks', unit: '', digits: 0, lowerIsBetter: null },
];

export function formatStat(value: number | undefined, info: MetricInfo): string {
  if (value === undefined || value === null || Number.isNaN(value)) return '—';
  const scaled = value * (info.scale ?? 1);
  return `${scaled.toFixed(info.digits)}${info.unit === '%' ? '%' : info.unit ? ` ${info.unit}` : ''}`;
}

export function metricInfo(key: string): MetricInfo {
  return RESULT_METRICS.find((m) => m.key === key) ?? {
    key,
    label: key,
    unit: '',
    digits: 2,
    lowerIsBetter: null,
  };
}

/** The demonstration scenario: a large download starts during a video call. */
export const DEMO_SCENARIO = 'iso_during_call';

export const SCENARIO_STORY: Record<string, { title: string; story: string }> = {
  iso_during_call: {
    title: 'A big download starts during a work video call',
    story:
      'A video call and an online game are running when someone starts downloading a large disc image.',
  },
  bottleneck_drop: {
    title: 'The internet speed suddenly drops from 100 to 20 Mbps',
    story:
      'A steady mix of home traffic is running when the broadband link slows to a fifth of its speed.',
  },
  three_streams_gaming: {
    title: 'Three TVs streaming while someone plays an online game',
    story: 'Three video streams compete with a latency-sensitive game on the same connection.',
  },
};
