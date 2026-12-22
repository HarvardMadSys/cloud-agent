'use client';

import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import type { WorkInsights } from '@/lib/api/insights';
import { UserAvatar } from './UserAvatar';

/**
 * The room the suggestions take under the box: a row of chips, and under it
 * the two lines a chip's advice can run to.
 */
export const SUGGESTIONS_ROOM = 'mt-5 min-h-[78px]';

/** The least room under the column, and the share of the pane kept under it. */
const ROOM_UNDER = 32;
const SHARE_UNDER = 0.14;

/**
 * The room over New task's column, in whole pixels: half of what the pane has
 * left once the room kept over and under the column is taken, and none when
 * the column does not fit. The `written` part of the column, by which the text
 * in the task box has made it taller, grows downward: the heading keeps its
 * place until the room under the column is used.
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

/**
 * New task's column in the main pane. In a pane taller than what it holds, the
 * column sits a little above the middle: more room is kept under it than over
 * it. A taller column (a first visit's steps, a notice, a long draft) starts
 * at the top and the page scrolls. A short window keeps less above the
 * heading, so the box starts in its top two fifths.
 *
 * The room over the column is measured and set in whole pixels. Centring in
 * CSS halves the room left, and with an odd number of pixels left every line
 * and hairline in the column lands half a pixel off the screen's grid.
 */
export function NewTaskFrame({ busy, children }: { busy?: boolean; children: ReactNode }) {
  const frame = useRef<HTMLDivElement>(null);
  const column = useRef<HTMLElement>(null);
  const [over, setOver] = useState(0);
  useLayoutEffect(() => {
    const pane = frame.current?.parentElement;
    const [box, content] = [frame.current, column.current];
    if (!pane || !box || !content || typeof ResizeObserver === 'undefined') return;
    const place = () =>
      setOver(
        roomOver(
          pane.clientHeight,
          content.offsetHeight,
          parseFloat(getComputedStyle(box).paddingTop) || 0,
          writtenHeight(content),
        ),
      );
    const observer = new ResizeObserver(place);
    observer.observe(pane);
    observer.observe(content);
    place();
    return () => observer.disconnect();
  }, []);
  return (
    <div ref={frame} className="px-4 pb-8 pt-4 sm:px-6 sm:pt-6 [@media(min-height:800px)]:sm:pt-12">
      <section
        ref={column}
        aria-busy={busy || undefined}
        style={{ marginTop: over }}
        className="ui-new-task-column"
      >
        {children}
      </section>
    </div>
  );
}

/**
 * What New task shows while its config loads: the outlines of the avatar, the
 * heading and the box, each the size of what replaces it, so nothing moves
 * when the config arrives. `suggestions` keeps the room the chips take.
 */
export function NewTaskSkeleton({ suggestions = false }: { suggestions?: boolean }) {
  const t = useT();
  return (
    <NewTaskFrame busy>
      <div className="flex flex-col items-center">
        <div
          aria-hidden="true"
          className="h-12 w-12 rounded-[14px] bg-surface-hover motion-safe:animate-pulse"
        />
        <div
          aria-hidden="true"
          className="mt-5 h-8 w-72 max-w-full rounded-lg bg-surface-hover motion-safe:animate-pulse sm:h-[39px]"
        />
        <p aria-live="polite" className="mt-2.5 text-[15px] leading-[22px] text-muted">
          {t('common.loading')}
        </p>
      </div>
      <div
        aria-hidden="true"
        className="mt-8 h-[150px] rounded-[1rem] border border-border bg-surface-muted motion-safe:animate-pulse"
      />
      {suggestions ? <div aria-hidden="true" className={SUGGESTIONS_ROOM} /> : null}
    </NewTaskFrame>
  );
}

/**
 * The avatar over the heading, and the line under it: on a first visit what a
 * task becomes, and for a returning reader, who knows, the one short line of
 * the design. The line is always there, so the box starts where it does on a
 * first visit whose line fits one row. On a laptop screen the + menu still
 * fits whole: the column sits lower in the pane than the heading once did, so
 * the menu has more room above the box, not less.
 */
export function NewTaskHeading({
  view,
  temporary,
  firstVisit,
}: {
  view?: WorkInsights | null;
  temporary: boolean;
  firstVisit: boolean;
}) {
  const t = useT();
  return (
    <div className="ui-welcome-enter flex flex-col items-center text-center">
      <UserAvatar view={view} />
      <h1 className="mt-5 text-balance text-[1.75rem] font-semibold leading-8 tracking-[-0.026em] text-foreground sm:text-[2.125rem] sm:leading-[39px]">
        {t('composer.heading')}
      </h1>
      <p className="mt-2.5 max-w-md text-balance text-[15px] leading-[22px] text-secondary">
        {t(
          firstVisit
            ? temporary
              ? 'composer.subheadingTemporary'
              : 'composer.subheadingFirstVisit'
            : 'composer.subheading',
        )}
      </p>
    </div>
  );
}
