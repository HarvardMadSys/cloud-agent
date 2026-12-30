// The strings that a signed-out page needs before the browser has loaded its language's chunk: the
// server sends them with the page, and anything else reads in English until then. `server-only`
// keeps these imports out of the client bundle.

import 'server-only';

import type { Dictionary } from './translate';
import type { Locale } from './locales';
import { NOT_FOUND_STRINGS } from './notFoundStrings.server';
import { accountParityZhCN } from './dictionaries/accountParity.zh-CN';
import { accountsZhCN } from './dictionaries/accounts.zh-CN';
import { commonZhCN } from './dictionaries/common.zh-CN';
import { landingZhCN } from './dictionaries/landing.zh-CN';
import { providerSignInZhCN } from './dictionaries/providerSignIn.zh-CN';
import { settingsNavigationZhCN } from './dictionaries/settingsNavigation.zh-CN';
import { setupRecoveryZhCN } from './dictionaries/setupRecovery.zh-CN';
import { siteFooterZhCN } from './dictionaries/siteFooter.zh-CN';
import { teamsZhCN } from './dictionaries/teams.zh-CN';
import { termsReaderZhCN } from './dictionaries/termsReader.zh-CN';

/** What signing in, signing up and an invitation say, of dictionaries that hold more. */
const OPENING = [
  'account.',
  'accounts.',
  'login.',
  'phone.',
  'providerSignIn.',
  'security.back',
  'security.title',
  'signup.',
  'teams.join.',
  'teams.loading',
  'terms.',
];
const opening = Object.fromEntries(
  Object.entries({
    ...accountParityZhCN,
    ...providerSignInZhCN,
    ...settingsNavigationZhCN,
    ...teamsZhCN,
    ...termsReaderZhCN,
  }).filter(([key]) => OPENING.some((start) => key.startsWith(start))),
);

const SIGNED_OUT_STRINGS: Record<Exclude<Locale, 'en'>, Partial<Dictionary>> = {
  'zh-CN': {
    ...landingZhCN,
    ...siteFooterZhCN,
    ...commonZhCN,
    ...accountsZhCN,
    ...setupRecoveryZhCN,
    ...opening,
    ...NOT_FOUND_STRINGS['zh-CN'],
  },
};

/** Nothing for English, which comes with the code that says it. */
export function signedOutStrings(locale: Locale): Partial<Dictionary> | undefined {
  return locale === 'en' ? undefined : SIGNED_OUT_STRINGS[locale];
}
