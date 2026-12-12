/**
 * The design system itself: the colour table that the stylesheet and the
 * canvas-drawn parts of the interface share, the contrast every text colour
 * must meet, and the two controls whose behaviour people depend on — a
 * disabled button that says why, and tabs that answer the arrow keys.
 */

import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { render, screen } from '@testing-library/react';
import { useState } from 'react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { Button, Tabs } from '@/components/primitives';
import {
  CSS_VAR,
  DARK,
  LIGHT,
  PALETTES,
  type PaletteKey,
  type Theme,
} from '@/theme/palette';

const src = resolve(__dirname, '..');
const tokens = readFileSync(resolve(src, 'theme/tokens.css'), 'utf8');

/** Every component file in the application, the test files aside. */
function componentFiles(from = ''): string[] {
  return readdirSync(resolve(src, from), { withFileTypes: true }).flatMap((entry) => {
    const path = from ? `${from}/${entry.name}` : entry.name;
    if (entry.isDirectory()) return entry.name === 'test' ? [] : componentFiles(path);
    return entry.name.endsWith('.tsx') ? [path] : [];
  });
}

const ROOT_BLOCK = tokens.slice(tokens.indexOf(':root {'), tokens.indexOf("[data-theme='dark']"));
const DARK_BLOCK = tokens.slice(tokens.indexOf("[data-theme='dark']"));

/** The declared value of one custom property, in one theme's block. */
function declared(name: string, theme: Theme): string | null {
  const block = theme === 'dark' ? DARK_BLOCK : ROOT_BLOCK;
  const match = block.match(new RegExp(`${name}:\\s*([^;]+);`));
  return match ? match[1].trim().toLowerCase() : null;
}

const THEMES: Theme[] = ['light', 'dark'];

