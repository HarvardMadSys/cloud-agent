import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { isActiveConversationState } from '../conversationJob';
import { runWaitsForSignIn } from '../runState';
import { rowStatus, type ForksStatus, type ForksUnread } from './ConversationStatusIcon';
import type { ShownRun } from '../shownRun';
import type { TreeRow } from './sidebarTree';
import type { SidebarConversation } from './useConversationList';
import { useSessionReview } from './useSessionReview';

interface OwnRun {
  job: ShownRun;
  /** The run waits for an answer to a question. */
  review?: boolean;
}

/**
 * What a fork that the row's fold hides has to read: a failure, or else a result. The open one is
 * being read, and one that was stopped or waits for a sign-in has no result, as on its own row.
 */
export function hiddenUnread(
  tree: TreeRow | undefined,
  activeKey: string | null,
  isUnread: (row: SidebarConversation) => boolean,
): ForksUnread | undefined {
  const ended = (tree?.hidden ?? [])
    .filter((fork) => fork.key !== activeKey && isUnread(fork))
    .map((fork) => rowStatus(fork.job));
  if (ended.includes('failed')) return 'failed';
  return ended.includes('done') ? 'unread' : undefined;
}

/**
 * Which of the running `rows` wait for an answer. `reads` draws nothing and has to be rendered: it
 * follows their questions.
 */
export function useReviews(rows: SidebarConversation[]) {
  const [waiting, setWaiting] = useState<ReadonlySet<string>>(new Set());
  const report = useCallback((key: string, waits: boolean) => {
    setWaiting((old) => {
      if (old.has(key) === waits) return old;
      const next = new Set(old);
      if (waits) next.add(key);
      else next.delete(key);
      return next;
    });
  }, []);
  const reads: ReactNode = rows.map((row) => (
    <ReviewWatch key={row.key} row={row} onChange={report} />
  ));
  return { waiting, reads };
}

/**
 * What the forks a row hides are at work on, for the row's mark and its words: one that waits for
 * an answer before one that waits for a sign-in, then one that runs, which gives way to the row's
 * own wait, and last one that is queued, which gives way to the row's own run. `reads` draws
 * nothing and has to be rendered: it follows the forks' questions.
 */
export function useHiddenForks(
  tree: TreeRow | undefined,
  own: OwnRun,
): { forks: ForksStatus | undefined; reads: ReactNode } {
  const hidden = tree?.hidden ?? [];
  const active = hidden.filter((fork) => isActiveConversationState(fork.job.conversationState));
  const { waiting, reads } = useReviews(active);
  const signIn = hidden.some((fork) => rowStatus(fork.job) === 'signIn');
  return {
    forks: forksStatus(active, waiting, signIn, own),
    reads,
  };
}

function forksStatus(
  active: SidebarConversation[],
  waiting: ReadonlySet<string>,
  signIn: boolean,
  own: OwnRun,
): ForksStatus | undefined {
  if (active.some((fork) => waiting.has(fork.key))) return 'review';
  if (signIn) return 'signIn';
  if (!active.length || own.review || runWaitsForSignIn(own.job)) return undefined;
  if (active.some((fork) => fork.job.conversationState === 'running')) return 'running';
  return isActiveConversationState(own.job.conversationState) ? undefined : 'queued';
}

/**
 * Follows whether one task waits for an answer, and draws nothing. Each has its own component, kept
 * by the task's key, so its read goes on when the tasks change order.
 */
function ReviewWatch({
  row,
  onChange,
}: {
  row: SidebarConversation;
  onChange: (key: string, waits: boolean) => void;
}) {
  const waits = useSessionReview(row.job);
  const { key } = row;
  useEffect(() => {
    onChange(key, waits);
    return () => onChange(key, false);
  }, [key, waits, onChange]);
  return null;
}
