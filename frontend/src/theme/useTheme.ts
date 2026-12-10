/**
 * Which theme is showing, and how the reader chose it.
 *
 * The choice starts from the operating system's own setting, so a reader who
 * works in the dark gets the dark theme without doing anything. Overriding it
 * with the toggle is remembered; choosing "system" hands the decision back.
 *
 * `index.html` sets `data-theme` from the same stored value before the first
 * paint, so the page never flashes the wrong theme on load.
 */

import { useEffect } from 'react';
import { create } from 'zustand';

import { applyTheme, type Theme, type ThemePreference } from './palette';

const STORAGE_KEY = 'qosense.theme';

function storedPreference(): ThemePreference {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    return stored === 'light' || stored === 'dark' ? stored : 'system';
  } catch {
    return 'system';
  }
}

/** What the operating system asks for, or light where it does not say. */
export function systemTheme(): Theme {
  try {
    return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  } catch {
    return 'light';
  }
}

function resolve(preference: ThemePreference): Theme {
  return preference === 'system' ? systemTheme() : preference;
}

interface ThemeState {
  preference: ThemePreference;
  /** The theme actually showing, once `system` has been resolved. */
  theme: Theme;
  setPreference: (preference: ThemePreference) => void;
  /** Light to dark and back, without returning to following the system. */
  toggle: () => void;
  /** Re-resolve after the operating system's setting changes. */
  syncWithSystem: () => void;
}

const initialPreference = typeof window === 'undefined' ? 'system' : storedPreference();
const initialTheme = typeof window === 'undefined' ? 'light' : resolve(initialPreference);
applyTheme(initialTheme);

export const useThemeStore = create<ThemeState>((set, get) => ({
  preference: initialPreference,
  theme: initialTheme,

  setPreference: (preference) => {
    try {
      if (preference === 'system') window.localStorage.removeItem(STORAGE_KEY);
      else window.localStorage.setItem(STORAGE_KEY, preference);
    } catch {
      // Private browsing can refuse storage; the choice then lasts for this visit.
    }
    const theme = resolve(preference);
    applyTheme(theme);
    set({ preference, theme });
  },

  toggle: () => get().setPreference(get().theme === 'dark' ? 'light' : 'dark'),

  syncWithSystem: () => {
    if (get().preference !== 'system') return;
    const theme = systemTheme();
    if (theme === get().theme) return;
    applyTheme(theme);
    set({ theme });
  },
}));

/**
 * The theme, for a component that paints with colour values rather than CSS
 * custom properties — a chart or the three-dimensional scene. Reading it
 * subscribes the component, so it repaints when the theme changes.
 */
export function useTheme(): Theme {
  return useThemeStore((state) => state.theme);
}

/** Follows the operating system's setting for as long as the application runs. */
export function useSystemThemeWatcher(): void {
  const syncWithSystem = useThemeStore((state) => state.syncWithSystem);
  useEffect(() => {
    const query = window.matchMedia?.('(prefers-color-scheme: dark)');
    if (!query) return;
    const onChange = () => syncWithSystem();
    query.addEventListener?.('change', onChange);
    return () => query.removeEventListener?.('change', onChange);
  }, [syncWithSystem]);
}
