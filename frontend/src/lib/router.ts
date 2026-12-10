/**
 * A small router on the History API. No dependency: the app has four pages.
 *
 *   /                                  Home
 *   /run                               Run (watch or start a run)
 *   /results?scenario=<id>             Results
 *   /details?section=<section>         Under the hood
 *
 * Both hosting paths already serve index.html for any unknown path
 * (render.yaml rewrite; backend/app/main.py serve_spa), so deep links and
 * reloads work.
 */

export type PageId = 'start' | 'run' | 'realdata' | 'results' | 'details';

export type DetailsSection = 'traffic' | 'models' | 'controller' | 'safety' | 'performance';

export const DETAILS_SECTIONS: { id: DetailsSection; label: string }[] = [
  { id: 'traffic', label: 'Traffic' },
  { id: 'models', label: 'Models' },
  { id: 'controller', label: 'Controller' },
  { id: 'safety', label: 'Safety and logs' },
  { id: 'performance', label: 'Performance' },
];

/**
 * Older page names, still accepted so a call such as setPage('experiments')
 * lands somewhere sensible.
 */
export type LegacyPageId =
  | 'overview'
  | 'experiments'
  | 'traffic'
  | 'intelligence'
  | 'controller'
  | 'performance'
  | 'safety'
  | 'settings';

export type PageTarget = PageId | LegacyPageId;

export interface Route {
  page: PageId;
  section: DetailsSection;
  /** Present only for the settings shortcut. */
  openSettings?: boolean;
}

const LEGACY: Record<LegacyPageId, Route> = {
  overview: { page: 'run', section: 'traffic' },
  experiments: { page: 'run', section: 'traffic' },
  traffic: { page: 'details', section: 'traffic' },
  intelligence: { page: 'details', section: 'models' },
  controller: { page: 'details', section: 'controller' },
  performance: { page: 'details', section: 'performance' },
  safety: { page: 'details', section: 'safety' },
  settings: { page: 'start', section: 'traffic', openSettings: true },
};

const PATHS: Record<PageId, string> = {
  start: '/',
  run: '/run',
  realdata: '/real-data',
  results: '/results',
  details: '/details',
};

function isSection(value: string | null): value is DetailsSection {
  return DETAILS_SECTIONS.some((s) => s.id === value);
}

export function resolveTarget(target: PageTarget, section?: DetailsSection): Route {
  if (target in LEGACY) return LEGACY[target as LegacyPageId];
  return { page: target as PageId, section: section ?? 'traffic' };
}

export function parseLocation(loc: Pick<Location, 'pathname' | 'search'> = window.location): Route {
  const path = loc.pathname.replace(/\/+$/, '') || '/';
  const params = new URLSearchParams(loc.search);
  const sectionParam = params.get('section');
  const section: DetailsSection = isSection(sectionParam) ? sectionParam : 'traffic';
  const page = (Object.keys(PATHS) as PageId[]).find((id) => PATHS[id] === path) ?? 'start';
  return { page, section };
}

export function hrefFor(page: PageId, section?: DetailsSection): string {
  if (page === 'details') return `${PATHS.details}?section=${section ?? 'traffic'}`;
  return PATHS[page];
}

/** Push a new history entry unless the URL is already the one asked for. */
export function pushRoute(page: PageId, section: DetailsSection): void {
  const next = hrefFor(page, page === 'details' ? section : undefined);
  const current = `${window.location.pathname}${window.location.search}`;
  if (current !== next) window.history.pushState({ page, section }, '', next);
}

/** Read one query parameter of the current URL. */
export function readQuery(name: string): string | null {
  return new URLSearchParams(window.location.search).get(name);
}

/** Change one query parameter without adding a history entry. */
export function writeQuery(name: string, value: string | null): void {
  const url = new URL(window.location.href);
  if (value === null) url.searchParams.delete(name);
  else url.searchParams.set(name, value);
  window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}`);
}
