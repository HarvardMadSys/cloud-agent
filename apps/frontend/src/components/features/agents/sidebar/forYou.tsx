import { useEffect, useSyncExternalStore } from 'react';
import { isActiveConversationState } from '../conversationJob';
import { rowStatus } from './ConversationStatusIcon';
import { useReviews } from './hiddenForks';
import type { SidebarConversation } from './useConversationList';

/** The most rows "For you" has; the others keep their marks where they are. */
const MOST_ROWS = 5;

/** In the order they are listed in. */
const NEEDS = ['waits', 'failed', 'unread'] as const;
type Need = (typeof NEEDS)[number];

function needOf(
  row: SidebarConversation,
  waiting: ReadonlySet<string>,
  isUnread: (row: SidebarConversation) => boolean,
): Need | null {
  const status = rowStatus(row.job);
  if (status === 'signIn' || waiting.has(row.key)) return 'waits';
  if (isActiveConversationState(row.job.conversationState) || !isUnread(row)) return null;
  // Its owner stopped it, so there is no result to read.
  if (status === 'stopped') return null;
  return status === 'failed' ? 'failed' : 'unread';
}

/** How many tasks have something for the reader, and whether one of them waits for an answer. */
interface TasksForYou {
  count: number;
  waits: boolean;
}

const NONE: TasksForYou = { count: 0, waits: false };
let now = NONE;
const listeners = new Set<() => void>();

function tell(next: TasksForYou) {
  if (next.count === now.count && next.waits === now.waits) return;
  now = next;
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** What the button that opens a phone's task list says before it is opened. */
export function useTasksForYou(): TasksForYou {
  return useSyncExternalStore(
    subscribe,
    () => now,
    () => NONE,
  );
}

/**
 * The tasks that wait for the reader, failed, or have a result they have not read, in that order;
 * not the open one, which they are looking at. Pinned ones are counted but stay in their section.
 * `reads` draws nothing and has to be rendered, while the list is closed too (`useReviews`).
 */
export function useForYou(
  on: boolean,
  rows: SidebarConversation[],
  activeKey: string | null,
  isUnread: (row: SidebarConversation) => boolean,
) {
  const others = on ? rows.filter((row) => row.key !== activeKey) : [];
  const { waiting, reads } = useReviews(
    others.filter((row) => isActiveConversationState(row.job.conversationState)),
  );
  const found = others.flatMap((row) => {
    const need = needOf(row, waiting, isUnread);
    return need ? [{ row, need }] : [];
  });
  const count = found.length;
  const waits = found.some(({ need }) => need === 'waits');
  useEffect(() => tell({ count, waits }), [count, waits]);
  useEffect(() => () => tell(NONE), []);
  const listed = NEEDS.flatMap((need) => found.filter((item) => item.need === need))
    .map(({ row }) => row)
    .filter((row) => !row.job.pinnedAt)
    .slice(0, MOST_ROWS);
  return { rows: listed, reads };
}

/**
 * The rows of a list under "For you". Each task is once in the two, except one whose forks are in
 * the list: they stay together there, with its fold.
 */
export function withoutForYou(rows: SidebarConversation[], forYou: SidebarConversation[]) {
  const others = rows.filter((row) => !forYou.includes(row));
  const forkedFrom = new Set(others.map((row) => row.forkedFrom));
  return rows.filter((row) => !forYou.includes(row) || forkedFrom.has(row.key));
}
