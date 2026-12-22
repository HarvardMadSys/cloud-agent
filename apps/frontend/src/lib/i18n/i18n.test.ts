// @vitest-environment jsdom
import { beforeAll, beforeEach, describe, expect, it } from 'vitest';
import { en } from './dictionaries/en';
import {
  DEFAULT_LOCALE,
  LOCALES,
  LOCALE_COOKIE,
  LOCALE_STORAGE_KEY,
  acceptedLanguages,
  isLocale,
  negotiateLocale,
  readStoredLocale,
  requestLocale,
  writeLocaleCookie,
  writeStoredLocale,
  type Locale,
} from './locales';
import { loadDictionary, translate, type Dictionary } from './translate';

let DICTIONARIES = {} as Record<Locale, Dictionary>;
beforeAll(async () => {
  const loaded = await Promise.all(
    LOCALES.map(async (locale) => [locale, await loadDictionary(locale)] as const),
  );
  DICTIONARIES = Object.fromEntries(loaded) as Record<Locale, Dictionary>;
});

describe('negotiateLocale', () => {
  it('takes an exact tag', () => {
    expect(negotiateLocale(['zh-CN'])).toBe('zh-CN');
  });

  it('matches on the primary subtag, so zh-TW lands on Chinese', () => {
    expect(negotiateLocale(['zh-TW', 'en-US'])).toBe('zh-CN');
    expect(negotiateLocale(['zh'])).toBe('zh-CN');
  });

  it('respects the order the browser gave', () => {
    expect(negotiateLocale(['fr-FR', 'en-GB', 'zh-CN'])).toBe('en');
  });

  it('falls back to the default when nothing is shipped', () => {
    expect(negotiateLocale(['fr', 'de'])).toBe(DEFAULT_LOCALE);
    expect(negotiateLocale([])).toBe(DEFAULT_LOCALE);
  });
});

describe('stored locale', () => {
  beforeEach(() => window.localStorage.clear());

  it('round-trips, and reports null when nothing was ever chosen', () => {
    // Null, not the default: "never chose" must stay distinguishable from "chose English".
    expect(readStoredLocale()).toBeNull();
    writeStoredLocale('zh-CN');
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('zh-CN');
    expect(readStoredLocale()).toBe('zh-CN');
  });

  it('ignores an unrecognised value', () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'klingon');
    expect(readStoredLocale()).toBeNull();
  });
});

describe('the language a request asks for', () => {
  it('lists Accept-Language tags by weight, keeping the order of equal ones', () => {
    expect(acceptedLanguages('fr-CH, fr;q=0.9, en;q=0.8, de;q=0.7, *;q=0.5')).toEqual([
      'fr-CH',
      'fr',
      'en',
      'de',
    ]);
    expect(acceptedLanguages('en;q=0.4, zh-CN;q=0.9, ja')).toEqual(['ja', 'zh-CN', 'en']);
    expect(acceptedLanguages('zh;q=0, en;q=abc, de')).toEqual(['de']);
    expect(acceptedLanguages(null)).toEqual([]);
    expect(acceptedLanguages('')).toEqual([]);
  });

  it('takes the stored choice the browser sent, else negotiates as the browser does', () => {
    expect(requestLocale('zh-CN', 'en-US,en;q=0.9')).toBe('zh-CN');
    expect(requestLocale('en', 'zh-CN,zh;q=0.9')).toBe('en');
    expect(requestLocale(undefined, 'zh-TW,zh;q=0.9,en;q=0.8')).toBe('zh-CN');
    expect(requestLocale(undefined, 'fr-FR,en;q=0.5,zh;q=0.4')).toBe('en');
    // A cookie that names no shipped language is ignored, not trusted.
    expect(requestLocale('xx', 'zh-CN')).toBe('zh-CN');
    expect(requestLocale(undefined, null)).toBe(DEFAULT_LOCALE);
  });

  it('takes the account’s language after the browser’s choice and before its own list', () => {
    expect(requestLocale('en', 'zh-CN', 'zh-CN')).toBe('en');
    expect(requestLocale(undefined, 'en-US,en;q=0.9', 'zh-CN')).toBe('zh-CN');
    expect(requestLocale(undefined, 'zh-CN', 'en')).toBe('en');
    expect(requestLocale(undefined, 'zh-CN', 'xx')).toBe('zh-CN');
    expect(requestLocale(undefined, 'zh-CN', null)).toBe('zh-CN');
  });

  it('keeps the cookie the server reads equal to the stored choice', () => {
    const cookie = () =>
      document.cookie
        .split('; ')
        .find((part) => part.startsWith(`${LOCALE_COOKIE}=`))
        ?.slice(LOCALE_COOKIE.length + 1);
    writeLocaleCookie('zh-CN');
    expect(cookie()).toBe('zh-CN');
    writeLocaleCookie('en');
    expect(cookie()).toBe('en');
    writeLocaleCookie(null);
    expect(cookie()).toBeUndefined();
  });
});

describe('translate', () => {
  it('substitutes placeholders', () => {
    expect(translate('en', 'settings.usage.showMore', { count: 7 })).toBe('Show 7 more');
    expect(translate('zh-CN', 'settings.usage.showMore', { count: 7 })).toBe('再显示 7 个');
  });

  it('leaves an unsupplied placeholder visible rather than blanking it', () => {
    expect(translate('en', 'settings.usage.showMore')).toBe('Show {count} more');
  });

  it('answers in the requested language', () => {
    expect(translate('en', 'settings.title')).toBe('My settings');
    expect(translate('zh-CN', 'settings.title')).toBe('我的设置');
  });
});

describe('dictionaries', () => {
  it('leave no string empty', () => {
    for (const locale of LOCALES) {
      const blank = Object.entries(DICTIONARIES[locale])
        .filter(([, value]) => value.trim() === '')
        .map(([key]) => `${locale}:${key}`);
      expect(blank).toEqual([]);
    }
  });

  it('use the same placeholders in every language', () => {
    const holes = (value: string) => [...value.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
    const mismatched = (Object.keys(en) as (keyof typeof en)[])
      .filter((key) => {
        const source = holes(en[key]);
        return LOCALES.some(
          (locale) => JSON.stringify(holes(DICTIONARIES[locale][key])) !== JSON.stringify(source),
        );
      })
      .map(String);
    expect(mismatched).toEqual([]);
  });
});

describe('isLocale', () => {
  it('accepts shipped tags only', () => {
    expect(LOCALES.every(isLocale)).toBe(true);
    expect([null, 'zh', 'en-US', ''].some(isLocale)).toBe(false);
  });
});
