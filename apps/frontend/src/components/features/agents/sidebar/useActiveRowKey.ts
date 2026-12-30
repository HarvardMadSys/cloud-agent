import { useEffect, useRef, useState, type MutableRefObject } from 'react';
import { useSectionOpening } from '../sectionOpening';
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
 * Where `opening` stands at `pathname`. An address that is the page of a task clicked earlier is
 * that click's navigation arriving late: the latest click still decides.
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
 * The key of the row the sidebar marks as open. From a click on a row until the address changes,
 * that is the row being opened, not `shown`, the row of the page still on screen. An opening that
 * began before the sidebar mounted may never settle, so the address decides then. From a click on
 * Archived, no row is open. State is set in an effect, so a render React discards changes nothing.
 */
export function useActiveRowKey(shown: string | null, pathname: string, rows: Rows): string | null {
  const opening = useTaskOpening();
  const section = useSectionOpening();
  const [before] = useState(() => opening?.seq ?? 0);
  const [last, setLast] = useState<Followed | null>(null);
  const followed =
    opening && opening.seq > before ? follow(last, opening, pathname, shown, rows) : null;
  useEffect(() => {
    if (followed !== last) setLast(followed);
  }, [followed, last]);
  if (section) return null;
  if (!followed || followed.done) return shown;
  for (const row of rows.values()) if (row.jobIds.includes(followed.jobId)) return row.key;
  return shown;
}

/** The address the reader is at and the key of the task open there, or null. */
export type OpenTask = MutableRefObject<{ route: string; key: string | null }>;

/**
 * The task open now, for an answer that comes long after the render that asked. An archive or a
 * deletion is announced before it is answered, which takes the task's row, and so `activeKey`,
 * while its page is still on screen: the last key stands until the reader goes somewhere else.
 */
export function useOpenTask(activeKey: string | null, route: string, active: boolean): OpenTask {
  const section = useSectionOpening();
  // Behind a settings page the list keeps the row it had, which is not open.
  const elsewhere = !active || section !== null;
  const key = elsewhere ? null : activeKey;
  const open = useRef({ route, key });
  if (key !== null || elsewhere || open.current.route !== route) open.current = { route, key };
  return open;
}

/** What `markedRow` answers for Archived, which is not a task's key. */
export const ARCHIVED_ROW = '/archived';

/**
 * The row that has the bar: the open task's, or Archived where no task is open. A click on a task
 * takes it from Archived before the address changes.
 */
export function markedRow(activeKey: string | null, sectionPath: string | null): string | null {
  return activeKey ?? (sectionPath === ARCHIVED_ROW ? ARCHIVED_ROW : null);
}
