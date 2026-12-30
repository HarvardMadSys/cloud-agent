'use client';

import { useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import type { RoomUnder } from '@/components/ui/anchoredPopover';
import { ComposerRoom } from './composerFrame';

/** The room the suggestions take under the box: a row of chips and two lines of advice. */
export const SUGGESTIONS_ROOM = 'mt-5 min-h-[78px]';

const ROOM_UNDER = 32;
const SHARE_UNDER = 0.14;

/**
 * The room over New task's column, in whole pixels: half of what the pane has left, and none when
 * the column does not fit. The `written` part, by which its text has made the task box taller,
 * grows downward, so the heading holds still until the room under the column is used.
 */
export function roomOver(pane: number, column: number, over: number, written = 0): number {
  const under = Math.max(ROOM_UNDER, Math.round(pane * SHARE_UNDER));
  const left = Math.max(0, pane - over - under - column);
  return Math.min(left, Math.floor((left + written) / 2));
}

/** How much taller than its resting height the task box is, for the text in it. */
function writtenHeight(column: HTMLElement): number {
  const box = column.querySelector<HTMLElement>('textarea[data-rest-height]');
  return box ? Math.max(0, box.offsetHeight - Number(box.dataset.restHeight)) : 0;
}

/** The heights of the column's parts: what is over the task box, the box, and what is under it. */
export interface ColumnParts {
  above: number;
  box: number;
  below: number;
}

function columnParts(column: HTMLElement): ColumnParts {
  // Layout offsets, which an entrance under way does not change, of what is in the column: the room
  // over it is the column's own.
  const parts = Array.from(column.children)
    .filter((child): child is HTMLElement => child instanceof HTMLElement && child.offsetHeight > 0)
    .map((child) => ({
      child,
      top: child.offsetTop,
      bottom: child.offsetTop + child.offsetHeight,
    }));
  const box = parts.find(({ child }) => child.classList.contains('ui-composer'));
  if (!box) return { above: 0, box: 0, below: 0 };
  return {
    above: box.top - parts[0].top,
    box: box.bottom - box.top,
    below: Math.max(...parts.map(({ bottom }) => bottom)) - box.bottom,
  };
}

/**
 * The room over the column that keeps the task box where it was `placed`: what loads later around
 * the box, such as a first visit's steps, must not move it under the reader's hands. What is added
 * over the box takes the room there first.
 */
export function roomHoldingBox(
  pane: number,
  placed: ColumnParts,
  now: ColumnParts,
  over: number,
  written = 0,
): number {
  const room = roomOver(pane, placed.above + now.box + placed.below, over, written);
  return Math.max(0, room - (now.above - placed.above));
}

/**
 * New task's column in the main pane, a little above the middle when it fits. The room over it is
 * set in whole pixels: centring in CSS can land every line half a pixel off the screen's grid.
 * Until it is measured, as in the server's HTML, CSS holds the same place (`ui-new-task-unplaced`).
 * It is placed by what it holds as it opens, and again when the pane's height changes: at once for
 * a popover that asks for room then. The room is the column's padding, so that the column itself
 * stays put as the room changes.
 */
export function NewTaskFrame({
  room,
  children,
}: {
  /** Makes room under the box for its popovers (`useRoomUnderBox`). */
  room?: RoomUnder;
  children: ReactNode;
}) {
  const frame = useRef<HTMLDivElement>(null);
  const column = useRef<HTMLElement>(null);
  const [over, setOver] = useState<number | null>(null);
  const placeNow = useRef<() => unknown>(() => {});
  const placeInNewPane = useRef(() => {});
  useLayoutEffect(() => {
    const pane = frame.current?.parentElement;
    const [box, content] = [frame.current, column.current];
    if (!pane || !box || !content || typeof ResizeObserver === 'undefined') return;
    let placed: { pane: number; parts: ColumnParts } | undefined;
    const place = () => {
      const height = pane.clientHeight;
      const parts = columnParts(content);
      if (placed?.pane !== height) placed = { pane: height, parts };
      const next = roomHoldingBox(
        height,
        placed.parts,
        parts,
        parseFloat(getComputedStyle(box).paddingTop) || 0,
        writtenHeight(content),
      );
      setOver(next);
      return next;
    };
    const observer = new ResizeObserver(place);
    observer.observe(pane);
    observer.observe(content);
    placeNow.current = place;
    placeInNewPane.current = () => {
      // On the page at once: the popover measures the box before React draws again.
      if (placed && placed.pane !== pane.clientHeight) content.style.paddingTop = `${place()}px`;
    };
    return () => observer.disconnect();
  }, []);
  // With the content that changed, not a frame later.
  useLayoutEffect(() => void placeNow.current());
  const roomInPlace = useMemo<RoomUnder | undefined>(
    () =>
      room && {
        ...room,
        raise: (asked) => {
          placeInNewPane.current();
          return room.raise(asked);
        },
      },
    [room],
  );
  return (
    <div
      ref={frame}
      className={`ui-page-glow px-4 pt-4 sm:px-6 sm:pt-6 [@media(min-height:800px)]:sm:pt-12 ${over === null ? 'h-full' : 'pb-8'}`}
    >
      <section
        ref={column}
        style={over === null ? undefined : { paddingTop: over }}
        className={`ui-new-task-column ${over === null ? 'ui-new-task-unplaced' : ''}`}
      >
        <ComposerRoom.Provider value={roomInPlace}>{children}</ComposerRoom.Provider>
      </section>
    </div>
  );
}

/** What becomes of a task is said on a first visit alone. */
export function NewTaskHeading({
  avatar,
  temporary,
  firstVisit,
  still = false,
}: {
  avatar: ReactNode;
  temporary: boolean;
  firstVisit: boolean;
  /** It is on the page already, so it plays no entrance. */
  still?: boolean;
}) {
  const t = useT();
  return (
    <div
      className={`${still ? '' : 'ui-welcome-enter'} mx-auto flex w-fit flex-col items-center text-center`}
    >
      {avatar}
      <h1
        data-yields-to-nimbo=""
        className="mt-3 text-balance text-[1.75rem] font-semibold leading-8 tracking-[-0.026em] text-foreground sm:text-[2.125rem] sm:leading-[39px] [@media(min-height:800px)]:mt-5"
      >
        {t('composer.heading')}
      </h1>
      {firstVisit ? (
        <p
          data-yields-to-nimbo=""
          className="mt-2.5 max-w-md text-balance text-[15px] leading-[22px] text-secondary"
        >
          {t(temporary ? 'composer.subheadingFirstVisitScratch' : 'composer.subheadingFirstVisit')}
        </p>
      ) : null}
    </div>
  );
}
