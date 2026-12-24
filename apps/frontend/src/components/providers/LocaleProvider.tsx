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
  browserLocale,
  DEFAULT_LOCALE,
  LOCALE_HTML_LANG,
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
   * Never true on a signed-out page the server rendered in full.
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

// Fetch the reader's language while React is still hydrating. Rendering it still waits for the
// mount effect, so the first render matches the server's.
if (typeof window !== 'undefined') void loadDictionary(browserLocale()).catch(() => undefined);

export function LocaleProvider({
  children,
  initialLocale,
  strings,
  frameOnly = false,
}: {
  children: React.ReactNode;
  /**
   * The language the server rendered this page in, given when it knew whether the request is
   * signed in. The page then opens in it.
   */
  initialLocale?: Locale;
  /** Strings of `initialLocale` sent with the page, read until its dictionary is in. */
  strings?: Partial<Dictionary>;
  /**
   * `strings` are only those of the frame a signed-in page opens with, so the page behind it is
   * still held (`settling`).
   */
  frameOnly?: boolean;
}) {
  // The server cannot read storage, so the first render uses `initialLocale` or the default and the
  // mount effect corrects it once that dictionary is in: English text is never dressed in another
  // language's dates and `lang`.
  const first = initialLocale ?? DEFAULT_LOCALE;
  // `complete`: `locale`'s own dictionary is in, not just the strings the server sent.
  const [shown, setShown] = useState(() => ({
    locale: first,
    complete: isDictionaryLoaded(first),
  }));
  const locale = shown.locale;
  const [requestedLocale, setRequestedLocale] = useState<Locale>(first);
  const [settling, setSettling] = useState(initialLocale === undefined || frameOnly);
  // A slow load must not replace a language asked for after it.
  const latest = useRef<Locale>(first);
  const limit = useRef<ReturnType<typeof setTimeout>>();

  const settle = useCallback(() => {
    clearTimeout(limit.current);
    // The page opens without its dictionary: in English throughout, not in the frame's few strings.
    if (frameOnly) {
      setShown((current) =>
        current.complete ? current : { locale: DEFAULT_LOCALE, complete: true },
      );
    }
    setSettling(false);
  }, [frameOnly]);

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
    // With no choice made here, a signed-in page keeps the server's, which may be the account's.
    const next = readStoredLocale() ?? (frameOnly ? initialLocale : undefined) ?? browserLocale();
    const pending = !isDictionaryLoaded(next);
    request(next);
    if (pending) limit.current = setTimeout(settle, SETTLE_LIMIT_MS);
    return () => clearTimeout(limit.current);
  }, [frameOnly, initialLocale, request, settle]);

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

  // The client's own error messages follow the language on screen too. It is named before the page
  // is drawn, which words the errors it shows as it draws them, and never on the server, where one
  // request's language would reach another's.
  if (typeof window !== 'undefined') speakErrorsIn(t);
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
