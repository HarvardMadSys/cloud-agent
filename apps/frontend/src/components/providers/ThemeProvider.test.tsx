// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { THEME_STORAGE_KEY } from '@/lib/theme';
import { ThemeProvider, useTheme } from './ThemeProvider';

function Probe() {
  const { preference, resolved } = useTheme();
  return <output>{`${preference} ${resolved}`}</output>;
}

/** What this tab hears after another one wrote `value`. */
function fromAnotherTab(key: string | null, value: string | null) {
  if (value === null) localStorage.removeItem(THEME_STORAGE_KEY);
  else localStorage.setItem(THEME_STORAGE_KEY, value);
  act(() => void window.dispatchEvent(new StorageEvent('storage', { key })));
}

beforeEach(() => {
  localStorage.setItem(THEME_STORAGE_KEY, 'light');
  vi.stubGlobal('matchMedia', () => ({
    matches: false,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
});

describe('ThemeProvider', () => {
  it('takes a theme chosen in another tab at once', () => {
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );
    expect(screen.getByRole('status').textContent).toBe('light light');
    fromAnotherTab(THEME_STORAGE_KEY, 'dark');
    expect(screen.getByRole('status').textContent).toBe('dark dark');
    expect(document.documentElement.classList).toContain('dark');
  });

  it('goes back to the default when the store is cleared, and ignores other keys', () => {
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );
    fromAnotherTab('agents.locale', 'dark');
    expect(screen.getByRole('status').textContent).toBe('light light');
    fromAnotherTab(null, null);
    expect(screen.getByRole('status').textContent).toBe('system light');
  });
});
