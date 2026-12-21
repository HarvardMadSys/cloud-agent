import { APIError, noAnswer, ownWords } from '@/lib/utils/errors';
import { en, type TranslationKey } from './dictionaries/en';
import type { Locale } from './locales';

export type { TranslationKey };

export type Dictionary = Record<TranslationKey, string>;

/**
 * How each language's strings reach the page.
 *
 * English is the source and the fallback, so it ships with every page. Every
 * other language is a chunk of its own, fetched only for a reader who uses it:
 * bundled together, the Chinese was about 45 KB (gzipped) of every page's
 * first load, `/login` included, for readers who never see it.
 */
const IMPORTERS: Record<Locale, () => Promise<Dictionary>> = {
  en: async () => en,
  'zh-CN': () => import('./dictionaries/zh-CN').then((module) => module.zhCN),
};

const loaded = new Map<Locale, Dictionary>([['en', en]]);
const loading = new Map<Locale, Promise<Dictionary>>();
// Strings of a language the server sent with the page (`seedDictionary`).
const seeded = new Map<Locale, Partial<Dictionary>>();

/**
 * Strings of `locale` that the server sent with the page, so the parts of it
 * the server rendered in that language read the same once the browser renders
 * them, before the language's own chunk is in (#1678). Only `translate` reads
 * them: `locale` does not count as loaded, and its chunk still loads.
 */
export function seedDictionary(locale: Locale, strings: Partial<Dictionary>): void {
  if (loaded.has(locale)) return;
  seeded.set(locale, { ...seeded.get(locale), ...strings });
}

/** Whether `translate` can answer in `locale` now, rather than in English. */
export function isDictionaryLoaded(locale: Locale): boolean {
  return loaded.has(locale);
}

/**
 * Fetch `locale`'s dictionary, once. Callers that ask while it is on its way
 * share that one request. A failed request is forgotten, so the next call
 * tries again rather than failing for the rest of the page's life.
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

/** Values a placeholder can take. Numbers are formatted by the caller's locale. */
export type TranslationVars = Record<string, string | number>;

const PLACEHOLDER = /\{(\w+)\}/g;

/**
 * Look up `key` in `locale` and substitute `{placeholders}`.
 *
 * A language whose dictionary has not loaded yet answers with the strings the
 * server sent for it, if any, and otherwise in English, as it does for a key
 * it lacks.
 *
 * A placeholder with no matching variable is left in the output verbatim rather
 * than blanked. `Show {count} more` is a visible bug worth fixing; `Show  more`
 * reads like a design choice and survives to production.
 */
export function translate(locale: Locale, key: TranslationKey, vars?: TranslationVars): string {
  const template = loaded.get(locale)?.[key] ?? seeded.get(locale)?.[key] ?? en[key] ?? key;
  if (!vars) return template;
  return template.replace(PLACEHOLDER, (match, name: string) =>
    name in vars ? String(vars[name]) : match,
  );
}

export type Translator = (key: TranslationKey, vars?: TranslationVars) => string;

/**
 * Something a page shows that a change of language must say again: its own
 * words, kept as a key and translated as they are shown, or text from
 * elsewhere, such as the service's own error, shown as it came.
 *
 * Stored translated, a notice or error stays in the language it was set in,
 * and an effect that sets one has to depend on `t`: a change of language then
 * runs the effect again, which reads its data again and resets what it shows.
 */
export type Message = { key: TranslationKey; vars?: TranslationVars } | { text: string };

/**
 * What a failed request says: its error's own words, or else `key`'s. An error
 * with no words of its own (`ownWords`) says `key`'s too: `jsonOrThrow`'s for an
 * error body without a message, whose empty message would be shown as nothing,
 * and one whose words the client wrote itself, in English in every language:
 * the status line of a 5xx, 429 or timeout page that is not JSON, or
 * `safeFetch`'s for a request that got no answer. That last one says it got no
 * answer (`noAnswer`), in the reader's language: they can check their connection.
 * A refusal the client words itself (`worded`) says the client's words, kept as
 * their key so that a change of language says them again.
 */
export function failure(cause: unknown, key: TranslationKey, vars?: TranslationVars): Message {
  if (cause instanceof APIError && cause.wording) return { key: cause.wording };
  const text = ownWords(cause);
  if (text !== null) return { text };
  return noAnswer(cause) ? { key: 'common.networkError' } : { key, vars };
}

/** `message` in the language `t` translates into. */
export function say(t: Translator, message: Message): string {
  return 'text' in message ? message.text : t(message.key, message.vars);
}
