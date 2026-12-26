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
  isAdminDictionaryLoaded,
  isCoreDictionaryLoaded,
  isDictionaryLoaded,
  loadAdminDictionary,
  loadCoreDictionary,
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
  /** Registers an active admin route consumer and loads the admin dictionary chunk when needed. */
  registerAdminConsumer: () => () => void;
}

const LocaleContext = createContext<LocaleContextValue>({
  locale: DEFAULT_LOCALE,
  requestedLocale: DEFAULT_LOCALE,
  settling: false,
  setLocale: () => {},
  t: (key, vars) => translate(DEFAULT_LOCALE, key, vars),
  registerAdminConsumer: () => () => {},
});

/**
 * Longest a page waits for the reader's language before opening in English. Cold on Fast 3G it
 * took at most 0.68 s, so this only cuts off a hung load.
 */
export const SETTLE_LIMIT_MS = 3_000;

function isAdminPathname(pathname: string): boolean {
  return pathname === '/admin' || pathname.startsWith('/admin/');
}

function isLocaleReady(locale: Locale, withAdmin: boolean): boolean {
  return withAdmin ? isDictionaryLoaded(locale) : isCoreDictionaryLoaded(locale);
}

// Fetch the reader's language while React is still hydrating. Rendering it still waits for the
// mount effect, so the first render matches the server's.
if (typeof window !== 'undefined') {
  const initial = browserLocale();
  void loadCoreDictionary(initial).catch(() => undefined);
  if (isAdminPathname(window.location.pathname)) {
    void loadAdminDictionary(initial).catch(() => undefined);
  }
}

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
  // `complete`: `locale`'s own core dictionary is in, not just the strings the server sent.
  const [shown, setShown] = useState(() => ({
    locale: first,
    complete: isCoreDictionaryLoaded(first),
    adminLoaded: isAdminDictionaryLoaded(first),
  }));
  const locale = shown.locale;
  const [requestedLocale, setRequestedLocale] = useState<Locale>(first);
  const [settling, setSettling] = useState(initialLocale === undefined || frameOnly);
  // A slow load must not replace a language asked for after it.
  const latest = useRef<Locale>(first);
  const adminConsumers = useRef(0);
  const limit = useRef<ReturnType<typeof setTimeout>>();

  const needsAdminNow = useCallback(
    () =>
      adminConsumers.current > 0 ||
      (typeof window !== 'undefined' && isAdminPathname(window.location.pathname)),
    [],
  );

  const settle = useCallback(() => {
    clearTimeout(limit.current);
    // The page opens without its dictionary: in English throughout, not in the frame's few strings.
    if (frameOnly) {
      setShown((current) =>
        current.complete ? current : { locale: DEFAULT_LOCALE, complete: true, adminLoaded: true },
      );
    }
    setSettling(false);
  }, [frameOnly]);

  const show = useCallback((next: Locale) => {
    const adminLoaded = isAdminDictionaryLoaded(next);
    setShown((current) =>
      current.locale === next && current.complete && current.adminLoaded === adminLoaded
        ? current
        : { locale: next, complete: true, adminLoaded },
    );
  }, []);

  const markAdminReady = useCallback(
    (target: Locale) => {
      if (latest.current !== target) return;
      if (isCoreDictionaryLoaded(target)) {
        show(target);
        return;
      }
      setShown((current) =>
        current.locale === target && !current.adminLoaded
          ? { ...current, adminLoaded: true }
          : current,
      );
    },
    [show],
  );

  const request = useCallback(
    (next: Locale) => {
      latest.current = next;
      setRequestedLocale(next);
      const wantAdmin = needsAdminNow();
      if (isLocaleReady(next, wantAdmin)) {
        show(next);
        settle();
        return;
      }
      const coreLoad = loadCoreDictionary(next);
      // Let core loading establish the requested locale even if the admin chunk fails.
      const adminLoad = wantAdmin
        ? loadAdminDictionary(next).catch(() => undefined)
        : Promise.resolve();
      Promise.all([coreLoad, adminLoad]).then(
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
    [needsAdminNow, settle, show],
  );

  const registerAdminConsumer = useCallback(() => {
    adminConsumers.current += 1;
    const target = latest.current;
    if (isAdminDictionaryLoaded(target)) {
      markAdminReady(target);
    } else {
      void loadAdminDictionary(target).then(
        () => markAdminReady(target),
        // Leave English fallback for admin strings if the admin chunk fails to load.
        () => undefined,
      );
    }
    return () => {
      adminConsumers.current = Math.max(0, adminConsumers.current - 1);
    };
  }, [markAdminReady]);

  useEffect(() => {
    // Bring the cookie the server reads in line with storage.
    writeLocaleCookie(readStoredLocale());
    // With no choice made here, a signed-in page keeps the server's, which may be the account's.
    const next = readStoredLocale() ?? (frameOnly ? initialLocale : undefined) ?? browserLocale();
    const pending = !isLocaleReady(next, needsAdminNow());
    request(next);
    if (pending) limit.current = setTimeout(settle, SETTLE_LIMIT_MS);
    return () => clearTimeout(limit.current);
  }, [frameOnly, initialLocale, needsAdminNow, request, settle]);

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
    () => ({ locale, requestedLocale, settling, setLocale, t, registerAdminConsumer }),
    [locale, requestedLocale, settling, setLocale, t, registerAdminConsumer],
  );

  return <LocaleContext.Provider value={value}>{children}</LocaleContext.Provider>;
}

export function useLocale(): LocaleContextValue {
  return useContext(LocaleContext);
}

/**
 * Loads the admin-console translation chunk for the active locale while an admin route is mounted.
 */
export function useAdminDictionary(): void {
  const { registerAdminConsumer } = useContext(LocaleContext);
  useEffect(() => registerAdminConsumer(), [registerAdminConsumer]);
}

export function useT(): Translator {
  return useContext(LocaleContext).t;
}
