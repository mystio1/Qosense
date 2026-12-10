/**
 * Application frame: the top bar, the run bar (only while a run exists), the
 * page, error toasts and the settings drawer.
 */

import { HelpCircle, Menu, Moon, Pause, Play, Settings, Square, Sun, X } from 'lucide-react';
import { type MouseEvent, type ReactNode, useEffect, useState } from 'react';

import { elapsedLabel, humanise } from '@/lib/format';
import { modeInfo } from '@/lib/modes';
import { type PageId, hrefFor } from '@/lib/router';
import { useTourStore } from '@/lib/tours';
import { useQoSenseStore } from '@/store/useQoSenseStore';
import { useThemeStore } from '@/theme/useTheme';
import { GuidedTour } from './GuidedTour';
import { Button, ConfirmButton, DataModeBadge, StatusText } from './primitives';
import { SettingsDrawer } from './SettingsDrawer';

const NAV: { id: PageId; label: string }[] = [
  { id: 'start', label: 'Home' },
  { id: 'run', label: 'Run' },
  { id: 'realdata', label: 'Real data' },
  { id: 'results', label: 'Results' },
  { id: 'details', label: 'Under the hood' },
];

/**
 * Light or dark, in one press. The first press takes the choice away from the
 * operating system; the settings drawer hands it back.
 */
function ThemeToggle() {
  const theme = useThemeStore((s) => s.theme);
  const toggle = useThemeStore((s) => s.toggle);
  const next = theme === 'dark' ? 'light' : 'dark';
  return (
    <button
      type="button"
      className="icon-button"
      aria-label={`Switch to the ${next} theme`}
      title={`Switch to the ${next} theme`}
      onClick={toggle}
    >
      {theme === 'dark' ? (
        <Sun size={18} strokeWidth={1.75} aria-hidden="true" />
      ) : (
        <Moon size={18} strokeWidth={1.75} aria-hidden="true" />
      )}
    </button>
  );
}

/** Replays the guide for whichever page the reader is on. */
function GuideButton() {
  const page = useQoSenseStore((s) => s.page);
  const start = useTourStore((s) => s.start);
  return (
    <button
      type="button"
      className="icon-button"
      aria-label="Show the guide for this page"
      title="Show the guide for this page"
      onClick={() => start(page)}
    >
      <HelpCircle size={18} strokeWidth={1.75} aria-hidden="true" />
    </button>
  );
}

/** Follow an in-app link without a page load; let modified clicks open a tab. */
export function useNavigate() {
  const setPage = useQoSenseStore((s) => s.setPage);
  return (event: MouseEvent<HTMLAnchorElement>, page: PageId) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
    event.preventDefault();
    setPage(page);
  };
}

function ConnectionStatus() {
  const bootstrapError = useQoSenseStore((s) => s.bootstrapError);
  const connection = useQoSenseStore((s) => s.connection);
  const experiment = useQoSenseStore((s) => s.experiment);

  let state: 'ok' | 'warn' | 'down' = 'ok';
  let text = 'Server connected';
  if (bootstrapError) {
    state = 'down';
    text = 'Server unreachable';
  } else if (experiment && connection === 'connecting') {
    state = 'warn';
    text = 'Connecting to run';
  } else if (experiment && (connection === 'closed' || connection === 'error')) {
    state = 'down';
    text = 'Reconnecting to run';
  } else if (experiment && connection === 'open') {
    text = 'Receiving run updates';
  }

  return (
    <span className={`connection connection--${state}`} role="status">
      <span className="connection__dot" aria-hidden="true" />
      <span className="connection__text">{text}</span>
    </span>
  );
}

function TopBar() {
  const page = useQoSenseStore((s) => s.page);
  const setSettingsOpen = useQoSenseStore((s) => s.setSettingsOpen);
  const navigate = useNavigate();
  const [menuOpen, setMenuOpen] = useState(false);

  // A chosen page closes the small-screen menu.
  useEffect(() => setMenuOpen(false), [page]);

  return (
    <header className="topbar">
      <div className="topbar__inner">
        <a
          href="/"
          className="wordmark"
          aria-label="QoSense home"
          onClick={(event) => navigate(event, 'start')}
        >
          QoSense
        </a>
        <nav
          id="main-nav"
          className={`nav${menuOpen ? ' nav--open' : ''}`}
          aria-label="Main"
        >
          {NAV.map((item) => (
            <a
              key={item.id}
              href={hrefFor(item.id)}
              className="nav__link"
              aria-current={page === item.id ? 'page' : undefined}
              onClick={(event) => navigate(event, item.id)}
            >
              {item.label}
            </a>
          ))}
        </nav>
        <div className="topbar__actions">
          <ConnectionStatus />
          <GuideButton />
          <ThemeToggle />
          <button
            type="button"
            className="icon-button"
            aria-label="Settings"
            onClick={() => setSettingsOpen(true)}
          >
            <Settings size={18} strokeWidth={1.75} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="icon-button menu-toggle"
            aria-label={menuOpen ? 'Close menu' : 'Open menu'}
            aria-expanded={menuOpen}
            aria-controls="main-nav"
            onClick={() => setMenuOpen((open) => !open)}
          >
            {menuOpen ? (
              <X size={18} strokeWidth={1.75} aria-hidden="true" />
            ) : (
              <Menu size={18} strokeWidth={1.75} aria-hidden="true" />
            )}
          </button>
        </div>
      </div>
    </header>
  );
}

