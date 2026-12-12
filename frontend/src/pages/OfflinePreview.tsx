/**
 * What the pages that need a server show when there is no server.
 *
 * Run, Real data and Under the hood all drive a live backend: they can show
 * nothing honest without one. Rather than a dead end, each says what it does
 * when it is connected, what the reader would do on it, and offers the two
 * pages that do work offline — Home and Results, which read the published
 * medians bundled with the site.
 */

import { ArrowLeft, BarChart3, RefreshCw } from 'lucide-react';
import type { MouseEvent } from 'react';

import { DelayStoryChart } from '@/components/DelayStoryChart';
import { Button } from '@/components/primitives';
import { hrefFor, type PageId } from '@/lib/router';
import { useQoSenseStore } from '@/store/useQoSenseStore';

interface Preview {
  title: string;
  description: string;
  steps: string[];
}

const PREVIEWS: Partial<Record<PageId, Preview>> = {
  run: {
    title: 'Run',
    description:
      'With the server running, this page starts one scenario on the controller and shows every decision as it is made: the traffic it sees, the class it assigns, the policy it chooses, the safety check and what Linux reports back.',
    steps: [
      'Choose a scenario, such as a large download starting during a video call, and a mode to run it in.',
      'Start the run and watch the map, the queues and the live captions follow the controller, a few decisions a second.',
      'Stop when you have seen enough, then compare the run against the published medians on Results.',
    ],
  },
  realdata: {
    title: 'Real data',
    description:
      'With the server running, this page runs the same controller over link speeds taken from public measurements — M-Lab monthly statistics, the FCC broadband programme and a published mobile trace — rather than numbers we chose.',
    steps: [
      'Pick one of the four public datasets and read where its numbers came from and when.',
      'Start a run on that link profile; the scenario parameters are set from the dataset, not by hand.',
      'Compare the result against the laboratory link to see how much the conditions matter.',
    ],
  },
  details: {
    title: 'Under the hood',
    description:
      'With the server running, this page opens the engineering: the two models and their inputs, the capacity estimate, the policy engine, the safety guard and its rejections and rollbacks, and the trace behind a single decision.',
    steps: [
      'Read how a flow is classified, including the confidence and the unknown class.',
      'Follow one policy from decision to Linux and back to the read-back that confirms it.',
      'Check the safety log: what was rejected, what was rolled back and why.',
    ],
  },
};

export function OfflinePreview({ page }: { page: PageId }) {
  const setPage = useQoSenseStore((s) => s.setPage);
  const bootstrap = useQoSenseStore((s) => s.bootstrap);
  const preview = PREVIEWS[page];

  const go = (event: MouseEvent<HTMLAnchorElement>, target: PageId) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
    event.preventDefault();
    setPage(target);
  };

  const retry = () => {
    useQoSenseStore.setState({ bootstrapped: false, bootstrapError: null });
    void bootstrap();
  };

  if (!preview) return null;

  return (
    <div className="offline">
      <div className="offline__head">
        <p className="offline__eyebrow">Offline preview</p>
        <h1 className="page-title">{preview.title}</h1>
        <p className="offline__lead">{preview.description}</p>
      </div>

      <section className="offline__steps" aria-labelledby="offline-steps-title">
        <h2 className="section-title" id="offline-steps-title">
          What you would do here
        </h2>
        <ol className="path">
          {preview.steps.map((step, index) => (
            <li className="path__step" key={step}>
              <span className="path__num num" aria-hidden="true">
                {index + 1}
              </span>
              <div className="path__body">
                <p className="path__text">{step}</p>
              </div>
            </li>
          ))}
        </ol>
      </section>

      <section className="offline__chart" aria-labelledby="offline-chart-title">
        <h2 className="section-title" id="offline-chart-title">
          Recorded in the laboratory, bundled with this page
        </h2>
        <p className="offline__lead">
          This run needs no server: both lines are recorded measurements that shipped with the
          site.
        </p>
        <DelayStoryChart />
      </section>

      <div className="toolbar">
        <a
          href={hrefFor('results')}
          className="btn btn--primary"
          onClick={(e) => go(e, 'results')}
        >
          <BarChart3 size={16} strokeWidth={1.75} aria-hidden="true" />
          See the published results
        </a>
        <a href={hrefFor('start')} className="btn" onClick={(e) => go(e, 'start')}>
          <ArrowLeft size={16} strokeWidth={1.75} aria-hidden="true" />
          Back to Home
        </a>
        <Button
          variant="ghost"
          icon={<RefreshCw size={16} strokeWidth={1.75} aria-hidden="true" />}
          onClick={retry}
        >
          Try the server again
        </Button>
      </div>
      <p className="offline__hint muted small">
        Start the server with <code>npm run dev</code> in the project folder, then try again.
      </p>
    </div>
  );
}
