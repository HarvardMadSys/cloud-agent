'use client';

import { useLocale } from '@/components/providers';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';

/** From this many changed files on, a badge shows a rounded count. */
const ROUNDED_FROM = 1000;

/**
 * A changed-file count short enough for a badge, in `lang`'s numbers.
 *
 * Below 1,000 it is the count itself. From 1,000 on, it is the count rounded
 * down to two significant figures in the language's compact form, with a plus
 * when anything was rounded off: 2,464 is "2.4K+" in English and "2400+" in
 * Chinese, whose compact form starts at 万. A tooltip gives the exact count.
 */
export function changeCountLabel(count: number, lang: string): string {
  if (count < ROUNDED_FROM) return count.toLocaleString(lang);
  // The place of the second digit: 100 for 2,464, 1,000 for 12,345.
  const step = 10 ** (String(Math.trunc(count)).length - 2);
  const rounded = Math.floor(count / step) * step;
  const label = new Intl.NumberFormat(lang, {
    notation: 'compact',
    maximumFractionDigits: 1,
  }).format(rounded);
  return rounded < count ? `${label}+` : label;
}

/**
 * The Changes badge's text and its tooltip, which says the exact count in
 * words ("2,464 changed files").
 */
export function useChangeCount(count: number): { label: string; title: string } {
  const { locale, t } = useLocale();
  const lang = LOCALE_HTML_LANG[locale];
  return {
    label: changeCountLabel(count, lang),
    title: t(count === 1 ? 'gitPanel.files.one' : 'gitPanel.files.other', {
      count: count.toLocaleString(lang),
    }),
  };
}
