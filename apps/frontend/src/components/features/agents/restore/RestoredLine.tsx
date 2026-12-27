'use client';

import { useEffect, useRef } from 'react';

import { useT } from '@/components/providers';
import { RetryNotice } from '@/components/ui/RetryNotice';
import type { FileRestoreApi } from '@/lib/api/agents/fileRestores';
import '@/lib/i18n/dictionaries/restoreDialog';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { RestoreRequest } from './restoredFiles';
import type { FileRestores } from './useFileRestores';

function words(restore: FileRestoreApi, page: FileRestores): TranslationKey {
  if (!restore.finished_at) return 'restore.unanswered';
  if (page.kinds.get(restore.id) === 'undo') {
    return restore.complete ? 'restore.undone' : 'restore.partlyUndone';
  }
  if (!restore.complete) return 'restore.partly';
  return restore.thread_id === page.threadId ? 'restore.done' : 'restore.doneElsewhere';
}

/** What the restore's line offers: to send it again, or to reverse it. */
function request(restore: FileRestoreApi, page: FileRestores): RestoreRequest | null {
  const { id, reverses, turn_no: turn } = restore;
  const kind = page.kinds.get(id) ?? 'restore';
  if (page.repeatable === id) {
    return { kind, id, jobId: reverses ? page.jobId : restore.job_id, turn, reverses, sent: true };
  }
  if (page.undoable !== id) return null;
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
  const { undoable, justDone } = page;
  useEffect(() => {
    if (undoable !== restore.id || !justDone.current) return;
    justDone.current = false;
    // The button that was pressed is gone, and focus with it.
    if (document.activeElement === document.body) line.current?.querySelector('button')?.focus();
  }, [undoable, justDone, restore.id]);
  const asks = page.blocked === null ? request(restore, page) : null;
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
        message={`${t(words(restore, page), { turn: restore.turn_no })}.`}
        {...(asks ? { label: t(label), onRetry: () => page.ask(asks) } : null)}
      />
    </div>
  );
}
