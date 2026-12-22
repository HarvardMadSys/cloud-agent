export const THEME_STORAGE_KEY = 'agents.theme';

export const THEME_PREFERENCES = ['light', 'dark', 'system'] as const;
export type ThemePreference = (typeof THEME_PREFERENCES)[number];

export type ResolvedTheme = 'light' | 'dark';

export const DEFAULT_THEME_PREFERENCE: ThemePreference = 'system';

export const DARK_MEDIA_QUERY = '(prefers-color-scheme: dark)';

export const DARK_CLASS = 'dark';

export function isThemePreference(value: unknown): value is ThemePreference {
  return typeof value === 'string' && (THEME_PREFERENCES as readonly string[]).includes(value);
}

export function resolveTheme(
  preference: ThemePreference,
  systemPrefersDark: boolean,
): ResolvedTheme {
  if (preference === 'system') return systemPrefersDark ? 'dark' : 'light';
  return preference;
}

/** Storage can be blocked outright, and hand-edited values can be anything: both fall back. */
export function readStoredTheme(): ThemePreference {
  try {
    const raw = window.localStorage.getItem(THEME_STORAGE_KEY);
    return isThemePreference(raw) ? raw : DEFAULT_THEME_PREFERENCE;
  } catch {
    return DEFAULT_THEME_PREFERENCE;
  }
}

export function writeStoredTheme(preference: ThemePreference): void {
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, preference);
  } catch {
    // A preference that cannot be persisted still applies to this tab.
  }
}

export function systemPrefersDark(): boolean {
  try {
    return window.matchMedia(DARK_MEDIA_QUERY).matches;
  } catch {
    // `matchMedia` is absent in some test environments and old webviews.
    return false;
  }
}

export function applyTheme(theme: ResolvedTheme): void {
  const element = document.documentElement;
  element.classList.toggle(DARK_CLASS, theme === 'dark');
  // Paints native widgets, such as scrollbars, in the matching scheme.
  element.style.colorScheme = theme;
}

/**
 * Inlined into <head> to run before first paint, so that dark users see no white flash. It must be
 * self-contained and must not throw: that would take the rest of the head with it.
 */
export function themeBootScript(): string {
  return [
    '(function(){try{',
    `var p=localStorage.getItem(${JSON.stringify(THEME_STORAGE_KEY)});`,
    `if(p!=='light'&&p!=='dark')p=${JSON.stringify(DEFAULT_THEME_PREFERENCE)};`,
    `var d=p==='dark'||(p==='system'&&matchMedia(${JSON.stringify(DARK_MEDIA_QUERY)}).matches);`,
    `document.documentElement.classList.toggle(${JSON.stringify(DARK_CLASS)},d);`,
    "document.documentElement.style.colorScheme=d?'dark':'light';",
    '}catch(e){}})()',
  ].join('');
}
