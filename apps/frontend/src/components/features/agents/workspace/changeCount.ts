'use client';

import { useLocale } from '@/components/providers';
import { cachedNumberFormat } from '@/lib/intlCache';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import type { TranslationKey } from '@/lib/i18n/translate';
import { isActiveJobState } from '../conversationJob';
import type { AgentJob } from '../types';
import { knownChangeCount } from './workspaceGitMetadata';

const ROUNDED_FROM = 1000;

/**
 * A changed-file count short enough for a badge. From 1,000 on it is rounded down to two
 * significant figures in the language's compact form, with a plus when anything was rounded off:
 * 2,464 is "2.4K+" in English and "2400+" in Chinese, whose compact form starts at 万.
 */
export function changeCountLabel(count: number, lang: string): string {
  if (count < ROUNDED_FROM) return cachedNumberFormat(lang).format(count);
  // The place of the second digit: 100 for 2,464, 1,000 for 12,345.
  const step = 10 ** (String(Math.trunc(count)).length - 2);
  const rounded = Math.floor(count / step) * step;
  const label = cachedNumberFormat(lang, 'compact1', {
    notation: 'compact',
    maximumFractionDigits: 1,
  }).format(rounded);
  return rounded < count ? `${label}+` : label;
}

/** The changed files as the page counts them, or what it says while it has no count. */
export type ShownChangeCount = number | TranslationKey;

/**
 * The count that the header and the Git panel show. The status is read as a turn starts, and a
 * conversation's first turn has no workspace then: while it is live, that does not say 0 files.
 */
export function shownChangeCount(
  job: Parameters<typeof knownChangeCount>[0] & Pick<AgentJob, 'state' | 'workspaceGitAvailable'>,
): ShownChangeCount {
  if (job.workspaceGitAvailable === false && isActiveJobState(job.state)) {
    return 'jobPage.changesNotCounted';
  }
  const uncounted = job.workspaceGitMetadataFailed
    ? 'jobPage.changesUncounted'
    : 'jobPage.countingChanges';
  return knownChangeCount(job) ?? uncounted;
}

/** The Changes badge's text, and its tooltip with the exact count in words. */
export function useChangeCount(count: number): { label: string; title: string } {
  const { locale, t } = useLocale();
  const lang = LOCALE_HTML_LANG[locale];
  return {
    label: changeCountLabel(count, lang),
    title: t(count === 1 ? 'gitPanel.files.one' : 'gitPanel.files.other', {
      count: cachedNumberFormat(lang).format(count),
    }),
  };
}