/** Relative luminance, as WCAG 2.1 defines it. */
function luminance(hex: string): number {
  const channels = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
  const linear = channels.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

function contrast(a: string, b: string): number {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (light + 0.05) / (dark + 0.05);
}

describe('one colour table for the stylesheet and the canvas', () => {
  it.each(THEMES)('declares every %s colour in tokens.css with the same value', (theme) => {
    const palette = PALETTES[theme];
    const mismatched = (Object.keys(LIGHT) as PaletteKey[])
      .map((key) => ({ key, css: declared(CSS_VAR[key], theme), ts: palette[key].toLowerCase() }))
      .filter((entry) => entry.css !== entry.ts);
    expect(mismatched).toEqual([]);
  });

  it('gives the dark theme a value for every colour the light theme has', () => {
    expect(Object.keys(DARK).sort()).toEqual(Object.keys(LIGHT).sort());
  });

  it('really does change: the two themes share no surface or ink', () => {
    for (const key of ['canvas', 'surface', 'ink', 'inkMuted'] as PaletteKey[]) {
      expect(DARK[key]).not.toBe(LIGHT[key]);
    }
  });
});

describe('every colour used as text passes WCAG AA', () => {
  // The colours the stylesheet sets `color` to, at body size or smaller.
  const textColours: PaletteKey[] = [
    'ink',
    'inkMuted',
    'success',
    'warning',
    'critical',
    'info',
    'accentInk',
  ];

  const pairs = THEMES.flatMap((theme) => textColours.map((key) => [theme, key] as const));

  it.each(pairs)('in the %s theme, %s reads on a surface', (theme, key) => {
    const palette = PALETTES[theme];
    expect(contrast(palette[key], palette.surface)).toBeGreaterThanOrEqual(4.5);
  });

  it.each(pairs)('in the %s theme, %s reads on the canvas', (theme, key) => {
    const palette = PALETTES[theme];
    expect(contrast(palette[key], palette.canvas)).toBeGreaterThanOrEqual(4.5);
  });

  it('in daylight, the accent is too light to carry white text, which is why accent ink exists', () => {
    expect(contrast(LIGHT.accent, LIGHT.onInk)).toBeLessThan(4.5);
    expect(contrast(LIGHT.accentInk, LIGHT.onInk)).toBeGreaterThanOrEqual(4.5);
  });

  it.each(THEMES)('in the %s theme every solid button carries its own label', (theme) => {
    const palette = PALETTES[theme];
    for (const key of ['ink', 'accentInk', 'inkHover', 'accentInkHover'] as PaletteKey[]) {
      expect(contrast(palette[key], palette.onInk)).toBeGreaterThanOrEqual(4.5);
    }
  });

  it.each(THEMES)('in the %s theme, every mark stands off the surface it is drawn on', (theme) => {
    // Marks, borders and chart fills carry meaning by position and label too,
    // so they meet the 3:1 bar for non-text content rather than the 4.5:1 one.
    const marks: PaletteKey[] = [
      'inkSubtle',
      'classInteractive',
      'classGaming',
      'classStreaming',
      'classBulk',
      'classWebVoice',
      'classUnknown',
      'modeSimulation',
      'modeLive',
      'modeReplay',
    ];
    const palette = PALETTES[theme];
    for (const key of [...marks, 'accent' as PaletteKey]) {
      expect(contrast(palette[key], palette.surface)).toBeGreaterThanOrEqual(3);
    }
  });

  it('never sets text to a colour that only meets the mark threshold', () => {
    // ink-subtle and ink-tertiary are borders, marks and disabled text only.
    const asText = tokens.match(/color:\s*var\(--ink-subtle\)/g) ?? [];
    expect(asText).toEqual([]);
    for (const sheet of ['theme/global.css', 'theme/landing.css']) {
      const text = readFileSync(resolve(src, sheet), 'utf8');
      const strayed = text.match(/(?<!-)color:\s*var\(--ink-subtle\)/g) ?? [];
      expect(strayed, sheet).toEqual([]);
    }
  });
});

describe('a button that cannot be used says why', () => {
  it('shows the reason as text and names it as the button’s description', () => {
    render(
      <Button disabledReason="This baseline runs only on the live laboratory.">Start run</Button>,
    );
    const button = screen.getByRole('button', { name: 'Start run' });
    expect(button).toBeDisabled();
    const reason = screen.getByText('This baseline runs only on the live laboratory.');
    expect(button).toHaveAttribute('aria-describedby', reason.id);
  });

  it('does not fire while it is waiting for the action it already started', async () => {
    const onClick = vi.fn();
    const user = userEvent.setup();
    render(
      <Button pending pendingLabel="Starting…" onClick={onClick}>
        Start run
      </Button>,
    );
    await user.click(screen.getByRole('button', { name: /Starting/ }));
    expect(onClick).not.toHaveBeenCalled();
  });
});

describe('tabs answer the keyboard', () => {
  const TABS = [
    { id: 'a', label: 'Disc image download' },
    { id: 'b', label: 'Speed drop' },
    { id: 'c', label: 'Many devices' },
  ];

  function Harness({ onSelect }: { onSelect?: (id: string) => void }) {
    const [selected, setSelected] = useState('a');
    return (
      <Tabs
        label="Scenario"
        items={TABS}
        selected={selected}
        onSelect={(id) => {
          setSelected(id);
          onSelect?.(id);
        }}
      >
        <p>Showing {TABS.find((t) => t.id === selected)!.label}.</p>
      </Tabs>
    );
  }

  it('exposes the chosen scenario and its panel', () => {
    render(<Harness />);
    expect(screen.getByRole('tablist', { name: 'Scenario' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { selected: true })).toHaveTextContent('Disc image download');
    expect(screen.getByRole('tabpanel')).toHaveTextContent('Showing Disc image download.');
  });

  it('keeps only the chosen tab in the tab order', () => {
    render(<Harness />);
    expect(screen.getByRole('tab', { name: 'Disc image download' })).toHaveAttribute('tabindex', '0');
    expect(screen.getByRole('tab', { name: 'Speed drop' })).toHaveAttribute('tabindex', '-1');
  });

  it('moves with the arrow keys, wraps at the ends, and jumps with Home and End', async () => {
    const onSelect = vi.fn();
    const user = userEvent.setup();
    render(<Harness onSelect={onSelect} />);

    screen.getByRole('tab', { name: 'Disc image download' }).focus();
    await user.keyboard('{ArrowRight}');
    expect(onSelect).toHaveBeenLastCalledWith('b');
    expect(screen.getByRole('tab', { name: 'Speed drop' })).toHaveFocus();

    await user.keyboard('{End}');
    expect(onSelect).toHaveBeenLastCalledWith('c');

    // Past the last tab, the selection comes back round to the first.
    await user.keyboard('{ArrowRight}');
    expect(onSelect).toHaveBeenLastCalledWith('a');

    await user.keyboard('{ArrowLeft}');
    expect(onSelect).toHaveBeenLastCalledWith('c');

    await user.keyboard('{Home}');
    expect(onSelect).toHaveBeenLastCalledWith('a');
    expect(screen.getByRole('tabpanel')).toHaveTextContent('Showing Disc image download.');
  });
});

describe('the visual tells this redesign removed stay removed', () => {
  const sources = componentFiles().map((file) => ({
    file,
    text: readFileSync(resolve(src, file), 'utf8'),
  }));
  const stylesheets = ['theme/global.css', 'theme/landing.css', 'theme/tokens.css'].map((file) => ({
    file,
    text: readFileSync(resolve(src, file), 'utf8'),
  }));

  it('has sources to check', () => {
    expect(sources.length).toBeGreaterThan(20);
  });

  it('draws every icon from the icon set, never from a text glyph', () => {
    // Glyphs scale and read unpredictably, and screen readers announce them.
    const glyphs = /[★◉▤⚙▶✓✗⚠●▲▼]/;
    const found = sources.filter(({ text }) => glyphs.test(text)).map(({ file }) => file);
    expect(found).toEqual([]);
  });

  it('joins no meta string with a middle dot', () => {
    const found = sources.filter(({ text }) => /·/.test(text)).map(({ file }) => file);
    expect(found).toEqual([]);
  });

  it('sets no colour in a component, so the palette stays the only source', () => {
    const hex = /#[0-9a-fA-F]{3,8}\b/;
    const found = sources.filter(({ text }) => hex.test(text)).map(({ file }) => file);
    expect(found).toEqual([]);
  });

  it('uses no gradient, glow or drop shadow for depth', () => {
    for (const { file, text } of stylesheets) {
      // A gradient used as a mask fades an edge; it paints nothing, so it is
      // read past. What this guard is for is the colour wash, so a gradient
      // that only steps between a hairline token and transparent — the way a
      // ruled grid is drawn — is allowed, and anything with a colour in it is
      // not.
      const painted = text.replace(/(?:-webkit-)?mask-image:[^;]+;/g, '');
      const washes = (painted.match(/[a-z-]*gradient\([^;]+\)/g) ?? []).filter(
        (rule) => /var\(--(?!hairline)/.test(rule) || /#|rgb|hsl|\b(?:black|white)\b/.test(rule),
      );
      expect(washes, file).toEqual([]);
      // Hairline rings drawn with `inset` are borders, not shadows.
      const shadows = (text.match(/box-shadow:[^;]+;/g) ?? []).filter(
        (rule) => !rule.includes('inset') && !rule.includes('--focus-ring'),
      );
      expect(shadows, file).toEqual([]);
    }
  });

  it('names every colour in tokens.css, so the stylesheet repeats none', () => {
    const globals = readFileSync(resolve(src, 'theme/global.css'), 'utf8');
    expect(globals.match(/#[0-9a-fA-F]{3,8}\b/g) ?? []).toEqual([]);
  });

  it('writes no label in tracked capitals, bar the one the client asked for', () => {
    // The landing hero's masthead line is capitalised on purpose and by
    // request. It is the only one: a capitalised label above every heading is
    // the tell this guard exists to catch.
    for (const { file, text } of stylesheets) {
      const rules = text.match(/[^{}]+\{[^}]*text-transform:\s*uppercase[^}]*\}/g) ?? [];
      const selectors = rules.map((rule) => rule.slice(0, rule.indexOf('{')).trim());
      expect(selectors, file).toEqual(
        file === 'theme/landing.css' ? ['.home-hero__eyebrow'] : [],
      );
    }
  });

  it('appends no arrow to a link or button label', () => {
    // An arrow between two measured values is content; one after a label is decoration.
    const decorative = /(?:>|\s)[A-Za-z][^<>{}]*\s→\s*(?:<\/|})/;
    const found = sources.filter(({ text }) => decorative.test(text)).map(({ file }) => file);
    expect(found).toEqual([]);
  });
});
