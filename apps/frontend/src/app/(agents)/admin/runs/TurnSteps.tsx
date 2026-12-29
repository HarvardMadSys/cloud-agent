import Link from 'next/link';

import { BackIcon, ForwardIcon } from '@/components/ui/icons';
import type { AdminRunFilters } from '@/lib/api/adminRuns';
import { conversationQuery, type AdminConversationDetail } from '@/lib/api/adminConversations';

import { useAdminView } from '../adminKept';
import { session } from '../reads/activity';
import { useAdminRead } from '../useAdminRead';

/** The most turns the server gives at once. */
const MOST = 200;

/**
 * The turns on either side, and which one of how many this is. Turns come newest first. Null where
 * the answer does not tell: of the last one in it, when the task has earlier ones.
 */
function around({ conversation, turns, next_cursor }: AdminConversationDetail, jobId: string) {
  const at = turns.findIndex((turn) => turn.id === jobId);
  if (at < 0 || (next_cursor && at === turns.length - 1)) return null;
  const total = conversation.turn_count;
  return { place: total - at, total, previous: turns[at + 1]?.id, next: turns[at - 1]?.id };
}

function Step({ label, id, context }: { label: string; id: string | undefined; context: string }) {
  const Icon = label === 'Previous turn' ? BackIcon : ForwardIcon;
  const icon = <Icon size={16} aria-hidden />;
  return id ? (
    <Link
      href={`/admin/runs/${encodeURIComponent(id)}${context}`}
      aria-label={label}
      title={label}
      className="ui-icon-button ui-button-ghost"
    >
      {icon}
    </Link>
  ) : (
    <span aria-hidden className="ui-icon-button pointer-events-none opacity-40">
      {icon}
    </span>
  );
}

/**
 * `3 of 6`, with the way to the turn before and after. It reads the task as the task's page does,
 * whose answer is there when one comes from it. Of a task with more than 200 turns, an earlier one
 * goes without.
 */
export function TurnSteps({
  threadId,
  jobId,
  filters,
  refreshKey,
  onDenied,
}: {
  threadId: string;
  jobId: string;
  filters: AdminRunFilters;
  refreshKey: number;
  onDenied: () => void;
}) {
  const { data } = useAdminRead(useAdminView(session, threadId, filters), refreshKey, onDenied);
  const near = data && around(data, jobId);
  const far = Boolean(data?.next_cursor) && !near;
  const { data: more } = useAdminRead(
    useAdminView(session, threadId, { ...filters, limit: MOST }),
    refreshKey,
    onDenied,
    far,
  );
  // The answer with more turns may be from another turn's page, and older than the first one.
  const found = far ? more && around(more, jobId) : near;
  if (!found || found.total < 2) return null;
  const context = conversationQuery(filters);
  return (
    <nav aria-label="Turns of this task" className="flex items-center gap-1">
      <span className="px-1 text-[13px] tabular-nums text-muted">
        {found.place} of {found.total}
      </span>
      <Step label="Previous turn" id={found.previous} context={context} />
      <Step label="Next turn" id={found.next} context={context} />
    </nav>
  );
}
