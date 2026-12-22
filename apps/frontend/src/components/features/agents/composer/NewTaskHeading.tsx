'use client';

import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import type { WorkInsights } from '@/lib/api/insights';
import { UserAvatar } from './UserAvatar';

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

/**
 * New task's column in the main pane, a little above the middle when it fits. The room over it is
 * set in whole pixels: centring in CSS can land every line half a pixel off the screen's grid.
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
 * What New task shows while its config loads: outlines the size of what replaces them.
 * `suggestions` keeps the room the chips take.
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

export function NewTaskHeading({
  view,
  temporary,
  firstVisit,
}: {
  view: WorkInsights | null;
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