/**
 * The one place a run is controlled from, visible on every page while a run
 * exists: what is running, where its data comes from, how far along it is.
 */
export function RunBar() {
  const experiment = useQoSenseStore((s) => s.experiment);
  const page = useQoSenseStore((s) => s.page);
  const pending = useQoSenseStore((s) => s.pendingAction);
  const busy = useQoSenseStore((s) => s.busy);
  const dropped = useQoSenseStore((s) => s.droppedEvents);
  const pause = useQoSenseStore((s) => s.pauseExperiment);
  const resume = useQoSenseStore((s) => s.resumeExperiment);
  const stop = useQoSenseStore((s) => s.stopExperiment);
  const navigate = useNavigate();

  if (!experiment) return null;

  const { config, status } = experiment;
  const running = status === 'RUNNING';
  const paused = status === 'PAUSED';
  const finished = status === 'COMPLETED' || status === 'STOPPED' || status === 'FAILED';
  const total = config.duration_seconds;
  const elapsed = Math.min(experiment.elapsed_seconds, total);
  const pct = total > 0 ? (elapsed / total) * 100 : 0;
  const mode = modeInfo(config.mode);

  return (
    <div className="runbar" role="region" aria-label="Current run" data-tour="runbar">
      <div className="runbar__inner">
        <div className="runbar__what">
          <DataModeBadge mode={config.data_mode} />
          <span className="runbar__title" title={config.scenario_name ?? config.scenario_id}>
            {config.scenario_name ?? config.scenario_id}
          </span>
          <span className="runbar__mode">{mode?.short ?? humanise(config.mode)}</span>
        </div>

        <div className="runbar__progress">
          {finished ? (
            <StatusText tone={status === 'FAILED' ? 'critical' : 'success'}>
              {status === 'COMPLETED' ? 'Finished' : humanise(status)}
            </StatusText>
          ) : (
            <>
              <span>{paused ? 'Paused' : running ? 'Running' : humanise(status)}</span>
              <span
                className="progress"
                role="progressbar"
                aria-label="Run progress"
                aria-valuemin={0}
                aria-valuemax={Math.round(total)}
                aria-valuenow={Math.round(elapsed)}
              >
                <span className="progress__fill" style={{ width: `${pct}%` }} />
              </span>
              <span>
                {elapsedLabel(elapsed)} / {elapsedLabel(total)}
              </span>
            </>
          )}
          {dropped > 0 && <StatusText tone="warning">{dropped} updates missed</StatusText>}
        </div>

        <div className="toolbar">
          {running && (
            <Button
              size="sm"
              icon={<Pause size={14} strokeWidth={2} aria-hidden="true" />}
              pending={pending === 'pause'}
              disabled={busy}
              onClick={() => void pause()}
            >
              Pause
            </Button>
          )}
          {paused && (
            <Button
              size="sm"
              icon={<Play size={14} strokeWidth={2} aria-hidden="true" />}
              pending={pending === 'resume'}
              disabled={busy}
              onClick={() => void resume()}
            >
              Resume
            </Button>
          )}
          {(running || paused) && (
            <ConfirmButton
              size="sm"
              icon={<Square size={12} strokeWidth={2} aria-hidden="true" />}
              pending={pending === 'stop'}
              disabled={busy}
              confirmLabel="Confirm stop"
              onConfirm={() => void stop()}
            >
              Stop run
            </ConfirmButton>
          )}
          {page !== 'run' && (
            <a
              href={hrefFor('run')}
              className="btn btn--sm btn--primary"
              onClick={(event) => navigate(event, 'run')}
            >
              Open run
            </a>
          )}
        </div>
      </div>
    </div>
  );
}

/** Errors from any action, shown wherever the person is. */
export function Toasts() {
  const actionError = useQoSenseStore((s) => s.actionError);
  const clear = useQoSenseStore((s) => s.clearActionError);
  return (
    <div className="toast-region" aria-live="assertive">
      {actionError && (
        <div className="toast" role="alert">
          <span className="toast__text">{actionError}</span>
          <button
            type="button"
            className="icon-button"
            aria-label="Dismiss"
            onClick={clear}
          >
            <X size={16} strokeWidth={1.75} aria-hidden="true" />
          </button>
        </div>
      )}
    </div>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const page = useQoSenseStore((s) => s.page);
  const section = useQoSenseStore((s) => s.detailsSection);

  // Each page opens at its top, not at the previous page's scroll position.
  useEffect(() => {
    window.scrollTo?.(0, 0);
  }, [page, section]);

  return (
    <div className="app">
      <TopBar />
      <RunBar />
      <main className="page" id="main">
        {children}
      </main>
      <Toasts />
      <SettingsDrawer />
      <GuidedTour />
    </div>
  );
}
