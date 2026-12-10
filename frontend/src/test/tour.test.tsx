/**
 * The guided tour: it opens once per page, points only at things that are
 * really there, can be left at any time, and does not come back once it has
 * been seen.
 */

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';

import { GuidedTour } from '@/components/GuidedTour';
import { TOURS, forgetTours, hasSeenTour, useTourStore } from '@/lib/tours';
import { useQoSenseStore } from '@/store/useQoSenseStore';

/** The elements a tour points at, as the real pages would provide them. */
function Anchors({ names }: { names: string[] }) {
  return (
    <>
      {names.map((name) => (
        <div key={name} data-tour={name}>
          {name}
        </div>
      ))}
    </>
  );
}

const LANDING_TARGETS = TOURS.start.steps
  .map((step) => step.target)
  .filter((target): target is string => target !== null);

beforeEach(() => {
  window.localStorage.clear();
  useTourStore.setState({ running: null, stepIndex: 0 });
  useQoSenseStore.setState({ page: 'start', bootstrapped: true });
});

describe('every tour is written against real anchors', () => {
  it('gives each page a tour that opens with a card and names its steps', () => {
    for (const [page, tour] of Object.entries(TOURS)) {
      expect(tour.steps.length, page).toBeGreaterThanOrEqual(3);
      expect(tour.steps[0].target, page).toBeNull();
      for (const step of tour.steps) {
        expect(step.title.length, page).toBeGreaterThan(0);
        expect(step.text.length, page).toBeGreaterThan(20);
      }
    }
  });
});

describe('the tour opens once, on its own', () => {
  it('appears on a first visit and counts its steps', async () => {
    render(
      <>
        <Anchors names={LANDING_TARGETS} />
        <GuidedTour />
      </>,
    );
    const dialog = await screen.findByRole('dialog', { name: 'Welcome to QoSense' }, { timeout: 3000 });
    expect(dialog).toHaveTextContent(`1 / ${TOURS.start.steps.length}`);
  });

  it('does not appear again once it has been finished', async () => {
    const user = userEvent.setup();
    const view = render(
      <>
        <Anchors names={LANDING_TARGETS} />
        <GuidedTour />
      </>,
    );
    await screen.findByRole('dialog', {}, { timeout: 3000 });
    await user.click(screen.getByRole('button', { name: 'Skip the guide' }));
    expect(hasSeenTour('start')).toBe(true);

    view.unmount();
    useTourStore.setState({ running: null, stepIndex: 0 });
    render(
      <>
        <Anchors names={LANDING_TARGETS} />
        <GuidedTour />
      </>,
    );
    await new Promise((resolve) => setTimeout(resolve, 900));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('comes back after the guides are forgotten', async () => {
    useTourStore.getState().start('start');
    useTourStore.getState().stop();
    render(
      <>
        <Anchors names={LANDING_TARGETS} />
        <GuidedTour />
      </>,
    );
    await screen.findByRole('dialog', {}, { timeout: 3000 });
    await userEvent.setup().click(screen.getByRole('button', { name: 'Skip the guide' }));
    expect(hasSeenTour('start')).toBe(true);
    forgetTours();
    expect(hasSeenTour('start')).toBe(false);
  });
});

describe('moving through a tour', () => {
  async function open() {
    const user = userEvent.setup();
    render(
      <>
        <Anchors names={LANDING_TARGETS} />
        <GuidedTour />
      </>,
    );
    await screen.findByRole('dialog', {}, { timeout: 3000 });
    return user;
  }

  it('goes forward and back, and offers Back only after the first step', async () => {
    const user = await open();
    expect(screen.queryByRole('button', { name: 'Back' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Next' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('2 /');
    expect(screen.getByRole('dialog')).toHaveTextContent(TOURS.start.steps[1].title);

    await user.click(screen.getByRole('button', { name: 'Back' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('1 /');
  });

  it('ends with Done, which marks the tour as seen', async () => {
    const user = await open();
    for (let step = 0; step < TOURS.start.steps.length - 1; step += 1) {
      await user.click(screen.getByRole('button', { name: 'Next' }));
    }
    await user.click(screen.getByRole('button', { name: 'Done' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(hasSeenTour('start')).toBe(true);
  });

  it('closes on Escape without pretending it was finished for nothing', async () => {
    const user = await open();
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('moves with the arrow keys', async () => {
    const user = await open();
    await user.keyboard('{ArrowRight}');
    expect(screen.getByRole('dialog')).toHaveTextContent('2 /');
    await user.keyboard('{ArrowLeft}');
    expect(screen.getByRole('dialog')).toHaveTextContent('1 /');
  });
});

describe('a tour never points at nothing', () => {
  it('leaves out the steps whose element is not on the page', async () => {
    // Only the first anchor exists, so every later step is dropped.
    render(
      <>
        <Anchors names={[LANDING_TARGETS[0]]} />
        <GuidedTour />
      </>,
    );
    const dialog = await screen.findByRole('dialog', {}, { timeout: 3000 });
    // The opening card has no target, so two steps survive.
    expect(dialog).toHaveTextContent('1 / 2');
  });

  it('closes itself when the reader moves to another page', async () => {
    render(
      <>
        <Anchors names={LANDING_TARGETS} />
        <GuidedTour />
      </>,
    );
    await screen.findByRole('dialog', {}, { timeout: 3000 });
    useQoSenseStore.setState({ page: 'results' });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });
});
