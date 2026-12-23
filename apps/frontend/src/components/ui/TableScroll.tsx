'use client';

// The box a table scrolls sideways in, so the page never does. While any columns are out of view,
// the box's end edge fades, and a button beside the header row scrolls on to them; at the end, the
// same button goes back to the first columns. The button sits in a strip of its own past the table,
// so no column passes under it, and it stays in view down a long table. A trackpad, a mouse and the
// keyboard all reach every column. Edges and scrolling follow the writing direction.
//
// A long table read across as much as down can have a scrollbar over it in the button's place.

import { useCallback, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useLocale } from '@/components/providers/LocaleProvider';
import { translate } from '@/lib/i18n/translate';
import { motionAllowed } from '@/lib/motion';
import { TableScrollbar } from './TableScrollbar';
import { Tooltip } from './Tooltip';

/** How the table sits in its box. */
interface Overflow {
  wider: boolean;
  /** What is left past the end edge: nothing, the last of it, or more than one press shows. */
  left: 'none' | 'last' | 'more';
  /** Where its header row begins, under any caption, and how tall it is. */
  headTop: number;
  head: number;
  /** Where it is scrolled to and how far it can go, for its scrollbar only. */
  at: number;
  max: number;
}

const FITS: Overflow = { wider: false, left: 'none', headTop: 0, head: 0, at: 0, max: 0 };

const LABELS = {
  none: 'common.firstColumns',
  last: 'common.remainingColumns',
  more: 'common.nextColumns',
} as const;

/** -1 where the inline direction runs right to left, where scrolling toward the end is negative. */
function inlineSign(element: HTMLElement): 1 | -1 {
  return getComputedStyle(element).direction === 'rtl' ? -1 : 1;
}

/**
 * How far one press goes: the first column not wholly in view comes to the start of the box, beside
 * a first column that stays there. A column wider than that room takes more than one press, each no
 * further than the room, so that every part of every column is shown.
 */
function stepOf(scroller: HTMLElement): number {
  const box = scroller.getBoundingClientRect();
  const across = inlineSign(scroller);
  /** From the box's start edge to the heading's near and far edges. */
  const heads = [...scroller.querySelectorAll('thead th')].map((head) => {
    const { left, right, width } = head.getBoundingClientRect();
    const near = across === 1 ? left - box.left : box.right - right;
    return { near, far: near + width, pinned: getComputedStyle(head).position === 'sticky' };
  });
  const start = heads[0]?.pinned ? heads[0].far : 0;
  const room = Math.max(scroller.clientWidth - start, scroller.clientWidth / 4);
  const cut = heads.find(({ near, far }) => far > scroller.clientWidth + 1 && near > start + 1);
  return Math.min(cut ? cut.near - start : room * 0.75, room);
}

function overflowOf(frame: HTMLElement, scroller: HTMLElement, tracked: boolean): Overflow {
  // A pixel of slack: a zoomed page can leave a fraction of one to scroll. The width compared is
  // the one the table would have without the button's strip, so a table that fits never keeps it.
  if (scroller.scrollWidth - frame.clientWidth <= 1) return FITS;
  const left = scroller.scrollWidth - scroller.clientWidth - Math.abs(scroller.scrollLeft);
  const head = scroller.querySelector('thead')?.getBoundingClientRect();
  return {
    wider: true,
    left: left <= 1 ? 'none' : left <= stepOf(scroller) ? 'last' : 'more',
    headTop: head ? head.top - scroller.getBoundingClientRect().top : 0,
    head: head?.height ?? 0,
    at: tracked ? scroller.scrollLeft : 0,
    max: tracked ? scroller.scrollWidth - scroller.clientWidth : 0,
  };
}

