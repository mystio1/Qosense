/**
 * "What just happened", in one plain sentence per event.
 *
 * A visitor watching a replay alone needs the story told as it happens: a
 * download started, delay rose, QoSense switched profile, the result was
 * checked. Each caption is written from a backend event or from a change in
 * the measured congestion state; nothing is added that the backend did not
 * report.
 */

import { useEffect, useRef, useState } from 'react';

import type {
  CongestionState,
  EnforcementResult,
  EventEnvelope,
  FlowState,
  PolicyHistoryEntry,
  PolicyProposal,
  VerificationResult,
} from '@/api/types';
import { num } from '@/lib/format';
import { profileLabel, readable } from '@/lib/labels';
import { useQoSenseStore } from '@/store/useQoSenseStore';

type Tone = 'info' | 'good' | 'bad' | 'warn';

interface Caption {
  id: string;
  at: string;
  text: string;
  tone: Tone;
}

const SHOWN = 3;

function profileOf(policyId: string, history: PolicyHistoryEntry[]): string {
  const entry = history.find((e) => e.proposal.policy_id === policyId);
  return entry ? profileLabel(entry.proposal.profile) : 'a new profile';
}

/** A caption for one event, or null for events that tell no story on their own. */
export function captionFor(event: EventEnvelope, history: PolicyHistoryEntry[]): Caption | null {
  const base = { id: event.event_id, at: event.timestamp };
  switch (event.type) {
    case 'flow.detected': {
      const flow = event.payload as unknown as FlowState;
      return {
        ...base,
        text: `New traffic: ${flow.device_label} started ${
          flow.direction === 'DOWNLOAD' ? 'receiving' : 'sending'
        } data.`,
        tone: 'info',
      };
    }
    case 'policy.applied': {
      const result = event.payload as unknown as EnforcementResult;
      const where =
        result.data_mode === 'REPLAY'
          ? 'installed on the Linux laboratory at recording time'
          : result.status === 'APPLIED'
            ? 'installed in Linux traffic control and read back'
            : result.status === 'SIMULATED'
              ? 'applied to the simulator'
              : null;
      if (!where) {
        return { ...base, text: 'A traffic-shaping change could not be applied.', tone: 'bad' };
      }
      return {
        ...base,
        text: `QoSense switched to "${profileOf(result.policy_id, history)}", ${where}.`,
        tone: 'good',
      };
    }
    case 'policy.rejected': {
      const proposal = event.payload as unknown as PolicyProposal;
      const why = proposal.safety?.rejection_reasons.map(readable).join(', ');
      return {
        ...base,
        text: `The Safety Guard blocked "${profileLabel(proposal.profile)}"${
          why ? `: ${why.toLowerCase()}` : ''
        }. The current settings stay.`,
        tone: 'warn',
      };
    }
    case 'verification.completed': {
      const v = event.payload as unknown as VerificationResult;
      const delay =
        v.before_added_delay_ms !== null && v.after_added_delay_ms !== null
          ? `extra delay ${num(v.before_added_delay_ms, 1)} → ${num(v.after_added_delay_ms, 1)} ms`
          : 'delay could not be compared';
      const verdict =
        v.outcome === 'ACCEPTABLE'
          ? 'The change is kept.'
          : v.outcome === 'DEGRADED'
            ? 'It made things worse, so it is rolled back.'
            : 'Too few measurements to judge yet, so the change stays until the next check.';
      return {
        ...base,
        text: `Checked: ${delay}. ${verdict}`,
        tone: v.outcome === 'ACCEPTABLE' ? 'good' : v.outcome === 'DEGRADED' ? 'bad' : 'warn',
      };
    }
    case 'rollback.completed':
      return { ...base, text: 'Rolled back to the last known-safe settings.', tone: 'warn' };
    default:
      return null;
  }
}

const CONGESTED: CongestionState[] = ['CONGESTED', 'BUFFERBLOAT'];

export function Captions() {
  const events = useQoSenseStore((s) => s.events);
  const history = useQoSenseStore((s) => s.policyHistory);
  const snapshot = useQoSenseStore((s) => s.snapshot);
  const experimentId = useQoSenseStore((s) => s.experiment?.config.experiment_id ?? null);
  const [measured, setMeasured] = useState<Caption[]>([]);
  const previous = useRef<CongestionState | null>(null);

  // A new run starts a new story.
  useEffect(() => {
    setMeasured([]);
    previous.current = null;
  }, [experimentId]);

  // Congestion is a measured state, not an event, so its changes are captioned here.
  useEffect(() => {
    const state = snapshot?.congestion_state;
    if (!snapshot || !state || state === 'UNKNOWN') return;
    const was = previous.current;
    previous.current = state;
    if (was === null) return;
    const nowCongested = CONGESTED.includes(state);
    const wasCongested = CONGESTED.includes(was);
    if (nowCongested === wasCongested) return;
    setMeasured((list) =>
      [
        ...list,
        nowCongested
          ? {
              id: `congestion-${snapshot.timestamp}`,
              at: snapshot.timestamp,
              text: `Congestion: calls and games now wait an extra ${num(
                snapshot.added_delay_ms,
                0,
              )} ms behind other traffic.`,
              tone: 'bad' as Tone,
            }
          : {
              id: `clear-${snapshot.timestamp}`,
              at: snapshot.timestamp,
              text: `Congestion cleared: extra delay is down to ${num(snapshot.added_delay_ms, 1)} ms.`,
              tone: 'good' as Tone,
            },
      ].slice(-SHOWN),
    );
  }, [snapshot]);

  const fromEvents = events
    .map((event) => captionFor(event, history))
    .filter((c): c is Caption => c !== null);
  const captions = [...fromEvents, ...measured]
    .sort((a, b) => a.at.localeCompare(b.at))
    // A profile refreshed to new capacity reads the same as the switch before it.
    .filter((caption, index, list) => index === 0 || caption.text !== list[index - 1].text)
    .slice(-SHOWN)
    .reverse();

  if (!experimentId) return null;

  return (
    <section className="captions" aria-live="polite" aria-label="What just happened">
      <span className="captions__label">What just happened</span>
      {captions.length === 0 ? (
        <span className="captions__item captions__item--info">Waiting for the first event…</span>
      ) : (
        <ol className="captions__list">
          {captions.map((caption, index) => (
            <li
              key={caption.id}
              className={`captions__item captions__item--${caption.tone}${
                index === 0 ? ' captions__item--latest' : ''
              }`}
            >
              <span className="captions__time mono">
                {new Date(caption.at).toLocaleTimeString('en-GB', { hour12: false })}
              </span>
              {caption.text}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
