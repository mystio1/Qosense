/**
 * Every colour in the interface, in one place, for both themes.
 *
 * `tokens.css` declares the same values as CSS custom properties for the
 * stylesheet; the charts and the three-dimensional scene read them from here,
 * because WebGL materials and SVG attributes cannot use `var(--…)`. A unit
 * test (`design.test.tsx`) fails if the two ever disagree, in either theme.
 *
 * Visual direction: `docs/design/DESIGN_REFERENCE.md`. In daylight, a warm
 * cream canvas, white surfaces on hairline borders, charcoal ink and one
 * orange accent that marks QoSense's own result and its primary action. The
 * dark theme keeps that structure and warmth: the cream becomes the ink and
 * the ink becomes the canvas, and the accent lifts just enough to carry its
 * own weight against a dark surface.
 */

export type Theme = 'light' | 'dark';

/** How the reader chose their theme. `system` follows the operating system. */
export type ThemePreference = Theme | 'system';

export const LIGHT = {
  // Surfaces
  canvas: '#f5f1ec',
  surface: '#ffffff',
  surface2: '#ebe7e1',
  hairline: '#d3cec6',
  hairlineSoft: '#ebe7e1',

  // Ink
  ink: '#111111',
  inkMuted: '#626260',
  inkSubtle: '#7b7b78',
  inkTertiary: '#9c9fa5',
  onInk: '#ffffff',

  // The one accent: QoSense's own result and its primary action.
  accent: '#ff5600',
  accentInk: '#c23f00',
  inkHover: '#000000',
  accentInkHover: '#a83600',

  // Status, as text (all at least 4.5:1 on both the surface and the canvas).
  success: '#0a7d33',
  warning: '#a35200',
  critical: '#c41c1c',
  info: '#1f5fbf',

  // Traffic classes: chart marks and the scene (all at least 3:1).
  classInteractive: '#1f7fd1',
  classGaming: '#d4145a',
  classStreaming: '#e04800',
  classBulk: '#0007cb',
  classWebVoice: '#0b8a3e',
  classUnknown: '#7b7b78',

  // Data modes.
  modeSimulation: '#626260',
  modeLive: '#0a7d33',
  modeReplay: '#1f5fbf',
} as const;

export type Palette = { -readonly [K in keyof typeof LIGHT]: string };
export type PaletteKey = keyof typeof LIGHT;

export const DARK: Palette = {
  canvas: '#15120f',
  surface: '#1c1917',
  surface2: '#262220',
  hairline: '#3a3530',
  hairlineSoft: '#2b2724',

  ink: '#f5f1ec',
  inkMuted: '#b8b2a8',
  inkSubtle: '#8f8980',
  inkTertiary: '#6b665f',
  // In the dark theme a solid button is light with dark text, so the colour
  // that sits on top of ink is the canvas rather than white.
  onInk: '#15120f',

  accent: '#ff7a33',
  accentInk: '#ff8a4d',
  inkHover: '#ffffff',
  accentInkHover: '#ffa570',

  success: '#4fc97a',
  warning: '#e0a33a',
  critical: '#ff6b6b',
  info: '#79b0f5',

  classInteractive: '#4ea8f5',
  classGaming: '#ff5f8f',
  classStreaming: '#ff7a3d',
  classBulk: '#8b93ff',
  classWebVoice: '#3fc77a',
  classUnknown: '#9a948b',

  modeSimulation: '#b8b2a8',
  modeLive: '#4fc97a',
  modeReplay: '#79b0f5',
};

export const PALETTES: Record<Theme, Palette> = { light: LIGHT, dark: DARK };

/** CSS custom-property name for each palette entry, as declared in tokens.css. */
export const CSS_VAR: Record<PaletteKey, string> = {
  canvas: '--canvas',
  surface: '--surface',
  surface2: '--surface-2',
  hairline: '--hairline',
  hairlineSoft: '--hairline-soft',
  ink: '--ink',
  inkMuted: '--ink-muted',
  inkSubtle: '--ink-subtle',
  inkTertiary: '--ink-tertiary',
  onInk: '--on-ink',
  accent: '--accent',
  accentInk: '--accent-ink',
  inkHover: '--ink-hover',
  accentInkHover: '--accent-ink-hover',
  success: '--success',
  warning: '--warning',
  critical: '--critical',
  info: '--info',
  classInteractive: '--class-interactive',
  classGaming: '--class-gaming',
  classStreaming: '--class-streaming',
  classBulk: '--class-bulk',
  classWebVoice: '--class-web-voice',
  classUnknown: '--class-unknown',
  modeSimulation: '--mode-simulation',
  modeLive: '--mode-live',
  modeReplay: '--mode-replay',
};

