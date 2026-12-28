import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { isActiveConversationState } from '../conversationJob';
import { runWaitsForSignIn } from '../runState';
import type { ForksStatus, ForksUnread } from './ConversationStatusIcon';
import type { ShownRun } from '../shownRun';
import type { TreeRow } from './sidebarTree';
import type { SidebarConversation } from './useConversationList';
import { useSessionReview } from './useSessionReview';

interface OwnRun {
  job: ShownRun;
  /** The run waits for an answer to a question. */
  review?: boolean;
}

/** The result to read of a fork that the row's fold hides. The open one is being read. */
export function hiddenUnread(
  tree: TreeRow | undefined,
  activeKey: string | null,
  isUnread: (row: SidebarConversation) => boolean,
): ForksUnread | undefined {
  const unread = (tree?.hidden ?? []).filter((fork) => fork.key !== activeKey && isUnread(fork));
  if (unread.some((fork) => fork.job.conversationState === 'failed')) return 'failed';
  return unread.length ? 'unread' : undefined;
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
  const active = (tree?.hidden ?? []).filter((fork) =>
    isActiveConversationState(fork.job.conversationState),
  );
  if (!active.length) return { forks: undefined, reads: null };
  return {
    forks: forksStatus(active, waiting, own),
    reads: active.map((fork) => <ForkReview key={fork.key} fork={fork} onChange={report} />),
  };
}

function forksStatus(
  active: SidebarConversation[],
  waiting: ReadonlySet<string>,
  own: OwnRun,
): ForksStatus | undefined {
  if (active.some((fork) => waiting.has(fork.key))) return 'review';
  if (active.some((fork) => runWaitsForSignIn(fork.job))) return 'signIn';
  if (own.review || runWaitsForSignIn(own.job)) return undefined;
  if (active.some((fork) => fork.job.conversationState === 'running')) return 'running';
  return isActiveConversationState(own.job.conversationState) ? undefined : 'queued';
}

/**
 * Follows whether one fork waits for an answer, and draws nothing. Each has its own component, kept
 * by the fork's key, so its read goes on when the forks change order.
 */
function ForkReview({
  fork,
  onChange,
}: {
  fork: SidebarConversation;
  onChange: (key: string, waits: boolean) => void;
}) {
  const waits = useSessionReview(fork.job);
  const { key } = fork;
  useEffect(() => {
    onChange(key, waits);
    return () => onChange(key, false);
  }, [key, waits, onChange]);
  return null;
}
