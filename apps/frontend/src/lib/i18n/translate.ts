import { APIError, noAnswer, ownWords } from '@/lib/utils/errors';
import type { TranslationKey } from './dictionaries/en';
import { ENGLISH } from './english';
import type { Locale } from './locales';

export type { TranslationKey };

export type Dictionary = Record<TranslationKey, string>;

type DictionaryPart = 'core' | 'admin';

/**
 * English is the source and the fallback, so it ships with the code that says it (`english.ts`).
 * Every other language is fetched on demand, split into user-facing strings (`core`) and
 * admin-console strings (`admin`) so regular pages never download the admin translations.
 */
const PART_IMPORTERS: Record<
  Exclude<Locale, 'en'>,
  Record<DictionaryPart, () => Promise<Partial<Dictionary>>>
> = {
  'zh-CN': {
    core: () => import('./dictionaries/zh-CN-core').then((module) => module.zhCNCore),
    admin: () => import('./dictionaries/zh-CN-admin').then((module) => module.zhCNAdmin),
  },
};

const loaded = new Map<Locale, Partial<Dictionary>>([['en', ENGLISH]]);
const loadedParts = new Map<Locale, Set<DictionaryPart>>([['en', new Set(['core', 'admin'])]]);
const loadingParts = new Map<string, Promise<Partial<Dictionary>>>();
const loadingFull = new Map<Locale, Promise<Dictionary>>();

function hasPart(locale: Locale, part: DictionaryPart): boolean {
  return loadedParts.get(locale)?.has(part) ?? false;
}

export function isCoreDictionaryLoaded(locale: Locale): boolean {
  return hasPart(locale, 'core');
}

export function isAdminDictionaryLoaded(locale: Locale): boolean {
  return hasPart(locale, 'admin');
}

export function isDictionaryLoaded(locale: Locale): boolean {
  return hasPart(locale, 'core') && hasPart(locale, 'admin');
}

function mergePart(
  locale: Locale,
  part: DictionaryPart,
  entries: Partial<Dictionary>,
): Partial<Dictionary> {
  let target = loaded.get(locale);
  if (!target) {
    target = {};
    loaded.set(locale, target);
  }
  Object.assign(target, entries);
  let parts = loadedParts.get(locale);
  if (!parts) {
    parts = new Set();
    loadedParts.set(locale, parts);
  }
  parts.add(part);
  return target;
}

function loadPart(locale: Locale, part: DictionaryPart): Promise<Partial<Dictionary>> {
  if (locale === 'en') return Promise.resolve(ENGLISH);
  if (hasPart(locale, part)) return Promise.resolve(loaded.get(locale)!);
  const key = `${locale}:${part}`;
  let pending = loadingParts.get(key);
  if (!pending) {
    pending = PART_IMPORTERS[locale][part]()
      .then((entries) => mergePart(locale, part, entries))
      .finally(() => loadingParts.delete(key));
    loadingParts.set(key, pending);
  }
  return pending;
}

/**
 * Load the user-facing strings for `locale`. Concurrent callers share one request; a failed one is
 * forgotten, so the next call tries again.
 */
export function loadCoreDictionary(locale: Locale): Promise<Partial<Dictionary>> {
  return loadPart(locale, 'core');
}

/**
 * Load the admin-console strings for `locale`. Concurrent callers share one request; a failed one
 * is forgotten, so the next call tries again.
 */
export function loadAdminDictionary(locale: Locale): Promise<Partial<Dictionary>> {
  return loadPart(locale, 'admin');
}

/**
 * Load every string for `locale` (both core and admin chunks). Concurrent callers share one
 * request; a failed one is forgotten, so the next call tries again.
 */
export function loadDictionary(locale: Locale): Promise<Dictionary> {
  if (locale === 'en') return Promise.resolve(ENGLISH);
  if (isDictionaryLoaded(locale)) return Promise.resolve(loaded.get(locale) as Dictionary);
  let pending = loadingFull.get(locale);
  if (!pending) {
    pending = Promise.all([loadCoreDictionary(locale), loadAdminDictionary(locale)])
      .then(() => loaded.get(locale) as Dictionary)
      .finally(() => loadingFull.delete(locale));
    loadingFull.set(locale, pending);
  }
  return pending;
}

export type TranslationVars = Record<string, string | number>;

const PLACEHOLDER = /\{(\w+)\}/g;

/**
 * Look up `key` in `locale` and substitute `{placeholders}`.
 *
 * Until the dictionary loads, answers from `sent`, the strings the server sent with the page, else
 * in English. `sent` is the caller's to hold, never shared between requests here.
 *
 * A placeholder with no variable stays in the output: `Show {count} more` is a visible bug.
 */
export function translate(
  locale: Locale,
  key: TranslationKey,
  vars?: TranslationVars,
  sent?: Partial<Dictionary>,
): string {
  const template = loaded.get(locale)?.[key] ?? sent?.[key] ?? ENGLISH[key] ?? key;
  if (!vars) return template;
  return template.replace(PLACEHOLDER, (match, name: string) =>
    name in vars ? String(vars[name]) : match,
  );
}

export type Translator = (key: TranslationKey, vars?: TranslationVars) => string;

/**
 * Something shown that a change of language must say again: a key translated as it is shown, or
 * text from elsewhere, shown as it came.
 */
export type Message = { key: TranslationKey; vars?: TranslationVars } | { text: string };

/**
 * What a failed request says: the client's words for a refusal it words itself, else the error's
 * own, else that the request got no answer, else `key`'s.
 */
export function failure(cause: unknown, key: TranslationKey, vars?: TranslationVars): Message {
  if (cause instanceof APIError && cause.wording) return { key: cause.wording };
  const text = ownWords(cause);
  if (text !== null) return { text };
  return noAnswer(cause) ? { key: 'common.networkError' } : { key, vars };
}

export function say(t: Translator, message: Message): string {
  return 'text' in message ? message.text : t(message.key, message.vars);
}