export function TableScroll({
  label,
  localized = false,
  container = false,
  scrollbar,
  className = '',
  children,
}: {
  /** What the table is of; names the box, which takes the focus while it scrolls. */
  label: string;
  /** The page follows the reader's language, as Admin's mostly do not. */
  localized?: boolean;
  /** Lets what is inside size itself to the box, not the table: `100cqw` and container queries. */
  container?: boolean;
  /** Names a scrollbar that stays over a long table while it is read, in the button's place. */
  scrollbar?: string;
  /** The table's place on the page. */
  className?: string;
  /** The table, alone. */
  children: ReactNode;
}) {
  const { t } = useLocale();
  const frame = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  /** The button's strip or the scrollbar, there only while the table is wider. */
  const control = useRef<HTMLDivElement>(null);
  const id = useId();
  const tracked = scrollbar !== undefined;
  const [overflow, setOverflow] = useState(FITS);
  const measure = useCallback(() => {
    if (!frame.current || !scroller.current) return;
    const next = overflowOf(frame.current, scroller.current, tracked);
    // The control goes once the table fits; its focus stays with the table.
    if (!next.wider && control.current?.contains(document.activeElement)) {
      scroller.current.focus({ preventScroll: true });
    }
    setOverflow((current) =>
      (Object.keys(next) as (keyof Overflow)[]).every((key) => current[key] === next[key])
        ? current
        : next,
    );
  }, [tracked]);
  // Before the first paint, so that neither control moves a table already on screen.
  useLayoutEffect(() => {
    const element = scroller.current;
    if (!element || !frame.current) return undefined;
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    // The box narrows with the window; the table widens as its rows arrive.
    const observer = new ResizeObserver(measure);
    observer.observe(frame.current);
    observer.observe(element);
    if (element.firstElementChild) observer.observe(element.firstElementChild);
    return () => observer.disconnect();
  }, [measure]);
  const move = () => {
    const element = scroller.current;
    if (!element) return;
    const to = {
      none: 0,
      last: element.scrollWidth,
      more: Math.abs(element.scrollLeft) + stepOf(element),
    }[overflow.left];
    element.scrollTo({
      left: to && inlineSign(element) * to,
      behavior: motionAllowed(element) ? 'smooth' : 'auto',
    });
  };
  const words = localized ? t(LABELS[overflow.left]) : translate('en', LABELS[overflow.left]);
  return (
    <div ref={frame} className={className}>
      {tracked && overflow.wider && (
        <TableScrollbar
          track={control}
          label={scrollbar}
          controls={id}
          scroller={scroller}
          at={overflow.at}
          max={overflow.max}
        />
      )}
      <div className="flex">
        <div className="relative min-w-0 flex-1">
          {/* Positioned, so that a label for screen readers in a column out of view is cut with
              that column. Its focus ring is inside it: some boxes cut what is outside a table. */}
          <div
            ref={scroller}
            id={id}
            role="region"
            aria-label={label}
            // Still focusable once it fits: a resize then takes no focus away.
            tabIndex={overflow.wider ? 0 : -1}
            onScroll={measure}
            className={`ui-focus-ring relative overflow-x-auto rounded-sm focus-visible:-outline-offset-2 ${
              container ? '[container-type:inline-size]' : ''
            }`}
          >
            {children}
          </div>
          {overflow.left !== 'none' && (
            <div
              aria-hidden
              data-testid="more-columns-fade"
              className="pointer-events-none absolute inset-y-0 end-0 w-10 bg-gradient-to-l from-surface rtl:bg-gradient-to-r"
            />
          )}
        </div>
        {!tracked && overflow.wider && (
          <div ref={control} className="relative w-9 shrink-0">
            {/* The header row's hairline carries on past the table. */}
            <div
              aria-hidden
              className="absolute inset-x-0 border-b border-border"
              style={{ top: overflow.headTop, height: overflow.head }}
            />
            <div
              data-testid="columns-strip"
              className="sticky top-0 flex items-center justify-center"
              style={{ marginTop: overflow.headTop, height: overflow.head || undefined }}
            >
              <Tooltip content={words}>
                <button
                  type="button"
                  aria-label={words}
                  onClick={move}
                  // On touch its target reaches 10px past it on each side, to 44px.
                  className="ui-focus-ring relative inline-flex h-6 w-6 [@media(pointer:coarse)]:before:absolute [@media(pointer:coarse)]:before:-inset-2.5 [@media(pointer:coarse)]:before:content-[''] items-center justify-center rounded-md border border-border bg-surface-raised text-muted shadow-xs transition-colors hover:bg-surface-hover hover:text-foreground"
                >
                  <svg
                    aria-hidden="true"
                    viewBox="0 0 20 20"
                    fill="currentColor"
                    className={`h-3.5 w-3.5 ${overflow.left === 'none' ? 'rotate-180 rtl:rotate-0' : 'rtl:rotate-180'}`}
                  >
                    <path
                      fillRule="evenodd"
                      d="M7.21 14.77a.75.75 0 01.02-1.06L11.168 10 7.23 6.29a.75.75 0 111.04-1.08l4.5 4.25a.75.75 0 010 1.08l-4.5 4.25a.75.75 0 01-1.06-.02z"
                      clipRule="evenodd"
                    />
                  </svg>
                </button>
              </Tooltip>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
