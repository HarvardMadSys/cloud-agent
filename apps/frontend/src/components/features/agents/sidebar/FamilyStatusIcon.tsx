import { useCallback, useEffect, useState, type ComponentProps } from 'react';
import { isActiveConversationState } from '../conversationJob';
import { runWaitsForSignIn } from '../runState';
import { ConversationStatusIcon } from './ConversationStatusIcon';
import type { TreeRow } from './sidebarTree';
import type { SidebarConversation } from './useConversationList';
import { useSessionReview } from './useSessionReview';

type OwnStatus = Omit<ComponentProps<typeof ConversationStatusIcon>, 'forks'>;

/** Whether a fork that the row's fold hides has a result to read. The open one is being read. */
export function hiddenUnread(
  tree: TreeRow | undefined,
  activeKey: string | null,
  isUnread: (row: SidebarConversation) => boolean,
): boolean {
  return (tree?.hidden ?? []).some((fork) => fork.key !== activeKey && isUnread(fork));
}

/**
 * A row's status mark. While the row hides forks that are at work, it shows theirs: one that waits
 * for an answer before one that waits for a sign-in, then one that runs, which gives way to the
 * row's own wait for a sign-in, and last one that is queued, which gives way to the row's own run.
 */
export function FamilyStatusIcon({ tree, ...own }: OwnStatus & { tree: TreeRow | undefined }) {
  const active = (tree?.hidden ?? []).filter((fork) =>
    isActiveConversationState(fork.job.conversationState),
  );
  if (!active.length) return <ConversationStatusIcon {...own} />;
  return <ActiveForksStatus active={active} own={own} />;
}

function ActiveForksStatus({ active, own }: { active: SidebarConversation[]; own: OwnStatus }) {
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
  return (
    <>
      {active.map((fork) => (
        <ForkReview key={fork.key} fork={fork} onChange={report} />
      ))}
      <ConversationStatusIcon {...own} forks={forksStatus(active, waiting, own)} />
    </>
  );
}

function forksStatus(
  active: SidebarConversation[],
  waiting: ReadonlySet<string>,
  own: OwnStatus,
): ComponentProps<typeof ConversationStatusIcon>['forks'] {
  if (active.some((fork) => waiting.has(fork.key))) return 'review';
  if (active.some((fork) => runWaitsForSignIn(fork.job))) return 'signIn';
  if (runWaitsForSignIn(own.job)) return undefined;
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
