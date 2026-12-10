/**
 * When a run finishes, say what to look at next. A visitor exploring on their
 * own should never reach a dead end.
 */

import { Play } from 'lucide-react';

import { cell, useLiveResults } from '@/lib/results';
import { useQoSenseStore } from '@/store/useQoSenseStore';
import { Button, Panel } from './primitives';

export function NextStep() {
  const experiment = useQoSenseStore((s) => s.experiment);
  const busy = useQoSenseStore((s) => s.busy);
  const pendingRecording = useQoSenseStore((s) => s.pendingRecordingId);
  const playRecording = useQoSenseStore((s) => s.playRecording);
  const setPage = useQoSenseStore((s) => s.setPage);
  const results = useLiveResults();

  const finished = experiment?.status === 'COMPLETED' || experiment?.status === 'STOPPED';
  if (!experiment || !finished) return null;

  const { scenario_id: scenarioId, mode } = experiment.config;
  const fixRecording =
    mode === 'NO_QOS' ? (cell(results, scenarioId, 'CLASSIFIER_ONLY')?.recording_id ?? null) : null;

  return (
    <Panel title="Run finished" className="finish-card">
      <p className="finish-card__title">
        {mode === 'NO_QOS'
          ? 'That was the problem: nothing protected the call.'
          : 'Compare it with every other mode.'}
      </p>
      <p className="muted">
        {mode === 'NO_QOS'
          ? 'Now watch the same test with QoSense switched on.'
          : 'The Results page has every mode side by side, measured on the laboratory.'}
      </p>
      <div className="toolbar">
        {fixRecording && (
          <Button
            variant="accent"
            icon={<Play size={16} strokeWidth={2} aria-hidden="true" />}
            disabled={busy}
            pending={pendingRecording === fixRecording}
            pendingLabel="Loading the replay…"
            onClick={() =>
              void playRecording({
                recordingId: fixRecording,
                scenarioId,
                mode: 'CLASSIFIER_ONLY',
                speed: 2,
              })
            }
          >
            Watch QoSense fix it
          </Button>
        )}
        <Button variant={fixRecording ? 'secondary' : 'primary'} onClick={() => setPage('results')}>
          Compare in Results
        </Button>
      </div>
    </Panel>
  );
}
