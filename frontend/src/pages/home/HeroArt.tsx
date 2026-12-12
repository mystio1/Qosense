/**
 * The floating cards at the edges of the hero.
 *
 * The two sparklines are drawn from the recorded laboratory series in
 * `src/data/hero_series.json`, and the two figures come from the same file.
 * The traffic classes and the safety checklist are names, not measurements.
 */

import { Check } from 'lucide-react';
import type { CSSProperties } from 'react';

type Point = [number, number | null];

function sparkPath(points: Point[], width: number, height: number, top: number): string {
  const step = Math.max(1, Math.floor(points.length / 60));
  let d = '';
  let pen = false;
  const last = points[points.length - 1]?.[0] || 1;
  points.forEach(([t, v], i) => {
    if (i % step !== 0) return;
    if (v === null) {
      pen = false;
      return;
    }
    const x = (t / last) * width;
    const y = height - Math.min(1, v / top) * (height - 4) - 2;
    d += `${pen ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`;
    pen = true;
  });
  return d;
}

function Spark({ points, top, tone }: { points: Point[]; top: number; tone: 'bad' | 'good' }) {
  return (
    <svg className={`spark spark--${tone}`} viewBox="0 0 168 56" aria-hidden="true" focusable="false">
      <line className="spark__base" x1="0" x2="168" y1="54" y2="54" />
      <path d={sparkPath(points, 168, 56, top)} pathLength={1} />
    </svg>
  );
}

const CLASSES = [
  { name: 'Video call', kind: 'Interactive', tone: 'interactive' },
  { name: 'Large download', kind: 'Bulk', tone: 'bulk' },
  { name: 'Online game', kind: 'Gaming', tone: 'gaming' },
] as const;

const CHECKS = ['Policy approved', 'Read back from Linux', 'Delay verified'] as const;

export function HeroArt({
  without,
  withQoSense,
  peak,
  settled,
}: {
  without: Point[];
  withQoSense: Point[];
  peak: number | null;
  settled: number | null;
}) {
  const top = Math.max(peak ?? 0, 100);
  return (
    <div className="hero-art" aria-hidden="true">
      <div className="hero-card hero-card--a" data-depth="1">
        <span className="hero-card__label">Without QoSense</span>
        <Spark points={without} top={top} tone="bad" />
        {peak !== null && (
          <span className="hero-card__figure">
            peaks at <strong className="num">{peak.toFixed(0)} ms</strong>
          </span>
        )}
      </div>

      <div className="hero-card hero-card--b" data-depth="2">
        <span className="hero-card__label">Traffic sorted by behaviour</span>
        <ul className="hero-classes">
          {CLASSES.map((c, i) => (
            <li key={c.name} style={{ '--i': i } as CSSProperties}>
              <span className={`hero-classes__dot hero-classes__dot--${c.tone}`} />
              <span className="hero-classes__name">{c.name}</span>
              <span className="hero-classes__kind">{c.kind}</span>
            </li>
          ))}
        </ul>
      </div>

      <div className="hero-card hero-card--c" data-depth="2">
        <span className="hero-card__label">Every change is checked</span>
        <ul className="hero-checks">
          {CHECKS.map((c, i) => (
            <li key={c} style={{ '--i': i } as CSSProperties}>
              <span className="hero-checks__tick">
                <Check size={12} strokeWidth={3} />
              </span>
              {c}
            </li>
          ))}
        </ul>
      </div>

      <div className="hero-card hero-card--d" data-depth="1">
        <span className="hero-card__label">With QoSense</span>
        <Spark points={withQoSense} top={top} tone="good" />
        {settled !== null && (
          <span className="hero-card__figure">
            settles at <strong className="num hero-card__good">{settled.toFixed(1)} ms</strong>
          </span>
        )}
      </div>
    </div>
  );
}
