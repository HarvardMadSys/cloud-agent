// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { read } from '@/design/tests/colorTestSupport';
import {
  DARK_CLASS,
  DEFAULT_THEME_PREFERENCE,
  THEME_COLORS,
  THEME_STORAGE_KEY,
  applyTheme,
  isThemePreference,
  readStoredTheme,
  resolveTheme,
  themeBootScript,
  writeStoredTheme,
} from './theme';

const stored = () => window.localStorage.getItem(THEME_STORAGE_KEY);

function withBlockedStorage(run: () => void) {
  const access = vi.spyOn(window, 'localStorage', 'get').mockImplementation(() => {
    throw new Error('blocked');
  });
  try {
    run();
  } finally {
    access.mockRestore();
  }
}

beforeEach(() => {
  document.documentElement.className = '';
  window.localStorage.clear();
});

describe('resolveTheme', () => {
  it('takes an explicit choice over the system setting', () => {
    expect(resolveTheme('light', true)).toBe('light');
    expect(resolveTheme('dark', false)).toBe('dark');
  });

  it('follows the system setting only for `system`', () => {
    expect(resolveTheme('system', true)).toBe('dark');
    expect(resolveTheme('system', false)).toBe('light');
  });
});

describe('stored preference', () => {
  it('round-trips', () => {
    writeStoredTheme('dark');
    expect(stored()).toBe('dark');
    expect(readStoredTheme()).toBe('dark');
  });

  it('falls back to the default for a value it does not recognise', () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, 'neon');
    expect(readStoredTheme()).toBe(DEFAULT_THEME_PREFERENCE);
  });

  it('survives storage that throws', () => {
    withBlockedStorage(() => {
      expect(readStoredTheme()).toBe(DEFAULT_THEME_PREFERENCE);
      expect(() => writeStoredTheme('dark')).not.toThrow();
    });
  });

  it('keeps `system` as `system` rather than flattening it to what the OS says now', () => {
    writeStoredTheme('system');
    expect(stored()).toBe('system');
  });
});

describe('isThemePreference', () => {
  it('accepts the three preferences and nothing else', () => {
    expect(['light', 'dark', 'system'].every(isThemePreference)).toBe(true);
    expect([null, undefined, '', 'Dark', 42].some(isThemePreference)).toBe(false);
  });
});

describe('applyTheme', () => {
  it('drives both the Tailwind class and the native colour scheme', () => {
    const root = document.documentElement;
    applyTheme('dark');
    expect(root.classList.contains(DARK_CLASS)).toBe(true);
    expect(root.style.colorScheme).toBe('dark');
    applyTheme('light');
    expect(root.classList.contains(DARK_CLASS)).toBe(false);
    expect(root.style.colorScheme).toBe('light');
  });
});

describe("the colour of the browser's own bars", () => {
  const bars = () =>
    [...document.querySelectorAll('meta[name="theme-color"]')].map((tag) =>
      tag.getAttribute('content'),
    );
  beforeEach(() => document.head.replaceChildren());

  it("is each theme's surface", () => {
    const surfaces = [
      ...read('design/tokens/colors.css').matchAll(/--ui-surface: (\d+) (\d+) (\d+);/g),
    ];
    const hex = surfaces.map(
      ([, ...rgb]) => `#${rgb.map((part) => Number(part).toString(16).padStart(2, '0')).join('')}`,
    );
    expect(hex).toEqual([THEME_COLORS.light, THEME_COLORS.dark]);
  });

  it('is set before React runs, and follows a change of theme with the one tag', () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, 'dark');
    // eslint-disable-next-line no-eval
    eval(themeBootScript());
    expect(bars()).toEqual([THEME_COLORS.dark]);
    applyTheme('light');
    expect(bars()).toEqual([THEME_COLORS.light]);
  });
});

describe('themeBootScript', () => {
  function boot() {
    // eslint-disable-next-line no-eval
    eval(themeBootScript());
  }

  it('paints dark before React runs when that is the stored choice', () => {
    window.localStorage.setItem(THEME_STORAGE_KEY, 'dark');
    boot();
    expect(document.documentElement.classList.contains(DARK_CLASS)).toBe(true);
  });

  it('paints light for a stored light choice even when the OS is dark', () => {
    window.matchMedia = (() => ({ matches: true })) as unknown as typeof window.matchMedia;
    window.localStorage.setItem(THEME_STORAGE_KEY, 'light');
    boot();
    expect(document.documentElement.classList.contains(DARK_CLASS)).toBe(false);
  });

  it('follows the OS when the stored choice is `system`', () => {
    window.matchMedia = (() => ({ matches: true })) as unknown as typeof window.matchMedia;
    window.localStorage.setItem(THEME_STORAGE_KEY, 'system');
    boot();
    expect(document.documentElement.classList.contains(DARK_CLASS)).toBe(true);
  });

  it('does not throw when storage is unavailable', () => {
    withBlockedStorage(() => expect(boot).not.toThrow());
  });
});
