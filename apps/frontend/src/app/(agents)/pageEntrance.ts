'use client';

import { useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { usePathname, useSelectedLayoutSegments } from 'next/navigation';
import { conversationAt } from '@/components/features/agents/conversation/turnAddress';
import { isTaskRoute } from '@/components/features/agents/taskAddress';
import { useSectionOpening, useTaskInSection } from '@/components/features/agents/sectionOpening';
import { useTaskAhead, useTaskOpening } from '@/components/features/agents/taskOpening';
import { motionAllowed, UI_DURATION_ENTER_MS, UI_EASE } from '@/lib/motion';

// The new page is drawn at once, half opaque, so no frame is blank. It starts 4px high, not low:
// moved down, it would reach past its end and make a classic scrollbar come and go.

export const PAGE_ENTRANCE: Keyframe[] = [
  { opacity: 0.5, transform: 'translateY(-4px)' },
  { opacity: 1, transform: 'none' },
];

const PAGE_ENTRANCE_TIMING: KeyframeAnimationOptions = {
  duration: UI_DURATION_ENTER_MS,
  easing: UI_EASE,
  fill: 'none',
};

/**
 * A layer inside the page is `position: fixed`, which a moving page would hold in its own frame,
 * so one that opens during the entrance ends it at once.
 */
const OVERLAY = '[aria-modal="true"]';

/**
 * The section of the route, whose own tabs are one page here, or null for a task. Each settings
 * page is a page of its own: their list is in the sidebar.
 */
function sectionIdentity(segments: string[]): string | null {
  const [section = ''] = segments;
  if (section === 'settings') return segments.slice(0, 2).join('/');
  return isTaskRoute(segments) ? null : section;
}

/**
 * The section or the task the workspace draws. A section, and a task opened from a task's page, is
 * drawn at the click, before its route answers or the address moves (`sectionOpening.ts`,
 * `taskOpening.ts`), so the page changes then and not when it has. A task the page can show at once
 * changes it with the address. The next turn of a task is the same page.
 */
export function usePageIdentity(): string {
  const segments = useSelectedLayoutSegments();
  const pathname = usePathname();
  const opened = useSectionOpening();
  const replacement = useTaskInSection();
  const opening = useTaskOpening();
  // From the address, which moves between tasks while the segment stays (`turnAddress.ts`).
  const task = isTaskRoute(segments) ? conversationAt(pathname.split('/')[1]) : undefined;
  const place = task ?? segments.join('/');
  // The opening that was current when the page arrived here: a later one is new.
  const [arrival, setArrival] = useState({ place, seq: opening?.seq ?? 0 });
  if (arrival.place !== place) setArrival({ place, seq: opening?.seq ?? 0 });
  const ahead = useTaskAhead(pathname, task !== undefined);
  if (replacement !== null) return `task:${conversationAt(replacement)}`;
  if (ahead && !opened) return `task:${conversationAt(ahead.jobId)}`;
  const section = sectionIdentity(opened ? opened.split('/').slice(1) : segments);
  if (section !== null) return section;
  const drawn = opening && !opening.shown && opening.seq > arrival.seq;
  return `task:${drawn ? conversationAt(opening.jobId) : task}`;
}

/**
 * Fade in each new page but the first, unless the reader asked for reduced motion or the page is
 * `moving` as a whole.
 */
export function usePageEntrance<T extends HTMLElement>(moving = false): RefObject<T> {
  const workspace = useRef<T>(null);
  const page = usePageIdentity();
  const shown = useRef(page);
  const still = useRef(true);
  still.current = !moving;
  useLayoutEffect(() => {
    if (shown.current === page) return;
    shown.current = page;
    const element = workspace.current;
    if (!element || !still.current || !motionAllowed(element)) return;
    return enter(element);
  }, [page]);
  return workspace;
}

/**
 * A child that takes another's place before it ends (a route answering after its outline was
 * drawn) joins the entrance where it is. Returns what stops it early.
 */
function enter(workspace: HTMLElement): (() => void) | undefined {
  const [first, ...rest] = [...workspace.children];
  if (!first || workspace.querySelector(OVERLAY)) return undefined;
  const lead = first.animate(PAGE_ENTRANCE, PAGE_ENTRANCE_TIMING);
  const moving = [lead, ...rest.map((child) => joinEntrance(child, lead))];
  const observer = new MutationObserver((records) => {
    if (workspace.querySelector(OVERLAY)) {
      moving.forEach((animation) => animation.finish());
      observer.disconnect();
      return;
    }
    for (const record of records) {
      if (record.target !== workspace) continue;
      for (const node of record.addedNodes) {
        if (node instanceof Element) moving.push(joinEntrance(node, lead));
      }
    }
  });
  observer.observe(workspace, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: ['aria-modal'],
  });
  const stop = () => observer.disconnect();
  lead.finished.then(stop, stop);
  return () => {
    stop();
    moving.forEach((animation) => animation.cancel());
  };
}

function joinEntrance(element: Element, lead: Animation): Animation {
  const animation = element.animate(PAGE_ENTRANCE, PAGE_ENTRANCE_TIMING);
  // Until its first frame, the lead has no start time, and both start then.
  if (lead.startTime !== null) animation.startTime = lead.startTime;
  return animation;
}
