import { useEffect, useRef, type MouseEvent, type PointerEvent } from 'react';
import { useAgentReads } from '../AgentReadProvider';
import { openTask } from '../taskOpening';
import type { SidebarConversation } from './useConversationList';

/**
 * How long a mouse rests on a row before its conversation is read ahead: long
 * enough that sweeping the pointer across the list reads nothing.
 */
export const ROW_PREFETCH_MS = 150;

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
 * What a sidebar row does toward opening its conversation before the page
 * does. A mouse resting on the row reads the conversation ahead
 * (`AgentReadScope.prefetch`, which skips one read moments ago); a touch has
 * no hover to rest, so it reads on the tap. A click that opens the row starts
 * those reads beside the route's own request and shows the task's title at
 * once (`openTask`), in place of the conversation it leaves.
 */
export function useRowOpening(row: SidebarConversation, current: boolean) {
  const reads = useAgentReads();
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const { job } = row;
  return {
    onPointerEnter(event: PointerEvent<HTMLElement>) {
      if (event.pointerType !== 'mouse' || current) return;
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => reads.prefetch(job.id), ROW_PREFETCH_MS);
    },
    onPointerLeave() {
      window.clearTimeout(timer.current);
    },
    /** For the row's click, once it is known to be a click rather than a long press. */
    open(event: MouseEvent<HTMLElement>) {
      window.clearTimeout(timer.current);
      if (!opensHere(event) || window.location.pathname === `/${job.id}`) return;
      reads.prefetch(job.id, { opening: true });
      openTask({ jobId: job.id, title: job.title, repo: job.repo });
    },
  };
}
