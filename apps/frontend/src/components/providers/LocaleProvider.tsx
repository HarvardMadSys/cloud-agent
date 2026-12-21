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
  /** The language on screen: the one `t` translates into. */
  locale: Locale;
  /**
   * The language last asked for, by this browser's choice or by `setLocale`.
   * `locale` becomes it once its dictionary has loaded, and stays where it was
   * if that load fails. It is the reader's choice either way, so it is the one
   * to keep with an account.
   */
  requestedLocale: Locale;
  /**
   * True from mount until the language asked for is on screen, has failed to
   * load, or has taken `SETTLE_LIMIT_MS`, so `ProtectedRoute` can hold its page
   * rather than show it in English first. It turns false once and never back:
   * a language that lands or is chosen after that changes a page in place, and
   * never takes it away. A page the server rendered in its language
   * (`initialLocale`) starts false: its text is already on screen.
   */
  settling: boolean;
  /** Choose a language: stored at once, and shown once its dictionary is in. */
  setLocale: (locale: Locale) => void;
  /** Bound to the current locale, so callers pass a key and get a string. */
  t: Translator;
}

const LocaleContext = createContext<LocaleContextValue>({
  locale: DEFAULT_LOCALE,
  requestedLocale: DEFAULT_LOCALE,
  // With no provider nothing loads, so nothing waits.
  settling: false,
  setLocale: () => {},
  t: (key, vars) => translate(DEFAULT_LOCALE, key, vars),
});

/**
 * The longest a page waits for the reader's language before it opens in
 * English, rather than for webpack's two-minute chunk timeout; the language
 * still switches in place if its load lands later. Cold on Fast 3G it arrived
 * at most 0.68 s after mount, so 3 s (over 4x that) only cuts off a hung load.
 */
export const SETTLE_LIMIT_MS = 3_000;

/** This browser's language: the one chosen here, else the nearest to its own. */
function browserLocale(): Locale {
  return readStoredLocale() ?? negotiateLocale(navigator.languages ?? [navigator.language]);
}

// Start fetching the reader's language as soon as this module runs in the
// browser, while React is still hydrating, rather than at mount: a dictionary
// the browser has cached is then already in when the effect below applies it.
// Only the fetch starts here. What renders still waits for the effect, so the
// first render matches the server's English.
if (typeof window !== 'undefined') void loadDictionary(browserLocale()).catch(() => undefined);

export function LocaleProvider({
  children,
  initialLocale,
  strings,
}: {
  children: React.ReactNode;
  /**
   * The language the server rendered this page in, given only where it could
   * tell (a request without a session cookie, `app/layout.tsx`). The page then
   * opens in it, and is not held: its server-rendered text is already on
   * screen. Should the browser's own choice differ, the page changes in place.
   */
  initialLocale?: Locale;
  /**
   * Strings of `initialLocale` sent with the page, read until its dictionary
   * is in. They stay with this provider, so no other page or request sees them.
   */
  strings?: Partial<Dictionary>;
}) {
  // Same reason as the theme: without `initialLocale` the server cannot know,
  // so both it and the first client render use the default and the effect
  // corrects it. Unlike the theme there is no boot-script trick available — a
  // script can set `lang`, but it cannot retranslate markup React has not
  // rendered yet. Everything inside the shell waits on `ProtectedRoute`, which
  // resolves after mount and holds the page while `settling`, so the corrected
  // locale is in place before any real text appears there. A page outside it,
  // such as `/login`, shows the server's English until then.
  //
  // A request without a session cookie is the exception (#1678): the server
  // reads the language from the request and renders the signed-out home page
  // in it, sending the strings that page needs (`signedOutStrings`). Other
  // text reads in English until the language's chunk is in, as before.
  //
  // Every language but English is a chunk of its own (`translate.ts`), so the
  // correction waits for it: `locale` moves only once its strings are here,
  // and never dresses English text in another language's dates and `lang`.
  // Only a page the server rendered in a language opens in it before then,
  // with the strings of its own the server sent.
  const first = initialLocale ?? DEFAULT_LOCALE;
  // `complete` is whether `locale`'s own dictionary is in, rather than only the
  // strings the server sent: its arrival renders the page again, in full.
  const [shown, setShown] = useState(() => ({
    locale: first,
    complete: isDictionaryLoaded(first),
  }));
  const locale = shown.locale;
  const [requestedLocale, setRequestedLocale] = useState<Locale>(first);
  // True on the server and in the first client render alike, so hydration
  // matches; for a dictionary already in, the mount effect ends it at once. A
  // page the server rendered in its language is not held at all.
  const [settling, setSettling] = useState(initialLocale === undefined);
  // The latest request, so that a slow load never replaces a language asked
  // for after it.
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
        // Stay on the language on screen, and stop holding the page for this
        // one. The request stands, so the next page load, or choosing the
        // language again, fetches it again.
        () => {
          if (latest.current === next) settle();
        },
      );
    },
    [settle, show],
  );

  useEffect(() => {
    // The server reads the choice from a cookie; one made before the cookie
    // existed, or removed from storage since, is brought in line here.
    writeLocaleCookie(readStoredLocale());
    const next = browserLocale();
    const pending = !isDictionaryLoaded(next);
    request(next);
    // A load that hangs opens the page in English at the limit, and switches
    // it in place if it lands later.
    if (pending) limit.current = setTimeout(settle, SETTLE_LIMIT_MS);
    return () => clearTimeout(limit.current);
  }, [request, settle]);

  // Keep the document in sync for anything that reads the language off the DOM
  // rather than off React: screen readers announcing in the wrong accent,
  // hyphenation, and the browser's own translate prompt.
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

  // A new `t` for each `shown`, so the dictionary's arrival renders anew what
  // the server's strings left in English. Those strings are of `first` alone.
  const sent = shown.locale === first ? strings : undefined;
  const t = useCallback<Translator>(
    (key, vars) => translate(shown.locale, key, vars, sent),
    [shown, sent],
  );

  // The client's own words for a failed request (`ERROR_MESSAGES`, and the
  // refusals it words itself) follow the language on screen too, also where a
  // page keeps them as text. Only the browser runs this effect, so a server
  // render says them in English, as does a page after the provider unmounts.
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

/** Sugar for the common case — a component that only needs to translate. */
export function useT(): Translator {
  return useContext(LocaleContext).t;
}
