export const LOCALE_STORAGE_KEY = 'agents.locale';
export const LOCALE_CHOSEN_AT_KEY = 'agents.locale.chosen_at';
/** The account it was made in, or empty when made signed out. */
const LOCALE_OWNER_KEY = 'agents.locale.owner';
/** `true` once the choice is an account's stored one. */
const LOCALE_STORED_KEY = 'agents.locale.stored';

export const LOCALES = ['en', 'zh-CN'] as const;
export type Locale = (typeof LOCALES)[number];

export const DEFAULT_LOCALE: Locale = 'en';

/**
 * Each named in its own language, so that a reader who has landed in the wrong one finds the way
 * out.
 */
export const LOCALE_LABELS: Record<Locale, string> = {
  en: 'English',
  'zh-CN': '简体中文',
};

export const LOCALE_HTML_LANG: Record<Locale, string> = {
  en: 'en',
  'zh-CN': 'zh-Hans',
};

export function isLocale(value: unknown): value is Locale {
  return typeof value === 'string' && (LOCALES as readonly string[]).includes(value);
}

/** Matches on the primary subtag, so `zh-TW` lands on Simplified Chinese rather than English. */
export function negotiateLocale(preferred: readonly string[]): Locale {
  for (const tag of preferred) {
    if (isLocale(tag)) return tag;
    const primary = tag.split('-')[0]?.toLowerCase();
    const match = LOCALES.find((locale) => locale.split('-')[0].toLowerCase() === primary);
    if (match) return match;
  }
  return DEFAULT_LOCALE;
}

/**
 * A copy of the stored choice that the browser sends with every request, so that the server can
 * render a page in this browser's language. Absent when there is no choice (`requestLocale`).
 */
export const LOCALE_COOKIE = 'agents_locale';

const LOCALE_COOKIE_MAX_AGE = 60 * 60 * 24 * 365;

export function writeLocaleCookie(locale: Locale | null): void {
  try {
    const secure = window.location.protocol === 'https:' ? '; Secure' : '';
    document.cookie = locale
      ? `${LOCALE_COOKIE}=${locale}; Path=/; Max-Age=${LOCALE_COOKIE_MAX_AGE}; SameSite=Lax${secure}`
      : `${LOCALE_COOKIE}=; Path=/; Max-Age=0; SameSite=Lax${secure}`;
  } catch {
    // Without it the server renders a page in the negotiated language first.
  }
}

/**
 * Most preferred first, as `navigator.languages` lists them; a tag refused with `q=0` is left out.
 */
export function acceptedLanguages(header: string | null | undefined): string[] {
  if (!header) return [];
  return header
    .split(',')
    .map((part, index) => {
      const [tag = '', ...params] = part.trim().split(';');
      const q = params.map((param) => param.trim()).find((param) => param.startsWith('q='));
      const weight = q === undefined ? 1 : Number.parseFloat(q.slice(2));
      return { tag: tag.trim(), weight: Number.isFinite(weight) ? weight : 0, index };
    })
    .filter(({ tag, weight }) => tag && tag !== '*' && weight > 0)
    .sort((a, b) => b.weight - a.weight || a.index - b.index)
    .map(({ tag }) => tag);
}

/**
 * The language to render a request's page in: this browser's choice, else the language stored with
 * the signed-in account, else the nearest to the browser's own.
 */
export function requestLocale(
  cookie: string | undefined,
  acceptLanguage: string | null,
  account?: string | null,
): Locale {
  if (isLocale(cookie)) return cookie;
  return isLocale(account) ? account : negotiateLocale(acceptedLanguages(acceptLanguage));
}

export function readStoredLocale(): Locale | null {
  try {
    const raw = window.localStorage.getItem(LOCALE_STORAGE_KEY);
    return isLocale(raw) ? raw : null;
  } catch {
    return null;
  }
}

/** The language chosen in this browser, else the nearest to its own. */
export function browserLocale(): Locale {
  return readStoredLocale() ?? negotiateLocale(navigator.languages ?? [navigator.language]);
}

export function writeStoredLocale(locale: Locale): void {
  try {
    const store = window.localStorage;
    store.setItem(LOCALE_STORAGE_KEY, locale);
    store.setItem(LOCALE_CHOSEN_AT_KEY, new Date().toISOString());
    // A fresh choice on this browser: the account sync claims it.
    store.setItem(LOCALE_OWNER_KEY, '');
    store.setItem(LOCALE_STORED_KEY, 'false');
  } catch {
    // Not persisting the choice still leaves it applied to this tab.
  }
}

function readLocaleChosenAt(): string | null {
  try {
    const raw = window.localStorage.getItem(LOCALE_CHOSEN_AT_KEY);
    return raw && !Number.isNaN(Date.parse(raw)) ? raw : null;
  } catch {
    return null;
  }
}

/**
 * Only a choice not yet stored, made signed out or in the same account, may be carried into an
 * account: one account's language never spreads to another signed in on the same browser.
 */
export interface LocaleChoice {
  chosenAt: string | null;
  owner: string;
  stored: boolean;
}

export function readLocaleChoice(): LocaleChoice {
  try {
    const store = window.localStorage;
    return {
      chosenAt: readLocaleChosenAt(),
      owner: store.getItem(LOCALE_OWNER_KEY) ?? '',
      stored: store.getItem(LOCALE_STORED_KEY) === 'true',
    };
  } catch {
    return { chosenAt: null, owner: '', stored: false };
  }
}

export function markLocaleChoice(choice: {
  chosenAt?: string | null;
  owner: string;
  stored: boolean;
}): void {
  try {
    const store = window.localStorage;
    if (choice.chosenAt) store.setItem(LOCALE_CHOSEN_AT_KEY, choice.chosenAt);
    store.setItem(LOCALE_OWNER_KEY, choice.owner);
    store.setItem(LOCALE_STORED_KEY, choice.stored ? 'true' : 'false');
  } catch {
    // Without it the next sign-in treats the choice as nobody's stored one.
  }
}
