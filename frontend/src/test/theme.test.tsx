/**
 * Light and dark: which one shows, who decided, and whether the choice
 * survives a reload. The colours themselves are checked in design.test.tsx.
 */

import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { SettingsDrawer } from '@/components/SettingsDrawer';
import { useQoSenseStore } from '@/store/useQoSenseStore';
import { DARK, LIGHT, PALETTE, activeTheme, applyTheme } from '@/theme/palette';
import { useThemeStore } from '@/theme/useTheme';

/** Stands in for the operating system's own light or dark setting. */
function stubSystem(prefersDark: boolean) {
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      matches: query.includes('prefers-color-scheme: dark') ? prefersDark : false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
      onchange: null,
    })),
  );
}

beforeEach(() => {
  window.localStorage.clear();
  stubSystem(false);
  useThemeStore.getState().setPreference('system');
});

afterEach(() => {
  vi.unstubAllGlobals();
  applyTheme('light');
});

describe('the colours follow whichever theme is showing', () => {
  it('reads the light table by default and the dark one once dark is on', () => {
    applyTheme('light');
    expect(PALETTE.canvas).toBe(LIGHT.canvas);
    expect(activeTheme()).toBe('light');

    applyTheme('dark');
    expect(PALETTE.canvas).toBe(DARK.canvas);
    expect(PALETTE.ink).toBe(DARK.ink);
    expect(activeTheme()).toBe('dark');
  });

  it('tells the document which theme is showing, so the stylesheet follows', () => {
    applyTheme('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(document.documentElement.style.colorScheme).toBe('dark');

    applyTheme('light');
    expect(document.documentElement.dataset.theme).toBe('light');
  });
});

describe('who chooses the theme', () => {
  it('starts from the operating system when nobody has chosen', () => {
    stubSystem(true);
    useThemeStore.getState().setPreference('system');
    expect(useThemeStore.getState().theme).toBe('dark');
    expect(window.localStorage.getItem('qosense.theme')).toBeNull();
  });

  it('remembers a chosen theme, and stops following the system', () => {
    stubSystem(true);
    useThemeStore.getState().setPreference('light');
    expect(useThemeStore.getState().theme).toBe('light');
    expect(window.localStorage.getItem('qosense.theme')).toBe('light');

    // The system changing no longer moves it.
    useThemeStore.getState().syncWithSystem();
    expect(useThemeStore.getState().theme).toBe('light');
  });

  it('follows the system again when handed back', () => {
    stubSystem(true);
    useThemeStore.getState().setPreference('dark');
    useThemeStore.getState().setPreference('system');
    expect(window.localStorage.getItem('qosense.theme')).toBeNull();
    expect(useThemeStore.getState().theme).toBe('dark');
  });

  it('turns one press into the other theme', () => {
    useThemeStore.getState().setPreference('light');
    useThemeStore.getState().toggle();
    expect(useThemeStore.getState().theme).toBe('dark');
    useThemeStore.getState().toggle();
    expect(useThemeStore.getState().theme).toBe('light');
  });

  it('keeps working where the browser refuses storage', () => {
    const setItem = vi
      .spyOn(Storage.prototype, 'setItem')
      .mockImplementation(() => {
        throw new Error('storage disabled');
      });
    expect(() => useThemeStore.getState().setPreference('dark')).not.toThrow();
    expect(useThemeStore.getState().theme).toBe('dark');
    setItem.mockRestore();
  });
});

describe('the settings drawer offers the choice', () => {
  beforeEach(() => {
    useQoSenseStore.setState({ settingsOpen: true, system: null, experiment: null });
  });

  it('shows the three choices and says what the current one means', async () => {
    const user = userEvent.setup();
    render(<SettingsDrawer />);
    const group = screen.getByRole('radiogroup', { name: 'Theme' });
    expect(
      Array.from(group.querySelectorAll('[role="radio"]')).map((r) => r.textContent),
    ).toEqual(['System', 'Light', 'Dark']);
    expect(screen.getByText(/Following this device/)).toBeInTheDocument();

    await user.click(screen.getByRole('radio', { name: 'Dark' }));
    expect(useThemeStore.getState().theme).toBe('dark');
    expect(screen.getByText(/Always the dark theme on this browser/)).toBeInTheDocument();
  });
});
