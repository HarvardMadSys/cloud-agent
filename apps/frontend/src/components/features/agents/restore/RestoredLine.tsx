'use client';

import { useEffect, useRef } from 'react';

import { useT } from '@/components/providers';
import { RetryNotice } from '@/components/ui/RetryNotice';
import type { FileRestoreApi } from '@/lib/api/agents/fileRestores';
import '@/lib/i18n/dictionaries/restoreDialog';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { RestoreKind, RestoreRequest } from './restoredFiles';
import { repeatableRestore, restoreKinds, undoableRestore } from './reversals';
import type { FileRestores } from './useFileRestores';

function words(restore: FileRestoreApi, kind: RestoreKind, page: FileRestores): TranslationKey {
  if (!restore.finished_at || restore.unknown) return 'restore.unanswered';
  if (kind === 'undo') {
    return restore.complete ? 'restore.undone' : 'restore.partlyUndone';
  }
  if (!restore.complete) return 'restore.partly';
  return restore.thread_id === page.threadId ? 'restore.done' : 'restore.doneElsewhere';
}

/** What the restore's line offers: to send it again, or to reverse it. */
function request(
  restore: FileRestoreApi,
  kind: RestoreKind,
  page: FileRestores,
): RestoreRequest | null {
  const { id, reverses, turn_no: turn } = restore;
  if (repeatableRestore(page.rows, page.restores) === id) {
    return { kind, id, jobId: reverses ? page.jobId : restore.job_id, turn, reverses, sent: true };
  }
  if (undoableRestore(page.restores) !== id) return null;
  return {
    kind: kind === 'undo' ? 'again' : 'undo',
    id: crypto.randomUUID(),
    jobId: page.jobId,
    turn,
    reverses: id,
  };
}

/** One restore in the conversation, and the button that reverses it or sends it again. */
export function RestoredLine({ restore, page }: { restore: FileRestoreApi; page: FileRestores }) {
  const t = useT();
  const line = useRef<HTMLDivElement>(null);
  const { restores, justDone } = page;
  const kind = restoreKinds(restores).get(restore.id) ?? 'restore';
  const undoable = undoableRestore(restores) === restore.id;
  useEffect(() => {
    if (!undoable || !justDone.current) return;
    justDone.current = false;
    // The button that was pressed is gone, and focus with it.
    if (document.activeElement === document.body) line.current?.querySelector('button')?.focus();
  }, [undoable, justDone]);
  const asks = page.blocked === null ? request(restore, kind, page) : null;
  const label = asks?.sent
    ? 'common.retry'
    : asks?.kind === 'again'
      ? 'restore.again'
      : 'restore.putBack';
  return (
    <div ref={line} className="my-3">
      <RetryNotice
        layout="inline"
        tone="quiet"
        className="text-xs"
        message={`${t(words(restore, kind, page), { turn: restore.turn_no })}.`}
        {...(asks ? { label: t(label), onRetry: () => page.ask(asks) } : null)}
      />
    </div>
  );
}
