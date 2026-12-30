'use client';

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import {
  DARK_MEDIA_QUERY,
  DEFAULT_THEME_PREFERENCE,
  THEME_STORAGE_KEY,
  applyTheme,
  readStoredTheme,
  resolveTheme,
  systemPrefersDark,
  writeStoredTheme,
  type ResolvedTheme,
  type ThemePreference,
} from '@/lib/theme';

interface ThemeContextValue {
  /** What the user picked: light, dark, or follow the OS. */
  preference: ThemePreference;
  resolved: ResolvedTheme;
  setPreference: (preference: ThemePreference) => void;
}

const ThemeContext = createContext<ThemeContextValue>({
  preference: DEFAULT_THEME_PREFERENCE,
  resolved: 'light',
  setPreference: () => {},
});

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  // The server cannot read storage or media, so the first render is the default. The boot script
  // has already set the class on <html>; the effect below catches up. Until then the choice is
  // null, and the page keeps the theme that the script gave it.
  const [stored, setPreferenceState] = useState<ThemePreference | null>(null);
  const preference = stored ?? DEFAULT_THEME_PREFERENCE;
  const [prefersDark, setPrefersDark] = useState(false);

  useEffect(() => {
    setPreferenceState(readStoredTheme());
    setPrefersDark(systemPrefersDark());
  }, []);

  // `system` is a live subscription: the app flips when the OS does.
  useEffect(() => {
    let media: MediaQueryList;
    try {
      media = window.matchMedia(DARK_MEDIA_QUERY);
    } catch {
      return undefined;
    }
    const onChange = (event: MediaQueryListEvent) => setPrefersDark(event.matches);
    media.addEventListener('change', onChange);
    return () => media.removeEventListener('change', onChange);
  }, []);

  // The preference belongs to the browser, not to this tab. Without this, a tab
  // open while another one changed it kept the old theme and took the new one
  // only on its next full reload, as if the reload had changed it. `storage`
  // is sent to every tab but the one that wrote; `key` is null when the whole
  // store was cleared.
  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key === null || event.key === THEME_STORAGE_KEY)
        setPreferenceState(readStoredTheme());
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  const resolved = useMemo(() => resolveTheme(preference, prefersDark), [preference, prefersDark]);

  const known = stored !== null;
  useEffect(() => {
    if (known) applyTheme(resolved);
  }, [known, resolved]);

  const setPreference = useCallback((next: ThemePreference) => {
    setPreferenceState(next);
    writeStoredTheme(next);
  }, []);

  const value = useMemo(
    () => ({ preference, resolved, setPreference }),
    [preference, resolved, setPreference],
  );

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

/** For surfaces that take a JS palette, as the terminal does; style the rest with `dark:`. */
export function useTheme(): ThemeContextValue {
  return useContext(ThemeContext);
}
