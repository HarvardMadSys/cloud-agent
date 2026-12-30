import { useRouter } from 'next/navigation';
import { useEffect, useRef, type MouseEvent, type PointerEvent } from 'react';
import { useAgentReads } from '../AgentReadProvider';
import { onTaskPage } from '@/components/features/agents/turnAddress';
import { opensHere, useTaskMove } from '../taskMove';
import type { SidebarConversation } from './useConversationList';

/** How long a mouse, or the keyboard's focus, rests on a row before its task is read ahead. */
export const ROW_PREFETCH_MS = 150;
/** How long a finger does: it is down for less than that in a tap, and a scroll moves by then. */
export const ROW_TOUCH_PREFETCH_MS = 50;

/**
 * What a sidebar row does toward opening its task before the page does: read it ahead once the
 * reader rests on the row, and on the click start the move (`useTaskMove`). From a page that is
 * not a task's the link then navigates, so the route is asked for ahead with the task.
 *
 * The first page of what was done, up to 1,000 steps, is read ahead only for a mouse, resting or
 * pressed. Focus stops at every row on its way down the list, and a finger rests before it scrolls.
 */
export function useRowOpening(row: SidebarConversation, current: boolean) {
  const reads = useAgentReads();
  const router = useRouter();
  const timer = useRef<number | undefined>(undefined);
  const move = useTaskMove();
  /** The rest on this row that read its task ahead, or null. */
  const rest = useRef<{ controller: AbortController; steps: boolean } | null>(null);
  const { job } = row;

  const leave = () => {
    window.clearTimeout(timer.current);
    rest.current?.controller.abort();
    rest.current = null;
  };
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const readAhead = (steps: boolean) => {
    window.clearTimeout(timer.current);
    const earlier = rest.current;
    if (current || earlier?.steps || (earlier && !steps)) return;
    const controller = earlier?.controller ?? new AbortController();
    rest.current = { controller, steps };
    reads.prefetch(job.id, { steps, signal: controller.signal });
    if (!earlier && !onTaskPage()) router.prefetch(`/${job.id}`);
  };
  const readAheadIn = (ms: number, steps: boolean) => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => readAhead(steps), ms);
  };

  return {
    /** For the row's link. */
    handlers: {
      onPointerEnter(event: PointerEvent<HTMLElement>) {
        if (event.pointerType === 'mouse') readAheadIn(ROW_PREFETCH_MS, true);
      },
      onPointerLeave: leave,
      onFocus: () => readAheadIn(ROW_PREFETCH_MS, false),
      onBlur: leave,
      onMouseDown(event: MouseEvent<HTMLElement>) {
        if (opensHere(event)) readAhead(true);
      },
      onTouchStart: () => readAheadIn(ROW_TOUCH_PREFETCH_MS, false),
      onTouchMove: leave,
      onTouchCancel: leave,
    },
    /** For the row's click, once it is known to be a click rather than a long press. */
    open(event: MouseEvent<HTMLElement>) {
      window.clearTimeout(timer.current);
      const to = { jobId: job.id, threadId: row.key, title: job.title, repo: job.repo };
      if (opensHere(event) && move(to)) event.preventDefault();
    },
  };
}