/**
 * Materials for the three-dimensional scene, in the same quiet register as the
 * page it sits on. Nothing glows; colour in the scene means a traffic class or
 * the accent, never decoration.
 */
const SCENE_LIGHT = {
  clear: LIGHT.surface,
  floor: '#efeae3',
  floorEdge: '#e2dcd3',
  gridMajor: '#cfc8bd',
  gridMinor: '#e2dcd3',
  slab: '#e6e0d7',
  panel: '#dcd6cd',
  chassis: '#d9d3ca',
  chassisDark: '#bfb8ae',
  metal: '#a8a196',
  metalDark: '#8c867c',
  screen: '#2b2b2b',
  furniture: '#d3ccc1',
  furnitureDark: '#c4bcaf',
  plant: '#9fb49b',
  plantDark: '#88a184',
  lamp: '#f3e6cf',
  linkIdle: '#c2bbb1',
  wan: LIGHT.inkSubtle,
  label: LIGHT.ink,
  light: '#ffffff',
  warmLight: '#fff6ea',
  none: '#000000',
  queueEmpty: LIGHT.surface2,
  node2d: LIGHT.surface,
  node2dAlt: LIGHT.canvas,
} as const;

export type SceneColours = { -readonly [K in keyof typeof SCENE_LIGHT]: string };

const SCENE_DARK: SceneColours = {
  clear: DARK.surface,
  floor: '#211d1a',
  floorEdge: '#2c2724',
  gridMajor: '#3d3732',
  gridMinor: '#2c2724',
  slab: '#282321',
  panel: '#322c28',
  chassis: '#38322d',
  chassisDark: '#2a2521',
  metal: '#5a534b',
  metalDark: '#443e38',
  screen: '#0d0b0a',
  furniture: '#302a26',
  furnitureDark: '#272220',
  plant: '#54705a',
  plantDark: '#445c4a',
  lamp: '#4a3f2e',
  linkIdle: '#4a443d',
  wan: DARK.inkSubtle,
  label: DARK.ink,
  light: '#cfd6e0',
  warmLight: '#ffd9a8',
  none: '#000000',
  queueEmpty: DARK.surface2,
  node2d: DARK.surface,
  node2dAlt: DARK.surface2,
};

export const SCENES: Record<Theme, SceneColours> = { light: SCENE_LIGHT, dark: SCENE_DARK };

// --------------------------------------------------------------- the live theme

let active: Theme = 'light';

/**
 * Point the live `PALETTE` and `SCENE` objects at a theme, and tell the
 * document which one is showing so the stylesheet follows.
 *
 * React components re-render from the store's own `theme` value; this keeps
 * the colours the canvas-drawn parts read in step with the stylesheet, without
 * threading a palette through every scene and chart component.
 */
export function applyTheme(theme: Theme): void {
  active = theme;
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.colorScheme = theme;
  }
}

export function activeTheme(): Theme {
  return active;
}

/** Reads one colour of whichever theme is showing. */
function live<T extends object>(source: Record<Theme, T>): T {
  const target = {} as T;
  for (const key of Object.keys(source.light) as (keyof T)[]) {
    Object.defineProperty(target, key, {
      enumerable: true,
      get: () => source[active][key],
    });
  }
  return Object.freeze(target);
}

/** The colours of whichever theme is showing. Read these, do not copy them. */
export const PALETTE: Palette = live(PALETTES);
export const SCENE: SceneColours = live(SCENES);

/**
 * A named map of palette entries that follows the theme, for the places that
 * speak in roles — "the interactive class", "the grid" — rather than colours.
 */
export function fromPalette<K extends string>(map: Record<K, PaletteKey>): Record<K, string> {
  const target = {} as Record<K, string>;
  for (const [name, key] of Object.entries(map) as [K, PaletteKey][]) {
    Object.defineProperty(target, name, { enumerable: true, get: () => PALETTE[key] });
  }
  return Object.freeze(target);
}
