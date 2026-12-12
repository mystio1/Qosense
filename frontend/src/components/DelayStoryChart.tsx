/**
 * The Home page's opening chart: the extra delay a video call saw over two
 * real laboratory runs of the same test, one without QoSense and one with it,
 * as a large download starts.
 *
 * Every point is a recorded measurement from `src/data/hero_series.json`,
 * exported from the curated recordings by
 * `backend/evaluation/export_hero_series.py`. Nothing is smoothed or invented.
 *
 * The drawing replays when the component is remounted with a new key, which
 * is what the "Replay the drawing" control on the Home page does.
 */

import { useMemo } from 'react';

import hero from '@/data/hero_series.json';

type Point = [number, number | null];

interface HeroLine {
  recording_id: string | null;
  recorded_at: string | null;
  points: Point[];
}

const WIDTH = 640;
const HEIGHT = 280;
const M = { top: 16, right: 12, bottom: 28, left: 44 };
const PLOT_W = WIDTH - M.left - M.right;
const PLOT_H = HEIGHT - M.top - M.bottom;

function median(values: number[]): number | null {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

/** An SVG path that breaks wherever a measurement is missing. */
function pathFor(points: Point[], x: (t: number) => number, y: (v: number) => number): string {
  let d = '';
  let pen = false;
  for (const [t, v] of points) {
    if (v === null) {
      pen = false;
      continue;
    }
    d += `${pen ? 'L' : 'M'}${x(t).toFixed(1)},${y(v).toFixed(1)}`;
    pen = true;
  }
  return d;
}

function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
    : true;
}

export function DelayStoryChart() {
  const without = hero.lines.without as unknown as HeroLine;
  const withQoSense = hero.lines.with as unknown as HeroLine;
  const duration = hero.duration_seconds ?? 120;
  const start = hero.download_start_seconds ?? 0;

  const model = useMemo(() => {
    const all = [...without.points, ...withQoSense.points]
      .map(([, v]) => v)
      .filter((v): v is number => v !== null);
    const top = Math.max(100, Math.ceil(Math.max(...all) / 100) * 100);
    const x = (t: number) => M.left + (t / duration) * PLOT_W;
    const y = (v: number) => M.top + PLOT_H - (v / top) * PLOT_H;
    const after = (line: HeroLine) =>
      median(line.points.filter(([t, v]) => t >= start + 5 && v !== null).map(([, v]) => v as number));
    return {
      top,
      x,
      y,
      yTicks: Array.from({ length: top / 100 + 1 }, (_, i) => i * 100),
      xTicks: Array.from({ length: Math.floor(duration / 20) + 1 }, (_, i) => i * 20),
      withoutPath: pathFor(without.points, x, y),
      withPath: pathFor(withQoSense.points, x, y),
      withoutMedian: after(without),
      withMedian: after(withQoSense),
    };
  }, [without, withQoSense, duration, start]);

  const animate = !prefersReducedMotion();
  const recorded = without.recorded_at?.slice(0, 10);
  const summary =
    model.withoutMedian !== null && model.withMedian !== null
      ? `Once the download starts, the call's extra delay is a median of ${Math.round(
          model.withoutMedian,
        )} ms without QoSense and ${Math.round(model.withMedian)} ms with QoSense.`
      : 'Extra delay on the video call, without and with QoSense.';

  return (
    <figure className={`hero-chart${animate ? ' hero-chart--animate' : ''}`}>
      <div className="hero-chart__head">
        <span className="hero-chart__title">Extra delay on the video call</span>
        <span className="hero-chart__key" aria-hidden="true">
          <span>
            <span className="hero-chart__swatch hero-chart__swatch--without" />
            Without QoSense
          </span>
          <span>
            <span className="hero-chart__swatch hero-chart__swatch--with" />
            With QoSense
          </span>
        </span>
      </div>

      <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={summary}>
        {model.yTicks.map((v) => (
          <g key={`y${v}`}>
            <line
              className="hero-chart__grid"
              x1={M.left}
              x2={WIDTH - M.right}
              y1={model.y(v)}
              y2={model.y(v)}
            />
            <text className="hero-chart__axis" x={M.left - 8} y={model.y(v) + 4} textAnchor="end">
              {v === model.top ? `${v} ms` : v}
            </text>
          </g>
        ))}
        {model.xTicks.map((t) => (
          <text
            key={`x${t}`}
            className="hero-chart__axis"
            x={model.x(t)}
            y={HEIGHT - 8}
            textAnchor={t === 0 ? 'start' : t === duration ? 'end' : 'middle'}
          >
            {t === duration ? `${t} s` : t}
          </text>
        ))}

        <line
          className="hero-chart__marker"
          x1={model.x(start)}
          x2={model.x(start)}
          y1={M.top}
          y2={M.top + PLOT_H}
        />
        <text className="hero-chart__marker-label" x={model.x(start) + 6} y={M.top + 12}>
          Download starts
        </text>

        <path
          className="hero-chart__line hero-chart__line--without"
          d={model.withoutPath}
          pathLength={1}
        />
        <path
          className="hero-chart__line hero-chart__line--with"
          d={model.withPath}
          pathLength={1}
        />
      </svg>

      <figcaption className="hero-chart__source">
        {summary} Two recorded runs on our Ubuntu Linux laboratory
        {recorded ? `, ${recorded}` : ''}: real traffic and real Linux traffic control over an
        emulated 100 Mbps link.
      </figcaption>
    </figure>
  );
}
