// English is the fallback, so its strings are never fetched on demand: a page has them once its
// code runs. Most areas of the app say strings of their own (Admin, each settings page, the
// trajectory), and the dictionary of such an area comes with that area's code. It adds itself here
// as it is imported, so the area's page, layout or lazy part imports it:
//
//   import '@/lib/i18n/dictionaries/teams';
//
// `englishStrings.test.ts` fails when a page could say a string that nothing it imports adds.

import { shellEn } from './dictionaries/shell';
import type { TranslationKey } from './dictionaries/en';

const strings = { ...shellEn } as Record<TranslationKey, string>;

/** Add an area's strings. Its dictionary calls this as it is imported. */
export function english<T extends Record<string, string>>(area: T): T {
  Object.assign(strings, area);
  return area;
}

/** The strings added so far; typed as all of them, which the test above vouches for. */
export const ENGLISH: Readonly<Record<TranslationKey, string>> = strings;
