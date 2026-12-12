/**
 * Small motion helpers shared by the pages. Each one degrades to the finished
 * state when the browser has no IntersectionObserver (and in tests), or when
 * the reader asks for reduced motion, so nothing is ever left hidden.
 */

import { type RefObject, useEffect, useState } from 'react';

export function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
    : true;
}

/**
 * How long to wait for an observer to say anything at all before deciding it
 * will not. A real IntersectionObserver reports on its first frame, whether
 * the element is on screen or not, so this only ever fires where the browser
 * has one that does not work — and then every section is shown at once.
 */
const PATIENCE_MS = 2500;

/** Set the first time any observer calls back; after that the timers stop. */
let observerAnswered = false;

/**
 * Set once the wait above has run out. From then on nothing hides at all,
 * including a section that mounts later, such as one waiting on results.
 */
let gaveUp = false;

/** Every section still waiting to be seen, so giving up can show them all. */
const waiting = new Set<(seen: boolean) => void>();

/** Forget what the observers did. Tests only. */
export function resetMotion(): void {
  observerAnswered = false;
  gaveUp = false;
  waiting.clear();
}

/** True once the element has entered the viewport (and stays true by default). */
export function useInView<T extends Element>(
  ref: RefObject<T | null>,
  { once = true, margin = '0px 0px -12% 0px' }: { once?: boolean; margin?: string } = {},
): boolean {
  const supported = typeof IntersectionObserver !== 'undefined';
  const [seen, setSeen] = useState(!supported || gaveUp);

  useEffect(() => {
    const node = ref.current;
    if (!node || typeof IntersectionObserver === 'undefined') return;
    let patience = 0;
    waiting.add(setSeen);
    const observer = new IntersectionObserver(
      (entries) => {
        observerAnswered = true;
        window.clearTimeout(patience);
        for (const entry of entries) {
          if (entry.isIntersecting) {
            setSeen(true);
            if (once) observer.disconnect();
          } else if (!once) {
            setSeen(false);
          }
        }
      },
      { rootMargin: margin, threshold: 0.05 },
    );
    // The failsafe: a section must never stay invisible because an observer
    // never spoke. It is cancelled by the first callback, which is immediate.
    if (!observerAnswered) {
      patience = window.setTimeout(() => {
        if (observerAnswered) return;
        gaveUp = true;
        // Every section, not only this one: once the observers are not to be
        // trusted, the whole page shows itself at once.
        for (const show of waiting) show(true);
      }, PATIENCE_MS);
    }
    observer.observe(node);
    return () => {
      waiting.delete(setSeen);
      window.clearTimeout(patience);
      observer.disconnect();
    };
  }, [ref, once, margin]);

  return seen;
}

/** Scroll position as 0..1 of the page, updated on animation frames. */
export function useScrollProgress(): number {
  const [progress, setProgress] = useState(0);
  useEffect(() => {
    let frame = 0;
    const update = () => {
      frame = 0;
      const max = document.documentElement.scrollHeight - window.innerHeight;
      setProgress(max > 0 ? Math.min(1, Math.max(0, window.scrollY / max)) : 0);
    };
    const onScroll = () => {
      if (!frame) frame = requestAnimationFrame(update);
    };
    update();
    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', onScroll);
    return () => {
      window.removeEventListener('scroll', onScroll);
      window.removeEventListener('resize', onScroll);
      if (frame) cancelAnimationFrame(frame);
    };
  }, []);
  return progress;
}

/**
 * Writes --px and --py (-1..1) on the element as the pointer moves over it, so
 * CSS can offset layers by different amounts without re-rendering React.
 */
export function usePointerParallax<T extends HTMLElement>(ref: RefObject<T | null>): void {
  useEffect(() => {
    const node = ref.current;
    if (!node || prefersReducedMotion()) return;
    let frame = 0;
    let x = 0;
    let y = 0;
    const apply = () => {
      frame = 0;
      node.style.setProperty('--px', x.toFixed(3));
      node.style.setProperty('--py', y.toFixed(3));
    };
    const onMove = (event: PointerEvent) => {
      const box = node.getBoundingClientRect();
      x = ((event.clientX - box.left) / box.width) * 2 - 1;
      y = ((event.clientY - box.top) / box.height) * 2 - 1;
      if (!frame) frame = requestAnimationFrame(apply);
    };
    node.addEventListener('pointermove', onMove);
    return () => {
      node.removeEventListener('pointermove', onMove);
      if (frame) cancelAnimationFrame(frame);
    };
  }, [ref]);
}
