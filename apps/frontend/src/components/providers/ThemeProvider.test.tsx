// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { THEME_COLORS, THEME_STORAGE_KEY, themeBootScript } from '@/lib/theme';
import { ThemeProvider, useTheme } from './ThemeProvider';

function Probe() {
  const { preference, resolved } = useTheme();
  return <output>{`${preference} ${resolved}`}</output>;
}

function stubSystem(dark: boolean) {
  vi.stubGlobal('matchMedia', () => ({
    matches: dark,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

/** What this tab hears after another one wrote `value`. */
function fromAnotherTab(key: string | null, value: string | null) {
  if (value === null) localStorage.removeItem(THEME_STORAGE_KEY);
  else localStorage.setItem(THEME_STORAGE_KEY, value);
  act(() => void window.dispatchEvent(new StorageEvent('storage', { key })));
}

beforeEach(() => {
  localStorage.setItem(THEME_STORAGE_KEY, 'light');
  stubSystem(false);
});
afterEach(() => {
  cleanup();
  document.documentElement.removeAttribute('class');
  document.documentElement.removeAttribute('style');
  document.head.replaceChildren();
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

  it.each([
    ['system', true],
    ['dark', false],
    ['light', true],
  ])('opens %s with the system dark: %s in the theme of the boot script', (choice, dark) => {
    localStorage.setItem(THEME_STORAGE_KEY, choice);
    stubSystem(dark);
    // eslint-disable-next-line no-eval
    eval(themeBootScript());
    const root = document.documentElement;
    const bars = document.querySelector('meta[name="theme-color"]')!;
    const theme = choice === 'light' ? 'light' : 'dark';

    // Every value on the way, not the last one alone: the browser may paint any of them.
    const seen = new Set<string | null>();
    const old = (records: MutationRecord[]) => records.forEach((r) => seen.add(r.oldValue));
    const page = new MutationObserver(old);
    page.observe(root, { attributeFilter: ['class', 'style'], attributeOldValue: true });
    page.observe(bars, { attributeFilter: ['content'], attributeOldValue: true });
    const [className, style] = [root.className, root.getAttribute('style')];
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );
    old(page.takeRecords());
    page.disconnect();

    expect(screen.getByRole('status').textContent).toBe(`${choice} ${theme}`);
    expect([root.className, root.getAttribute('style')]).toEqual([className, style]);
    expect(bars.getAttribute('content')).toBe(THEME_COLORS[theme]);
    expect([className, style, THEME_COLORS[theme]]).toEqual(expect.arrayContaining([...seen]));
  });

  it('takes the theme chosen in another tab after the boot script ran', () => {
    document.documentElement.classList.add('dark');
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );
    expect(screen.getByRole('status').textContent).toBe('light light');
    expect(document.documentElement.classList).not.toContain('dark');
  });
});
