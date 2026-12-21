import { useEffect, useState } from 'react';
import { useTaskOpening, type TaskOpening } from '../taskOpening';
import type { SidebarConversation } from './useConversationList';

type Rows = ReadonlyMap<string, SidebarConversation>;

/** The latest opening, as of the last address the sidebar saw. */
interface Followed {
  seq: number;
  jobId: string;
  /** The address the opening waits to leave. */
  from: string;
  /** Whether the address has reached the opened task or gone somewhere else. */
  done: boolean;
  /** Tasks clicked earlier whose pages had not arrived when this one was. */
  earlier: readonly string[];
}

function holds(rows: Rows, key: string | null, jobId: string): boolean {
  return key !== null && (rows.get(key)?.jobIds.includes(jobId) ?? false);
}

/**
 * Where `opening` stands at `pathname`. An address that is the page of a task
 * clicked earlier is that click's navigation arriving late: the latest click
 * still decides, and waits to leave that address instead.
 */
function follow(
  last: Followed | null,
  opening: TaskOpening,
  pathname: string,
  shown: string | null,
  rows: Rows,
): Followed {
  let now = last;
  if (now?.seq !== opening.seq) {
    const earlier = last && !last.done ? [...last.earlier, last.jobId] : [];
    now = { seq: opening.seq, jobId: opening.jobId, from: pathname, done: false, earlier };
  }
  if (now.done || pathname === now.from) return now;
  const late =
    !holds(rows, shown, now.jobId) && now.earlier.some((jobId) => holds(rows, shown, jobId));
  return late ? { ...now, from: pathname } : { ...now, done: true };
}

/**
 * The key of the row the sidebar marks as open. From a click on a row until
 * the address changes, that is the row being opened (`taskOpening.ts`), not
 * `shown`, the row of the page still on screen: the route's request takes a
 * moment, and the row the reader left stayed marked meanwhile. Once the
 * address has reached the opened task or gone somewhere else, even back to
 * where it was, the address decides again. After a second click before the
 * first page has arrived, that page arriving late does not count, and the
 * second row stays marked. An opening that began before the sidebar mounted is
 * one it cannot follow, and may never settle, so the address decides then too.
 *
 * A render only reads what the last committed one recorded, and an effect
 * records what it saw, so a render React discards changes nothing.
 */
export function useActiveRowKey(shown: string | null, pathname: string, rows: Rows): string | null {
  const opening = useTaskOpening();
  const [before] = useState(() => opening?.seq ?? 0);
  const [last, setLast] = useState<Followed | null>(null);
  const followed =
    opening && opening.seq > before ? follow(last, opening, pathname, shown, rows) : null;
  useEffect(() => {
    if (followed !== last) setLast(followed);
  }, [followed, last]);
  if (!followed || followed.done) return shown;
  for (const row of rows.values()) if (row.jobIds.includes(followed.jobId)) return row.key;
  return shown;
}
