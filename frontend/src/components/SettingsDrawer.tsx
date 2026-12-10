/**
 * Settings, as a drawer over the current page: connection, where data comes
 * from, the map preference and the reproducibility record of the current run.
 * Nothing here can run a privileged action.
 */

import { X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';

import { apiBaseUrl } from '@/api/client';
import { modeLabel } from '@/lib/modes';
import { forgetTours, useTourStore } from '@/lib/tours';
import { useQoSenseStore } from '@/store/useQoSenseStore';
import { type ThemePreference } from '@/theme/palette';
import { useThemeStore } from '@/theme/useTheme';
import {
  Button,
  DATA_MODE_EXPLAINED,
  DataModeBadge,
  EmptyState,
  KeyValue,
  Panel,
} from './primitives';

const THEME_CHOICES: { id: ThemePreference; label: string }[] = [
  { id: 'system', label: 'System' },
  { id: 'light', label: 'Light' },
  { id: 'dark', label: 'Dark' },
];

export function SettingsDrawer() {
  const open = useQoSenseStore((s) => s.settingsOpen);
  const setOpen = useQoSenseStore((s) => s.setSettingsOpen);
  const system = useQoSenseStore((s) => s.system);
  const prefer2D = useQoSenseStore((s) => s.prefer2D);
  const setPrefer2D = useQoSenseStore((s) => s.setPrefer2D);
  const webglFailed = useQoSenseStore((s) => s.webglFailed);
  const experiment = useQoSenseStore((s) => s.experiment);
  const page = useQoSenseStore((s) => s.page);
  const startTour = useTourStore((s) => s.start);
  const [guidesReset, setGuidesReset] = useState(false);
  const preference = useThemeStore((s) => s.preference);
  const setPreference = useThemeStore((s) => s.setPreference);
  const theme = useThemeStore((s) => s.theme);
  const [health, setHealth] = useState('Checking…');
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setHealth('Checking…');
    void fetch(`${apiBaseUrl}/api/v1/health`)
      .then((r) => (r.ok ? 'Reachable' : `Error ${r.status}`))
      .catch(() => 'Unreachable')
      .then((result) => {
        if (!cancelled) setHealth(result);
      });
    closeRef.current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => {
      cancelled = true;
      window.removeEventListener('keydown', onKey);
    };
  }, [open, setOpen]);

  if (!open) return null;

  const supported = system?.supported_data_modes ?? ['SIMULATION'];

  return (
    <>
      <div className="drawer-backdrop" onClick={() => setOpen(false)} aria-hidden="true" />
      <div className="drawer" role="dialog" aria-modal="true" aria-labelledby="settings-title">
        <div className="drawer__head">
          <h2 className="drawer__title" id="settings-title">
            Settings
          </h2>
          <button
            ref={closeRef}
            type="button"
            className="icon-button"
            aria-label="Close settings"
            onClick={() => setOpen(false)}
          >
            <X size={18} strokeWidth={1.75} aria-hidden="true" />
          </button>
        </div>
        <div className="drawer__body">
          <Panel title="Connection">
            <KeyValue
              rows={[
                ['API base URL', <code key="url">{apiBaseUrl}</code>],
                ['Server', health],
                ['Build', system?.build_version ?? '—'],
              ]}
            />
          </Panel>

          <Panel title="Where data comes from">
            <ul className="check-list">
              {(['SIMULATION', 'REPLAY', 'LIVE'] as const).map((mode) => (
                <li key={mode} className="stack stack--tight">
                  <span className="toolbar">
                    <DataModeBadge mode={mode} />
                    <span className="faint small">
                      {supported.includes(mode) ? 'Available now' : 'Not available now'}
                    </span>
                  </span>
                  <span className="small faint">{DATA_MODE_EXPLAINED[mode]}</span>
                </li>
              ))}
            </ul>
            <p className="small faint">
              LIVE is offered only while an Ubuntu laboratory agent is connected and live
              enforcement is enabled. A source the server does not support is never offered.
            </p>
          </Panel>

          <Panel title="Appearance">
            <div className="field">
              <span className="field__label" id="theme-label">
                Theme
              </span>
              <div className="segmented" role="radiogroup" aria-labelledby="theme-label">
                {THEME_CHOICES.map((choice) => (
                  <button
                    key={choice.id}
                    type="button"
                    role="radio"
                    aria-checked={preference === choice.id}
                    className="segmented__item"
                    onClick={() => setPreference(choice.id)}
                  >
                    {choice.label}
                  </button>
                ))}
              </div>
              <span className="field__hint">
                {preference === 'system'
                  ? `Following this device, which currently asks for the ${theme} theme.`
                  : `Always the ${preference} theme on this browser, whatever the device asks for.`}
              </span>
            </div>
          </Panel>

          <Panel title="Guides">
            <p className="small faint">
              Each page offers a short guide the first time you open it. You can replay this
              page&apos;s guide from the question mark in the top bar at any time.
            </p>
            <div className="toolbar">
              <Button
                size="sm"
                onClick={() => {
                  setOpen(false);
                  startTour(page);
                }}
              >
                Show this page&apos;s guide
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  forgetTours();
                  setGuidesReset(true);
                }}
              >
                Show every guide again
              </Button>
            </div>
            {guidesReset && (
              <p className="small faint">
                Each guide will open again the next time you visit its page.
              </p>
            )}
          </Panel>

          <Panel title="Network map">
            <label className="toolbar" style={{ cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={prefer2D}
                onChange={(e) => setPrefer2D(e.target.checked)}
              />
              <span>Use the flat 2D map</span>
            </label>
            <p className="small faint">
              The 2D map shows the same state as the 3D one and is used automatically when the
              browser cannot draw 3D.
              {webglFailed && ' This browser cannot draw 3D.'}
            </p>
          </Panel>

          <Panel title="Current run, for repeating it">
            {experiment ? (
              <KeyValue
                rows={[
                  ['Run', experiment.config.experiment_id],
                  ['Scenario', experiment.config.scenario_id],
                  ['Mode', modeLabel(experiment.config.mode)],
                  ['Seed', String(experiment.config.seed)],
                  ['Tick', `${experiment.config.tick_seconds} s`],
                  ['Policy weights', experiment.config.weights_version],
                  ['Feature schema', experiment.config.feature_schema_version],
                  ...Object.entries(experiment.config.model_versions).map(
                    ([key, value]) => [`Model ${key}`, value] as [string, string],
                  ),
                ]}
              />
            ) : (
              <EmptyState title="No run is loaded." />
            )}
          </Panel>
        </div>
      </div>
    </>
  );
}
