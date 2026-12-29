'use client';

import { useCallback, useEffect, useLayoutEffect, useState } from 'react';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import {
  clearAnnouncementDraft,
  keepAnnouncementDraft,
  readAnnouncementDraft,
} from '@/lib/announcementDraft';
import { EMPTY_DRAFT, type Draft } from './message';

export interface Written {
  draft: Draft;
  atTime: boolean;
  when: string;
  /**
   * An attempt to send ended without a clear answer, so it may have gone. Only a send that succeeds
   * settles it, whatever is changed in the message meanwhile.
   */
  doubt: boolean;
}

const NOTHING: Written = { draft: EMPTY_DRAFT, atTime: false, when: '', doubt: false };
const isNothing = (written: Written) => JSON.stringify(written) === JSON.stringify(NOTHING);

const isText = (value: unknown): value is string => typeof value === 'string';
const isTexts = (value: unknown) => Array.isArray(value) && value.every(isText);

/** What was kept, unless an earlier release wrote it in another shape. */
function keptOf(accountId: string | undefined): Written | null {
  const kept = readAnnouncementDraft(accountId) as Partial<Written> | null;
  const draft = kept?.draft;
  if (!kept || !draft || typeof draft.fields !== 'object' || !draft.fields) return null;
  const sound =
    ['maintenance', 'announcement', 'custom'].includes(draft.kind) &&
    [draft.subject, draft.body, kept.when, ...Object.values(draft.fields)].every(isText) &&
    isTexts(draft.statuses) &&
    isTexts(draft.admissions);
  if (!sound) return null;
  return {
    draft,
    atTime: kept.atTime === true,
    when: kept.when ?? '',
    doubt: kept.doubt === true,
  };
}

function markKept(accountId: string | undefined, doubt: boolean) {
  const kept = keptOf(accountId);
  if (kept) keepAnnouncementDraft(accountId, { ...kept, doubt });
}

/**
 * What the form holds, kept for this tab until it is sent. The preview and the count are not kept:
 * a message that comes back is shown and counted again like any other.
 */
export function useDraft() {
  const account = useSignedInAccount();
  const [written, setWritten] = useState(NOTHING);
  const [restored, setRestored] = useState(false);
  // After the first render, which the server draws too, and before it is seen.
  useLayoutEffect(() => {
    const kept = keptOf(account);
    if (kept) setWritten(kept);
    setRestored(true);
  }, [account]);
  useEffect(() => {
    if (!restored) return;
    if (isNothing(written)) clearAnnouncementDraft(account);
    else keepAnnouncementDraft(account, written);
  }, [account, restored, written]);

  return {
    written,
    /** Whether there is anything to throw away. */
    begun: !isNothing(written),
    change: useCallback(
      (change: (written: Written) => Partial<Written>) =>
        setWritten((previous) => ({ ...previous, ...change(previous) })),
      [],
    ),
    /** As a request to send goes out: the page may be left, or closed, before its answer. */
    attempted: useCallback(() => markKept(account, true), [account]),
    /** Whether the message may have gone, once that request has ended without success. */
    setDoubt: useCallback(
      (doubt: boolean) => {
        setWritten((previous) => ({ ...previous, doubt }));
        // Also for a form that has been left meanwhile.
        markKept(account, doubt);
      },
      [account],
    ),
    /** Once it is sent. The form still shows it, unchanged, until its page has gone. */
    forget: useCallback(() => clearAnnouncementDraft(account), [account]),
    startOver: useCallback(() => setWritten(NOTHING), []),
  };
}
