/**
 * The guided tour: one short tour for each page, written against the real
 * controls on it.
 *
 * A step points at an element by its `data-tour` name. A step with no target
 * is a plain card in the middle of the screen, used to open and close a tour.
 * If an element is missing — a panel that only appears during a run, say — its
 * step is skipped rather than pointing at nothing.
 *
 * Each tour runs once per reader, remembered in local storage under its
 * version. Raising a tour's version shows it again, which is what to do when
 * the page it describes has changed.
 */

import { create } from 'zustand';

import type { PageId } from './router';

export interface TourStep {
  /** The `data-tour` value of the element to point at, or null to centre. */
  target: string | null;
  title: string;
  text: string;
}

export interface Tour {
  /** Raise this when the page changes enough that the tour should run again. */
  version: number;
  steps: TourStep[];
}

export const TOURS: Record<PageId, Tour> = {
  start: {
    version: 1,
    steps: [
      {
        target: null,
        title: 'Welcome to QoSense',
        text: 'QoSense keeps a video call smooth when someone else starts a large download. This short guide points out what is on each page. You can leave it at any time.',
      },
      {
        target: 'hero-chart',
        title: 'The evidence, first',
        text: 'Two recordings of the same laboratory test: one without QoSense and one with it. Every point is a real measurement, not a drawing.',
      },
      {
        target: 'hero-actions',
        title: 'Watch it happen',
        text: 'These replay the recorded runs step by step on the Run page, so you can see each decision as it was really made.',
      },
      {
        target: 'numbers',
        title: 'Where the numbers come from',
        text: 'Medians over many laboratory runs. "How this was measured" opens the method, including what the figures do not claim.',
      },
      {
        target: 'limits',
        title: 'And what it does not do',
        text: 'The limits are on the page on purpose. A result is only worth as much as the claim around it.',
      },
    ],
  },

  run: {
    version: 1,
    steps: [
      {
        target: null,
        title: 'Run a scenario',
        text: 'This page sets up a run and then shows it happening: the network, the decisions and the numbers, all at once.',
      },
      {
        target: 'runner',
        title: 'Choose what to run',
        text: 'Pick where the data comes from, the scenario and the mode, then press Start. Only the sources this server actually supports are offered.',
      },
      {
        target: 'map',
        title: 'The home network',
        text: 'Devices, the router and the link out. Traffic moves in the colour of its class, and the queue grows when the link is full. Click a device to see its flows.',
      },
      {
        target: 'charts',
        title: 'Throughput and delay',
        text: 'The same measurements the controller is working from, as they arrive.',
      },
      {
        target: 'now',
        title: 'What is happening now',
        text: 'Each decision in plain words as it is made: what was seen, what was chosen, whether the safety check passed, and what changed afterwards.',
      },
      {
        target: 'key-numbers',
        title: 'The numbers that matter',
        text: 'Anything not measured reads as a dash, never as a zero. A model that is switched off reads as unavailable.',
      },
      {
        target: 'runbar',
        title: 'Controlling the run',
        text: 'While a run is going, this bar follows you to every page. Pause, resume or stop it from here.',
      },
    ],
  },

  realdata: {
    version: 1,
    steps: [
      {
        target: null,
        title: 'Runs on real-world data',
        text: 'The laboratory scenarios are invented. These four are not: each one takes its link or its traffic from a published dataset, kept on their own page so it is obvious which is which.',
      },
      {
        target: 'realdata-how',
        title: 'Where the data comes from',
        text: 'Every dataset, source, licence and link value here is read from the measured result files. Nothing on this page is typed in by hand.',
      },
      {
        target: 'realdata-sets',
        title: 'Start one and compare',
        text: 'Pick a mode and start. Beside each option are the figures already measured on that exact run, so you can see how yours compares.',
      },
    ],
  },

  results: {
    version: 1,
    steps: [
      {
        target: null,
        title: 'Every measured value',
        text: 'This page is the evidence behind the claims, published from the laboratory batches.',
      },
      {
        target: 'scenario-tabs',
        title: 'One scenario at a time',
        text: 'Each tab is a different test. The address bar follows your choice, so you can share a link to exactly this view.',
      },
      {
        target: 'delay-bars',
        title: 'The headline comparison',
        text: 'Extra delay for calls and games, lower being better. Where a mode has a recording, Replay opens it on the Run page.',
      },
      {
        target: 'cake',
        title: 'Against what routers already ship',
        text: 'CAKE is the smart queue many home routers have. It was measured in its own batch so the comparison is fair.',
      },
      {
        target: 'method',
        title: 'Method and caveats',
        text: 'How much two identical runs differ, and how to read these numbers honestly. Worth opening before drawing a conclusion.',
      },
      {
        target: 'session-runs',
        title: 'Your own runs',
        text: 'Anything you run in this session appears here, with a report you can download.',
      },
    ],
  },

  details: {
    version: 1,
    steps: [
      {
        target: null,
        title: 'Under the hood',
        text: 'The engineering detail: the traffic, the models, the controller, the safety rules and the performance charts.',
      },
      {
        target: 'details-subnav',
        title: 'Five sections',
        text: 'Each panel lives in exactly one of these, so nothing is shown twice. The address bar follows the section you open.',
      },
      {
        target: 'details-body',
        title: 'Live while a run is going',
        text: 'These panels fill as events arrive. With no run, they say so rather than showing an old or invented value.',
      },
    ],
  },
};

const STORAGE_PREFIX = 'qosense.tour.';

function seenKey(page: PageId, version: number): string {
  return `${STORAGE_PREFIX}${page}.v${version}`;
}

export function hasSeenTour(page: PageId): boolean {
  try {
    return window.localStorage.getItem(seenKey(page, TOURS[page].version)) === 'done';
  } catch {
    // Without storage the tour would return on every visit, which would be
    // worse than never showing it automatically.
    return true;
  }
}

export function markTourSeen(page: PageId): void {
  try {
    window.localStorage.setItem(seenKey(page, TOURS[page].version), 'done');
  } catch {
    // Private browsing can refuse storage; the tour then lasts for this visit.
  }
}

/** Forget every tour, so they all run again. Used by the settings drawer. */
export function forgetTours(): void {
  try {
    for (const page of Object.keys(TOURS) as PageId[]) {
      window.localStorage.removeItem(seenKey(page, TOURS[page].version));
    }
  } catch {
    // Nothing to forget without storage.
  }
}

interface TourState {
  /** The page whose tour is running, or null when no tour is open. */
  running: PageId | null;
  stepIndex: number;
  start: (page: PageId) => void;
  stop: () => void;
  go: (stepIndex: number) => void;
}

export const useTourStore = create<TourState>((set) => ({
  running: null,
  stepIndex: 0,
  start: (page) => set({ running: page, stepIndex: 0 }),
  stop: () => set({ running: null, stepIndex: 0 }),
  go: (stepIndex) => set({ stepIndex }),
}));
