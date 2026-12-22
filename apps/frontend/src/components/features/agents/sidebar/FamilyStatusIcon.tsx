import type { ComponentProps } from 'react';
import { isActiveConversationState } from '../conversationJob';
import { ConversationStatusIcon } from './ConversationStatusIcon';
import type { TreeRow } from './sidebarTree';
import type { SidebarConversation } from './useConversationList';
import { useSessionReview } from './useSessionReview';

type OwnStatus = Omit<ComponentProps<typeof ConversationStatusIcon>, 'forks'>;

/**
 * A row's status mark. While the row hides forks that are at work, it shows theirs: one that waits
 * for an answer before one that runs, and one that runs before one that is queued, which gives way
 * to the row's own run.
 */
export function FamilyStatusIcon({ tree, ...own }: OwnStatus & { tree: TreeRow | undefined }) {
  const active = (tree?.hidden ?? []).filter((fork) =>
    isActiveConversationState(fork.job.conversationState),
  );
  if (!active.length) return <ConversationStatusIcon {...own} />;
  return <ActiveForksStatus key={active[0].key} active={active} at={0} own={own} />;
}

/** Asks one fork after another whether it waits, each in its own component for its own read. */
function ActiveForksStatus({
  active,
  at,
  own,
}: {
  active: SidebarConversation[];
  at: number;
  own: OwnStatus;
}) {
  const waits = useSessionReview(active[at].job);
  const next = active[at + 1];
  if (waits) return <ConversationStatusIcon {...own} forks="review" />;
  if (next) return <ActiveForksStatus key={next.key} active={active} at={at + 1} own={own} />;
  if (active.some((fork) => fork.job.conversationState === 'running'))
    return <ConversationStatusIcon {...own} forks="running" />;
  const ownActive = isActiveConversationState(own.job.conversationState);
  return <ConversationStatusIcon {...own} forks={ownActive ? undefined : 'queued'} />;
}
