/**
 * The guided tour overlay: a dimmed page with one element left lit, and a card
 * explaining it.
 *
 * The scrim is drawn as four plain blocks around the lit element rather than
 * one big shadow, which keeps the lit element clickable and keeps the
 * stylesheet free of drop shadows. Clicking the dimmed area moves on, as does
 * Next; Escape and Skip leave. A step whose element is not on the page is
 * skipped, so a tour never points at nothing.
 */

import { ChevronLeft, ChevronRight, X } from 'lucide-react';
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

import { TOURS, hasSeenTour, markTourSeen, useTourStore } from '@/lib/tours';
import { useQoSenseStore } from '@/store/useQoSenseStore';

/** Where the card sits, in viewport coordinates. */
interface Placement {
  top: number;
  left: number;
  /** The lit element, or null for a step with no target. */
  hole: { top: number; left: number; width: number; height: number } | null;
}

const CARD_WIDTH = 380;
const GAP = 14;
const PAD = 8;

function elementFor(target: string | null): HTMLElement | null {
  if (!target) return null;
  return document.querySelector<HTMLElement>(`[data-tour="${CSS.escape(target)}"]`);
}

export function GuidedTour() {
  const page = useQoSenseStore((s) => s.page);
  const bootstrapped = useQoSenseStore((s) => s.bootstrapped);
  const running = useTourStore((s) => s.running);
  const stepIndex = useTourStore((s) => s.stepIndex);
  const start = useTourStore((s) => s.start);
  const stop = useTourStore((s) => s.stop);
  const go = useTourStore((s) => s.go);
  const [placement, setPlacement] = useState<Placement | null>(null);
  const cardRef = useRef<HTMLDivElement>(null);

  // The steps of the running tour whose element is actually on the page.
  const tour = running ? TOURS[running] : null;
  const steps = tour
    ? tour.steps.filter((step) => step.target === null || elementFor(step.target) !== null)
    : [];
  const step = steps[stepIndex] ?? null;
  const last = stepIndex >= steps.length - 1;

  const finish = useCallback(() => {
    if (running) markTourSeen(running);
    stop();
  }, [running, stop]);

  const next = useCallback(() => {
    if (last) finish();
    else go(stepIndex + 1);
  }, [last, finish, go, stepIndex]);

  const back = useCallback(() => go(Math.max(0, stepIndex - 1)), [go, stepIndex]);

  // Offer each page's tour once, after the page has had a chance to render.
  useEffect(() => {
    if (!bootstrapped || running) return;
    if (hasSeenTour(page)) return;
    const timer = window.setTimeout(() => start(page), 650);
    return () => window.clearTimeout(timer);
  }, [bootstrapped, page, running, start]);

  // A tour belongs to its page: leaving the page closes it.
  useEffect(() => {
    if (running && running !== page) stop();
  }, [running, page, stop]);

  // Measure the lit element and decide where the card goes.
  useLayoutEffect(() => {
    if (!step) {
      setPlacement(null);
      return;
    }
    const measure = () => {
      const element = elementFor(step.target);
      if (!element) {
        setPlacement({ top: window.innerHeight / 2 - 120, left: window.innerWidth / 2 - CARD_WIDTH / 2, hole: null });
        return;
      }
      const rect = element.getBoundingClientRect();
      const hole = {
        top: rect.top - PAD,
        left: rect.left - PAD,
        width: rect.width + PAD * 2,
        height: rect.height + PAD * 2,
      };
      const cardHeight = cardRef.current?.offsetHeight ?? 190;
      const below = hole.top + hole.height + GAP;
      const above = hole.top - GAP - cardHeight;
      const top =
        below + cardHeight <= window.innerHeight - 12
          ? below
          : above >= 12
            ? above
            : Math.max(12, window.innerHeight - cardHeight - 12);
      const left = Math.min(
        Math.max(12, hole.left),
        Math.max(12, window.innerWidth - CARD_WIDTH - 12),
      );
      setPlacement({ top, left, hole });
    };

    const element = elementFor(step.target);
    // Not every environment implements scrolling; the tour still works without it.
    element?.scrollIntoView?.({
      block: 'center',
      behavior: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
        ? 'auto'
        : 'smooth',
    });
    // Measure after the scroll has settled, then keep up with the page.
    const timer = window.setTimeout(measure, 260);
    measure();
    window.addEventListener('resize', measure);
    window.addEventListener('scroll', measure, true);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener('resize', measure);
      window.removeEventListener('scroll', measure, true);
    };
  }, [step]);

  // The card takes the keyboard while the tour is open.
  useEffect(() => {
    if (!step) return;
    cardRef.current?.focus();
  }, [step]);

  useEffect(() => {
    if (!running) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        finish();
      } else if (event.key === 'ArrowRight') {
        event.preventDefault();
        next();
      } else if (event.key === 'ArrowLeft') {
        event.preventDefault();
        back();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [running, finish, next, back]);

  if (!running || !step || !placement) return null;

  const { hole } = placement;
  const blocks = hole
    ? [
        { top: 0, left: 0, width: '100%', height: Math.max(0, hole.top) },
        {
          top: hole.top,
          left: 0,
          width: Math.max(0, hole.left),
          height: hole.height,
        },
        {
          top: hole.top,
          left: hole.left + hole.width,
          width: Math.max(0, window.innerWidth - hole.left - hole.width),
          height: hole.height,
        },
        {
          top: hole.top + hole.height,
          left: 0,
          width: '100%',
          height: Math.max(0, window.innerHeight - hole.top - hole.height),
        },
      ]
    : [{ top: 0, left: 0, width: '100%', height: '100%' }];

  return (
    <div className="tour">
      {blocks.map((block, index) => (
        <div
          key={index}
          className="tour__scrim"
          onClick={next}
          style={{
            top: typeof block.top === 'number' ? `${block.top}px` : block.top,
            left: typeof block.left === 'number' ? `${block.left}px` : block.left,
            width: typeof block.width === 'number' ? `${block.width}px` : block.width,
            height: typeof block.height === 'number' ? `${block.height}px` : block.height,
          }}
        />
      ))}

      {hole && (
        <div
          className="tour__halo"
          aria-hidden="true"
          style={{
            top: `${hole.top}px`,
            left: `${hole.left}px`,
            width: `${hole.width}px`,
            height: `${hole.height}px`,
          }}
        />
      )}

      <div
        className="tour__card"
        role="dialog"
        aria-modal="false"
        aria-labelledby="tour-title"
        aria-describedby="tour-text"
        tabIndex={-1}
        ref={cardRef}
        style={{ top: `${placement.top}px`, left: `${placement.left}px`, width: `${CARD_WIDTH}px` }}
      >
        <div className="tour__head">
          <span className="tour__eyebrow">Guide</span>
          <span className="tour__count num">
            {stepIndex + 1} / {steps.length}
          </span>
          <button type="button" className="icon-button" aria-label="Close the guide" onClick={finish}>
            <X size={16} strokeWidth={1.75} aria-hidden="true" />
          </button>
        </div>

        <h2 className="tour__title" id="tour-title">
          {step.title}
        </h2>
        <p className="tour__text" id="tour-text">
          {step.text}
        </p>

        <div className="tour__foot">
          <button type="button" className="btn btn--ghost btn--sm" onClick={finish}>
            Skip the guide
          </button>
          <div className="tour__nav">
            {stepIndex > 0 && (
              <button type="button" className="btn btn--sm" onClick={back}>
                <ChevronLeft size={14} strokeWidth={2} aria-hidden="true" />
                Back
              </button>
            )}
            <button type="button" className="btn btn--sm btn--primary" onClick={next}>
              {last ? 'Done' : 'Next'}
              {!last && <ChevronRight size={14} strokeWidth={2} aria-hidden="true" />}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
