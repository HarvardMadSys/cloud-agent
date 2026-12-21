// The strings of a language other than English that a signed-out page needs
// before the browser has loaded that language's chunk (#1678).
//
// A request without a session cookie renders the home page on the server, in
// the language the request asks for (`requestLocale`). English ships with
// every page; another language is a chunk of its own (`translate.ts`), which
// the browser fetches only once the page is running. So the server sends the
// few strings the signed-out views need with the page itself, and the browser
// renders them the same way before the chunk lands: the home page, the footer
// under it and "page not found". Anything else reads in English until then,
// on the server and in the browser alike.
//
// `server-only` keeps these imports out of the client bundle: in the browser
// they would ship every reader the Chinese the chunk exists to keep from them.

import 'server-only';

import type { Dictionary } from './translate';
import type { Locale } from './locales';
import { landingZhCN } from './dictionaries/landing.zh-CN';
import { notFoundZhCN } from './dictionaries/notFound.zh-CN';
import { siteFooterZhCN } from './dictionaries/siteFooter.zh-CN';

const SIGNED_OUT_STRINGS: Record<Exclude<Locale, 'en'>, Partial<Dictionary>> = {
  'zh-CN': { ...landingZhCN, ...siteFooterZhCN, ...notFoundZhCN },
};

/** What to send with a signed-out page shown in `locale`; nothing for English. */
export function signedOutStrings(locale: Locale): Partial<Dictionary> | undefined {
  return locale === 'en' ? undefined : SIGNED_OUT_STRINGS[locale];
}
