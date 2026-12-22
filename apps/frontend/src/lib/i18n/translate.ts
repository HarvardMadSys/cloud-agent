import { APIError, noAnswer, ownWords } from '@/lib/utils/errors';
import type { TranslationKey } from './dictionaries/en';
import { ENGLISH } from './english';
import type { Locale } from './locales';

export type { TranslationKey };

export type Dictionary = Record<TranslationKey, string>;

/**
 * English is the source and the fallback, so it ships with the code that says it (`english.ts`).
 * Every other language is a chunk fetched on demand: bundled, the Chinese was about 45 KB (gzipped)
 * of every first load.
 */
const IMPORTERS: Record<Locale, () => Promise<Dictionary>> = {
  en: async () => ENGLISH,
  'zh-CN': () => import('./dictionaries/zh-CN').then((module) => module.zhCN),
};

const loaded = new Map<Locale, Dictionary>([['en', ENGLISH]]);
const loading = new Map<Locale, Promise<Dictionary>>();
export function isDictionaryLoaded(locale: Locale): boolean {
  return loaded.has(locale);
}

/**
 * Concurrent callers share one request; a failed one is forgotten, so the next call tries again.
 */
export function loadDictionary(locale: Locale): Promise<Dictionary> {
  const ready = loaded.get(locale);
  if (ready) return Promise.resolve(ready);
  let pending = loading.get(locale);
  if (!pending) {
    pending = IMPORTERS[locale]()
      .then((dictionary) => {
        loaded.set(locale, dictionary);
        return dictionary;
      })
      .finally(() => loading.delete(locale));
    loading.set(locale, pending);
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
