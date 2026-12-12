/**
 * What the pages show when the QoSense server is not answering.
 *
 * The numbers on screen then come from `src/data/results_snapshot.json`, the
 * endpoint's own published response bundled with this site. Wherever they are
 * shown, this note says so: a reader must never mistake a bundled median for
 * a live one.
 */

import { Archive } from 'lucide-react';

import { OFFLINE_SNAPSHOT_NOTE } from '@/lib/results';

export function SnapshotNote({ generated }: { generated?: string | null }) {
  const published = generated?.slice(0, 10);
  return (
    <p className="snapshot-note" role="status">
      <Archive size={14} strokeWidth={2} aria-hidden="true" />
      <span>
        {OFFLINE_SNAPSHOT_NOTE}
        {published ? ` Published ${published}.` : ''}
      </span>
    </p>
  );
}
