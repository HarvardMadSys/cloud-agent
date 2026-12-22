'use client';

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import {
  DEFAULT_LOCALE,
  LOCALE_HTML_LANG,
  negotiateLocale,
  readStoredLocale,
  writeLocaleCookie,
  writeStoredLocale,
  type Locale,
} from '@/lib/i18n/locales';
import {
  isDictionaryLoaded,
  loadDictionary,
  translate,
  type Dictionary,
  type Translator,
} from '@/lib/i18n/translate';
import { speakErrorsIn } from '@/lib/utils/errors';

interface LocaleContextValue {
  /** The language on screen. */
  locale: Locale;
  /** The language last asked for; `locale` becomes it once its dictionary has loaded. */
  requestedLocale: Locale;
  /**
   * True from mount until the language asked for is on screen, failed to load or took
   * `SETTLE_LIMIT_MS`, so `ProtectedRoute` can hold its page. Turns false once and never back.
   */
  settling: boolean;
  setLocale: (locale: Locale) => void;
  t: Translator;
}

const LocaleContext = createContext<LocaleContextValue>({
  locale: DEFAULT_LOCALE,
  requestedLocale: DEFAULT_LOCALE,
  settling: false,
  setLocale: () => {},
  t: (key, vars) => translate(DEFAULT_LOCALE, key, vars),
});

/**
 * Longest a page waits for the reader's language before opening in English. Cold on Fast 3G it
 * took at most 0.68 s, so this only cuts off a hung load.
 */
export const SETTLE_LIMIT_MS = 3_000;

/** The language chosen in this browser, else the nearest to its own. */
function browserLocale(): Locale {
  return readStoredLocale() ?? negotiateLocale(navigator.languages ?? [navigator.language]);
}

// Fetch the reader's language while React is still hydrating. Rendering it still waits for the
// mount effect, so the first render matches the server's.
if (typeof window !== 'undefined') void loadDictionary(browserLocale()).catch(() => undefined);

export function LocaleProvider({
  children,
  initialLocale,
  strings,
}: {
  children: React.ReactNode;
  /**
   * The language the server rendered this page in, given only for a request without a session
   * cookie. The page then opens in it and is not held.
   */
  initialLocale?: Locale;
  /** Strings of `initialLocale` sent with the page, read until its dictionary is in. */
  strings?: Partial<Dictionary>;
}) {
  // The server cannot know the stored language, so the first render uses `initialLocale` or the
  // default and the mount effect corrects it once that dictionary is in: English text is never
  // dressed in another language's dates and `lang`.
  const first = initialLocale ?? DEFAULT_LOCALE;
  // `complete`: `locale`'s own dictionary is in, not just the strings the server sent.
  const [shown, setShown] = useState(() => ({
    locale: first,
    complete: isDictionaryLoaded(first),
  }));
  const locale = shown.locale;
  const [requestedLocale, setRequestedLocale] = useState<Locale>(first);
  const [settling, setSettling] = useState(initialLocale === undefined);
  // A slow load must not replace a language asked for after it.
  const latest = useRef<Locale>(first);
  const limit = useRef<ReturnType<typeof setTimeout>>();

  const settle = useCallback(() => {
    clearTimeout(limit.current);
    setSettling(false);
  }, []);

  const show = useCallback((next: Locale) => {
    setShown((current) =>
      current.locale === next && current.complete ? current : { locale: next, complete: true },
    );
  }, []);

  const request = useCallback(
    (next: Locale) => {
      latest.current = next;
      setRequestedLocale(next);
      if (isDictionaryLoaded(next)) {
        show(next);
        settle();
        return;
      }
      loadDictionary(next).then(
        () => {
          if (latest.current !== next) return;
          show(next);
          settle();
        },
        // Keep the language on screen; the request stands for the next page load.
        () => {
          if (latest.current === next) settle();
        },
      );
    },
    [settle, show],
  );

  useEffect(() => {
    // Bring the cookie the server reads in line with storage.
    writeLocaleCookie(readStoredLocale());
    const next = browserLocale();
    const pending = !isDictionaryLoaded(next);
    request(next);
    if (pending) limit.current = setTimeout(settle, SETTLE_LIMIT_MS);
    return () => clearTimeout(limit.current);
  }, [request, settle]);

  useEffect(() => {
    document.documentElement.lang = LOCALE_HTML_LANG[locale];
  }, [locale]);

  const setLocale = useCallback(
    (next: Locale) => {
      request(next);
      writeStoredLocale(next);
      writeLocaleCookie(next);
    },
    [request],
  );

  // A new `t` per `shown`, so the dictionary's arrival re-renders partial strings.
  const sent = shown.locale === first ? strings : undefined;
  const t = useCallback<Translator>(
    (key, vars) => translate(shown.locale, key, vars, sent),
    [shown, sent],
  );

  // The client's own error messages follow the language on screen too.
  useEffect(() => speakErrorsIn(t), [t]);

  const value = useMemo(
    () => ({ locale, requestedLocale, settling, setLocale, t }),
    [locale, requestedLocale, settling, setLocale, t],
  );

  return <LocaleContext.Provider value={value}>{children}</LocaleContext.Provider>;
}

export function useLocale(): LocaleContextValue {
  return useContext(LocaleContext);
}

export function useT(): Translator {
  return useContext(LocaleContext).t;
}
