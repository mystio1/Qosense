/**
 * When a run finishes, suggest what to look at next. A visitor exploring on
 * their own should never reach a dead end.
 */

import { cell, useLiveResults } from '@/lib/results';
import { useQoSenseStore } from '@/store/useQoSenseStore';

export function NextStep() {
  const experiment = useQoSenseStore((s) => s.experiment);
  const busy = useQoSenseStore((s) => s.busy);
  const playRecording = useQoSenseStore((s) => s.playRecording);
  const setPage = useQoSenseStore((s) => s.setPage);
  const results = useLiveResults();

  const finished = experiment?.status === 'COMPLETED' || experiment?.status === 'STOPPED';
  if (!experiment || !finished) return null;

  const { scenario_id: scenarioId, mode } = experiment.config;
  const fixRecording =
    mode === 'NO_QOS' ? (cell(results, scenarioId, 'CLASSIFIER_ONLY')?.recording_id ?? null) : null;

  return (
    <section className="next-step" aria-label="What to look at next">
      <div>
        <div className="next-step__title">
          {mode === 'NO_QOS'
            ? 'That was the problem: nothing protected the call.'
            : 'This run has finished.'}
        </div>
        <div className="small faint">
          {mode === 'NO_QOS'
            ? 'Now watch the same test with QoSense switched on.'
            : 'Compare every mode on the Results page, or go back to the start.'}
        </div>
      </div>
      <div className="btn-row" style={{ margin: 0 }}>
        {fixRecording && (
          <button
            type="button"
            className="btn btn--primary"
            disabled={busy}
            onClick={() =>
              void playRecording({
                recordingId: fixRecording,
                scenarioId,
                mode: 'CLASSIFIER_ONLY',
                speed: 2,
              })
            }
          >
            ▶ Watch QoSense fix it
          </button>
        )}
        <button type="button" className="btn" onClick={() => setPage('results')}>
          See all results
        </button>
        <button type="button" className="btn" onClick={() => setPage('start')}>
          Back to start
        </button>
      </div>
    </section>
  );
}
