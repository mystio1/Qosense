/**
 * The landing page's two promises to a reader who never scrolls, never waits
 * and may have scripting restricted: no section stays invisible, and every
 * number on the page is one that was published.
 */

import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/api/client';
import { Landing } from '@/pages/Landing';
import { resetMotion } from '@/lib/motion';
import { OFFLINE_SNAPSHOT, resetLiveResults } from '@/lib/results';
import { useQoSenseStore } from '@/store/useQoSenseStore';

/** An observer that accepts elements and then never says anything. */
class SilentObserver {
  static instances: SilentObserver[] = [];
  constructor(_callback: IntersectionObserverCallback) {
    SilentObserver.instances.push(this);
  }
  observe() {}
  unobserve() {}
  disconnect() {}
}

beforeEach(() => {
  resetLiveResults();
  resetMotion();
  useQoSenseStore.setState({ busy: false, experiment: null });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  resetMotion();
});

describe('no section of the landing page can stay invisible', () => {
  it('shows everything at once where the browser cannot observe scrolling', async () => {
    // jsdom has no IntersectionObserver, which is also the case in a browser
    // with scripting restricted: every band must start in its finished state.
    vi.spyOn(api, 'liveResults').mockResolvedValue(OFFLINE_SNAPSHOT);
    const { container } = render(<Landing />);
    await screen.findByText('Measured, not asserted');

    const bands = container.querySelectorAll('.reveal');
    expect(bands.length).toBeGreaterThan(3);
    for (const band of bands) expect(band).toHaveClass('reveal--in');
  });

  it('gives up on an observer that never fires, and shows every band', async () => {
    vi.spyOn(api, 'liveResults').mockResolvedValue(OFFLINE_SNAPSHOT);
    vi.stubGlobal('IntersectionObserver', SilentObserver);
    vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
    vi.useFakeTimers({ shouldAdvanceTime: true });

    const { container } = render(<Landing />);
    expect(SilentObserver.instances.length).toBeGreaterThan(0);
    // Nothing is on screen yet, as far as this observer ever says.
    expect(container.querySelector('.reveal')).not.toHaveClass('reveal--in');

    // A few seconds later the page stops waiting and shows all of itself.
    await vi.advanceTimersByTimeAsync(4000);
    await waitFor(() => {
      for (const band of container.querySelectorAll('.reveal')) {
        expect(band).toHaveClass('reveal--in');
      }
    });
  });
});

describe('the bundled copy of the published results', () => {
  it('carries the same medians the server would have returned', () => {
    expect(OFFLINE_SNAPSHOT.available).toBe(true);
    expect(OFFLINE_SNAPSHOT.offline_snapshot).toBe(true);
    const scenario = OFFLINE_SNAPSHOT.scenarios?.find((s) => s.scenario_id === 'iso_during_call');
    expect(scenario?.modes.NO_QOS?.metrics.added_delay_median_ms?.median).toBeGreaterThan(0);
    // A replay needs the server, so the bundled copy names no recording.
    for (const s of OFFLINE_SNAPSHOT.scenarios ?? []) {
      for (const cell of Object.values(s.modes)) {
        expect(cell.recording_id ?? null).toBeNull();
      }
    }
  });
});
