'use client';

import { useCallback, useEffect, useLayoutEffect, useState } from 'react';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import {
  clearAnnouncementDraft,
  keepAnnouncementDraft,
  readAnnouncementDraft,
} from '@/lib/announcementDraft';
import { EMPTY_DRAFT, type Draft } from './message';

/**
 * What is known of attempts to send that did not end in success. Only one that succeeds settles it,
 * whatever is changed in the message meanwhile.
 * - `repeatable`: one may have gone, and all that may have carried the draft's key, so the server
 *   does not send it a second time.
 * - `unsure`: one may have gone without a key, which only a page of an earlier release sent.
 * - `gone`: one has, with other content than the draft has now.
 */
export type Doubt = 'repeatable' | 'unsure' | 'gone' | null;

export interface Written {
  draft: Draft;
  atTime: boolean;
  when: string;
  doubt: Doubt;
  /** Stands for this message at the server, from the first attempt that sent it one. */
  key: string | null;
  /** What becomes of `doubt` if the attempt under way is never answered. */
  pending: Doubt;
}

const NOTHING: Written = {
  draft: EMPTY_DRAFT,
  atTime: false,
  when: '',
  doubt: null,
  key: null,
  pending: null,
};
const isNothing = (written: Written) => JSON.stringify(written) === JSON.stringify(NOTHING);

/** `randomUUID` is offered only on a secure origin. */
const newKey = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
    byte.toString(16).padStart(2, '0'),
  ).join('');

const isText = (value: unknown): value is string => typeof value === 'string';
const isTexts = (value: unknown) => Array.isArray(value) && value.every(isText);

/** A doubt as it was kept. */
function doubtOf(value: unknown): Doubt {
  // COMPAT(remove-after=2027-01-31): a page of before 2026-12-30 kept a yes or a no, and sent no
  // keys. A draft lasts as long as its tab. `unsure` goes too.
  if (value === true) return 'unsure';
  return value === 'repeatable' || value === 'unsure' || value === 'gone' ? value : null;
}

/** What was kept, unless another release wrote it in another shape. */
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
    // An attempt whose answer nobody waited for.
    doubt: doubtOf(kept.pending) ?? doubtOf(kept.doubt),
    key: isText(kept.key) ? kept.key : null,
    pending: null,
  };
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
    // An attempt keeps itself, and may have succeeded, which forgets the draft, by now.
    if (!restored || written.pending) return;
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
    /**
     * As a request to send goes out, for the page may be left, or closed, before its answer: the
     * key to send with, and the doubt that is left without an answer.
     */
    attempt: (): { key: string; ifUnanswered: Doubt } => {
      const key = written.key ?? newKey();
      const ifUnanswered = written.doubt === 'unsure' ? 'unsure' : 'repeatable';
      const next = { ...written, key, pending: ifUnanswered } as const;
      setWritten(next);
      keepAnnouncementDraft(account, next);
      return { key, ifUnanswered };
    },
    /** Once that request has ended without success. */
    settle: (outcome: { doubt: Doubt; key?: null }) => {
      setWritten((previous) => ({ ...previous, ...outcome, pending: null }));
      // Also for a form that has been left meanwhile.
      const kept = keptOf(account);
      if (kept) keepAnnouncementDraft(account, { ...kept, ...outcome });
    },
    /** Once it is sent. The form still shows it, unchanged, until its page has gone. */
    forget: useCallback(() => clearAnnouncementDraft(account), [account]),
    startOver: useCallback(() => setWritten(NOTHING), []),
  };
}
