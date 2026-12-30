'use client';
import { useMemo, type ReactNode } from 'react';

import { useLocale } from '@/components/providers/LocaleProvider';
import {
  ENGLISH_VALUE_WORDS,
  ValueWordsProvider,
  type ValueWords,
} from '@/components/features/admin/values/valueWords';
import type { ReviewWords } from '@/components/features/admin/values/reviewWords';
import { cachedListFormat } from '@/lib/intlCache';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';

// What only settings can say: an account has no secret, no value that has no highest one, and no
// value that another one rules out or that would be lost.
const {
  atLeast,
  bytes,
  cannotGoBack,
  defaultIs,
  discardOf,
  isNow,
  noLongerApplies,
  notSaved,
  undoLeavesOut,
} = ENGLISH_VALUE_WORDS;
const OF_SETTINGS = {
  atLeast,
  bytes,
  cannotGoBack,
  defaultIs,
  discardOf,
  isNow,
  noLongerApplies,
  notSaved,
  undoLeavesOut,
};

/** Around the page of one user: what the parts for changing values say on it. */
export function UserValueWords({ children }: { children: ReactNode }) {
  const { locale, t } = useLocale();
  const words = useMemo((): Omit<ValueWords, 'settings'> => {
    const list = cachedListFormat(LOCALE_HTML_LANG[locale], 'and', { type: 'conjunction' });
    const cancel = t('adminAccounts.many.cancel');
    return {
      ...OF_SETTINGS,
      list: (names) => list.format(names),
      notSet: t('adminAccounts.values.notSet'),
      was: (value) => t('adminAccounts.values.was', { value }),
      cancel,
      undo: t('adminAccounts.values.undo'),
      undoOf: (label) => t('adminAccounts.values.undoOf', { label }),
      shared: {
        label: t('adminAccounts.values.everyUser'),
        after: t('adminAccounts.values.asEveryUser'),
        followed: t('adminAccounts.values.sameAsEveryUser'),
        is: (value) => t('adminAccounts.values.everyUserIs', { value }),
        useHereToo: t('adminAccounts.values.useHereToo'),
        use: t('adminAccounts.values.useForAll'),
        keepHere: t('adminAccounts.values.keepHere'),
      },
      allowed: t('adminAccounts.values.allowed'),
      appliesTo: t('adminAccounts.values.appliesTo'),
      range: (lowest, highest) => t('adminAccounts.values.range', { lowest, highest }),
      atMost: (highest) => t('adminAccounts.values.atMost', { highest }),
      characters: (count) => t('adminAccounts.values.characters', { count }),
      between: (lowest, highest) => t('adminAccounts.values.between', { lowest, highest }),
      sentence: (text) => t('adminAccounts.values.sentence', { text }),
      enterNumber: t('adminAccounts.values.enterNumber'),
      enterWholeNumber: t('adminAccounts.values.enterWholeNumber'),
      unsavedChanges: t('adminAccounts.values.unsavedChanges'),
      unsaved: (count) =>
        count === 1
          ? t('adminAccounts.values.unsavedOne')
          : t('adminAccounts.values.unsaved', { count }),
      noneUnsaved: t('adminAccounts.values.noneUnsaved'),
      discard: t('adminAccounts.values.discard'),
      discarded: (count) =>
        count === 1
          ? t('adminAccounts.values.discardedOne')
          : t('adminAccounts.values.discarded', { count }),
      review: t('adminAccounts.values.review'),
      closeReview: t('adminAccounts.values.closeReview'),
      notAllowed: (label) => t('adminAccounts.values.notAllowed', { label }),
      leaveTitle: t('adminAccounts.leave.title'),
      leaveText: (_, parts) => t('adminAccounts.leave.unsaved', { parts }),
      leave: t('adminAccounts.leave.leave'),
      stay: t('adminAccounts.leave.stay'),
      saved: (count) =>
        count === 1
          ? t('adminAccounts.values.savedOne')
          : t('adminAccounts.values.saved', { count }),
      changedBack: t('adminAccounts.values.changedBack'),
      notChangedBack: (why) => t('adminAccounts.values.notChangedBack', { why }),
      changedAgain: (names) => t('adminAccounts.values.changedAgain', { names }),
    };
  }, [locale, t]);
  const review = useMemo(
    (): Omit<ReviewWords, 'settings'> => ({
      title: (count) =>
        count === 1
          ? t('adminAccounts.values.titleOne')
          : t('adminAccounts.values.title', { count }),
      from: t('adminAccounts.values.from'),
      to: t('adminAccounts.values.to'),
      showAll: t('adminAccounts.values.showAll'),
      showLess: t('adminAccounts.values.showLess'),
      appliesTo: (what) => t('adminAccounts.values.appliesToWhat', { what }),
      leaveOut: (label) => t('adminAccounts.values.leaveOut', { label }),
      note: t('adminAccounts.values.note'),
      notePlaceholder: t('adminAccounts.values.why'),
      save: t('adminAccounts.values.save'),
      saving: t('adminAccounts.values.saving'),
      sharedValue: t('adminAccounts.values.valueForAll'),
      changedOf: (label) => t('adminAccounts.values.changedOf', { label }),
      changed: (value) => t('adminAccounts.values.changed', { value }),
      keepMine: t('adminAccounts.values.keepMine'),
      keepTheirs: t('adminAccounts.values.keepTheirs'),
    }),
    [t],
  );
  return (
    <ValueWordsProvider words={words} review={review}>
      {children}
    </ValueWordsProvider>
  );
}
