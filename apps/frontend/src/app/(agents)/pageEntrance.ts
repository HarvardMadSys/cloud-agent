'use client';

import { useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { useSelectedLayoutSegments } from 'next/navigation';
import { AGENTS_GROUP_PAGES } from '@/components/features/agents/taskAddress';
import { useTaskOpening } from '@/components/features/agents/taskOpening';
import { motionAllowed, UI_DURATION_ENTER_MS, UI_EASE } from '@/lib/motion';

// Moving to another section, or to another task, fades the new page in where
// the old one was, moving 4px down into place, so the workspace does not cut
// from one page to the next. The new page is drawn at once, already half opaque: nothing
// waits for the motion, and no frame is blank. Only the page moves; the
// workspace's ground stays.
//
// The page starts 4px high, not low: a page that fits the workspace, moved
// down, would reach past its end and make it scrollable for the motion's
// length, and a classic scrollbar would come and go. Moved up, the 4px are
// clipped above the top, where nothing scrolls. The motion sets no style of
// its own (`fill: 'none'`), so once it ends the page is as it would be
// without it.

/** The new page's first frame, and its last. */
export const PAGE_ENTRANCE: Keyframe[] = [
  { opacity: 0.5, transform: 'translateY(-4px)' },
  { opacity: 1, transform: 'none' },
];

/** The entrance's timing, for every node of the new page. */
export const PAGE_ENTRANCE_TIMING: KeyframeAnimationOptions = {
  duration: UI_DURATION_ENTER_MS,
  easing: UI_EASE,
  fill: 'none',
};

/**
 * A layer over the page: a modal dialog, or a side panel opened as a sheet.
 * Those inside the page are `position: fixed`, which a moving page would hold
 * in its own frame, half opaque. One that opens while the page arrives ends
 * the entrance at once, before the browser draws it.
 */
const OVERLAY = '[aria-modal="true"]';

/**
 * Which page the workspace shows: the section of the route below this layout
 * (the new-task page, Archived, Admin, My settings), or, on a task's page, the
 * task it draws. Each of the settings pages is a page here: their list is in
 * the sidebar, which does not move. Admin's sections are one, so moving
 * between them keeps the page still.
 *
 * The route is the router's, which a move to another turn of the
 * conversation leaves alone (`showTurn` changes only the address). A task
 * opened from a task's page is drawn there at the click, before its route has
 * answered (`taskOpening.ts`), so the page changes then, and the route
 * arriving later changes nothing on screen. An opening that began before the
 * route arrived, for another task, is not drawn, as `useShownTaskOpening`
 * decides.
 */
export function usePageIdentity(): string {
  const segments = useSelectedLayoutSegments();
  const opening = useTaskOpening();
  const route = segments.join('/');
  // The opening that was current when the route arrived: a later one is new.
  const [arrival, setArrival] = useState({ route, seq: opening?.seq ?? 0 });
  if (arrival.route !== route) setArrival({ route, seq: opening?.seq ?? 0 });
  const [section = ''] = segments;
  if (section === 'settings') return segments.slice(0, 2).join('/');
  if (segments.length !== 1 || AGENTS_GROUP_PAGES.has(section)) return section;
  // A task's page: its one segment is the task's id.
  const task = section;
  const drawn = opening && (opening.seq > arrival.seq || opening.jobId === task);
  return `task:${drawn ? opening.jobId : task}`;
}

/**
 * Fade in each new page of the workspace whose ref this returns. The first
 * page is not faded: it is what the app opened on. Off for a reader who asked
 * for reduced motion.
 */
export function usePageEntrance<T extends HTMLElement>(): RefObject<T> {
  const workspace = useRef<T>(null);
  const page = usePageIdentity();
  const shown = useRef(page);
  useLayoutEffect(() => {
    if (shown.current === page) return;
    shown.current = page;
    const element = workspace.current;
    if (!element || !motionAllowed(element)) return;
    return enter(element);
  }, [page]);
  return workspace;
}

/**
 * Start the entrance on each child of `workspace`, and on each child that
 * takes the place of one before it ends: a task's route answering soon after
 * its outline was drawn, or a loading page giving way. Those join the
 * entrance where it is, so the page does not jump to full opacity halfway.
 * Returns what stops it early.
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
  // A node that held the lead may be gone; its animation runs to its end.
  lead.finished.then(stop, stop);
  return () => {
    stop();
    moving.forEach((animation) => animation.cancel());
  };
}

/** Animate `element` with the entrance `lead` began, from where it is now. */
function joinEntrance(element: Element, lead: Animation): Animation {
  const animation = element.animate(PAGE_ENTRANCE, PAGE_ENTRANCE_TIMING);
  // Until its first frame, the lead has no start time, and both start then.
  if (lead.startTime !== null) animation.startTime = lead.startTime;
  return animation;
}
