// The strings of the frame a signed-in page opens with (`OpeningShell`), which the server sends
// with it: the browser has not loaded its language's chunk by then. `server-only` keeps these
// imports out of the client bundle.

import 'server-only';

import type { Dictionary, TranslationKey } from './translate';
import type { Locale } from './locales';
import { NOT_FOUND_STRINGS } from './notFoundStrings.server';
import { accountsZhCN } from './dictionaries/accounts.zh-CN';
import { newTaskZhCN } from './dictionaries/newTask.zh-CN';
import { sidebarZhCN } from './dictionaries/sidebar.zh-CN';

const OPENING_KEYS = [
  'common.loading',
  'composer.heading',
  'composer.placeholder',
  'sidebar.archived',
  'sidebar.newTask',
  'sidebar.projects',
] as const satisfies readonly TranslationKey[];

const DICTIONARIES: Record<
  Exclude<Locale, 'en'>,
  Pick<Dictionary, (typeof OPENING_KEYS)[number]>
> = {
  'zh-CN': { ...accountsZhCN, ...sidebarZhCN, ...newTaskZhCN },
};

/** With those of the not-found screen. Nothing for English, which ships with every page. */
export function openingStrings(locale: Locale): Partial<Dictionary> | undefined {
  if (locale === 'en') return undefined;
  const dictionary = DICTIONARIES[locale];
  const frame = Object.fromEntries(OPENING_KEYS.map((key) => [key, dictionary[key]]));
  return { ...frame, ...NOT_FOUND_STRINGS[locale] };
}
