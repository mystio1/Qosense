/** Reveal-on-scroll and count-up wrappers. See src/lib/motion.ts for the fallbacks. */

import { type CSSProperties, type ElementType, type ReactNode, useEffect, useRef, useState } from 'react';

import { prefersReducedMotion, useInView } from '@/lib/motion';

export function Reveal({
  children,
  delay = 0,
  as: Tag = 'div',
  className,
}: {
  children: ReactNode;
  /** Stagger, in milliseconds. */
  delay?: number;
  as?: ElementType;
  className?: string;
}) {
  const ref = useRef<HTMLElement>(null);
  const inView = useInView(ref);
  return (
    <Tag
      ref={ref}
      className={`reveal${inView ? ' reveal--in' : ''}${className ? ` ${className}` : ''}`}
      style={{ '--reveal-delay': `${delay}ms` } as CSSProperties}
    >
      {children}
    </Tag>
  );
}

/**
 * Shows a formatted measurement such as "270.6 ms" and, the first time it
 * scrolls into view, counts up to it. The final text is always the exact
 * published value; only the first number in the string is animated.
 */
export function CountText({ text, duration = 1100 }: { text: string; duration?: number }) {
  const ref = useRef<HTMLSpanElement>(null);
  const inView = useInView(ref, { margin: '0px 0px -8% 0px' });
  const [shown, setShown] = useState(text);

  useEffect(() => {
    const match = text.match(/-?\d+(\.\d+)?/);
    if (!inView || !match || prefersReducedMotion()) {
      setShown(text);
      return;
    }
    const target = Number(match[0]);
    const digits = match[1] ? match[1].length - 1 : 0;
    const from = match.index ?? 0;
    const start = performance.now();
    let frame = 0;
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - t, 4);
      const value = (target * eased).toFixed(digits);
      setShown(text.slice(0, from) + value + text.slice(from + match[0].length));
      if (t < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [inView, text, duration]);

  return (
    <span ref={ref} className="num">
      {shown}
    </span>
  );
}
