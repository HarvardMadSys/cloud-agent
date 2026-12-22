// The strings that a signed-out page needs before the browser has loaded its language's chunk: the
// server sends them with the page, and anything else reads in English until then. `server-only`
// keeps these imports out of the client bundle.

import 'server-only';

import type { Dictionary } from './translate';
import type { Locale } from './locales';
import { landingZhCN } from './dictionaries/landing.zh-CN';
import { notFoundZhCN } from './dictionaries/notFound.zh-CN';
import { siteFooterZhCN } from './dictionaries/siteFooter.zh-CN';

const SIGNED_OUT_STRINGS: Record<Exclude<Locale, 'en'>, Partial<Dictionary>> = {
  'zh-CN': { ...landingZhCN, ...siteFooterZhCN, ...notFoundZhCN },
};

/** Nothing for English, which comes with the code that says it. */
export function signedOutStrings(locale: Locale): Partial<Dictionary> | undefined {
  return locale === 'en' ? undefined : SIGNED_OUT_STRINGS[locale];
}
