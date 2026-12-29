export const THEME_STORAGE_KEY = 'agents.theme';

export const THEME_PREFERENCES = ['light', 'dark', 'system'] as const;
export type ThemePreference = (typeof THEME_PREFERENCES)[number];

export type ResolvedTheme = 'light' | 'dark';

export const DEFAULT_THEME_PREFERENCE: ThemePreference = 'system';

export const DARK_MEDIA_QUERY = '(prefers-color-scheme: dark)';

export const DARK_CLASS = 'dark';

/** `--ui-surface` of each theme, for the browser's own bars: the ground of a phone's top bar. */
export const THEME_COLORS: Record<ResolvedTheme, string> = { light: '#ffffff', dark: '#18181b' };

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
  // The tag is the boot script's.
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', THEME_COLORS[theme]);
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
    "var m=document.createElement('meta');m.name='theme-color';",
    `m.content=d?${JSON.stringify(THEME_COLORS.dark)}:${JSON.stringify(THEME_COLORS.light)};`,
    'document.head.appendChild(m);',
    '}catch(e){}})()',
  ].join('');
}
