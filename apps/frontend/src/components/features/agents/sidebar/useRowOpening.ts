import { useRouter } from 'next/navigation';
import { useEffect, useRef, type MouseEvent, type PointerEvent } from 'react';
import { useAgentReads } from '../AgentReadProvider';
import { onTaskPage, showTask } from '../conversation/turnAddress';
import { returnToPage } from '../sectionOpening';
import { openTask } from '../taskOpening';
import type { SidebarConversation } from './useConversationList';

/** How long a mouse, or the keyboard's focus, rests on a row before its task is read ahead. */
export const ROW_PREFETCH_MS = 150;
/** How long a finger does: it is down for less than that in a tap, and a scroll moves by then. */
export const ROW_TOUCH_PREFETCH_MS = 50;

/** A click the link follows in this tab: the primary button, no modifier. */
function opensHere(event: MouseEvent<HTMLElement>): boolean {
  return (
    !event.defaultPrevented &&
    event.button === 0 &&
    !event.metaKey &&
    !event.ctrlKey &&
    !event.shiftKey &&
    !event.altKey
  );
}

/**
 * What a sidebar row does toward opening its task before the page does: read it ahead once the
 * reader rests on the row, and on the click start the reads and show the title at once.
 *
 * On the task page the address then moves in place. From any other page the link navigates, and
 * the route is asked for ahead with the task.
 */
export function useRowOpening(row: SidebarConversation, current: boolean) {
  const reads = useAgentReads();
  const router = useRouter();
  const timer = useRef<number | undefined>(undefined);
  /** The rest on this row that read its task ahead, or null. */
  const rest = useRef<AbortController | null>(null);
  const { job } = row;

  const leave = () => {
    window.clearTimeout(timer.current);
    rest.current?.abort();
    rest.current = null;
  };
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const readAhead = () => {
    window.clearTimeout(timer.current);
    if (current || rest.current) return;
    rest.current = new AbortController();
    reads.prefetch(job.id, { signal: rest.current.signal });
    if (!onTaskPage()) router.prefetch(`/${job.id}`);
  };
  const readAheadIn = (ms: number) => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(readAhead, ms);
  };

  return {
    /** For the row's link. */
    handlers: {
      onPointerEnter(event: PointerEvent<HTMLElement>) {
        if (event.pointerType === 'mouse') readAheadIn(ROW_PREFETCH_MS);
      },
      onPointerLeave: leave,
      onFocus: () => readAheadIn(ROW_PREFETCH_MS),
      onBlur: leave,
      onMouseDown(event: MouseEvent<HTMLElement>) {
        if (opensHere(event)) readAhead();
      },
      onTouchStart: () => readAheadIn(ROW_TOUCH_PREFETCH_MS),
      onTouchMove: leave,
      onTouchCancel: leave,
    },
    /** For the row's click, once it is known to be a click rather than a long press. */
    open(event: MouseEvent<HTMLElement>) {
      window.clearTimeout(timer.current);
      if (!opensHere(event)) return;
      returnToPage(`/${job.id}`);
      if (window.location.pathname !== `/${job.id}`) {
        const shown = reads.shownTasks.get(job.id) !== undefined;
        reads.prefetch(job.id, { opening: true });
        openTask({ jobId: job.id, title: job.title, repo: job.repo, shown });
      }
      if (!onTaskPage()) return;
      event.preventDefault();
      showTask(job.id);
    },
  };
}
