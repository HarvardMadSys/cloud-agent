'use client';

// The tables of People, Servers and the Audit log are wider than their box beside
// the sidebar on a screen about 1,100px wide, and on a phone: the columns past the
// box's end edge are reached by scrolling it sideways. While any are out of view,
// that edge fades, and a button beside the header row scrolls to them; at the end,
// the same button goes back to the first columns. The button sits in a strip of its
// own past the table, so no column passes under it. A trackpad, a mouse and the
// keyboard all reach every column, and the fade says they are there. Edges and
// scrolling follow the writing direction.

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { Tooltip } from '@/components/ui/Tooltip';
import { motionAllowed } from '@/lib/motion';
import { useWords } from './accountNames';

/** How the table sits in its card: wider or not, at its end or not, and its header's height. */
interface Overflow {
  wider: boolean;
  atEnd: boolean;
  head: number;
}

/** -1 where the inline direction runs right to left, where scrolling toward the end is negative. */
function inlineSign(element: HTMLElement): 1 | -1 {
  return getComputedStyle(element).direction === 'rtl' ? -1 : 1;
}

function overflowOf(element: HTMLElement): Overflow {
  // A pixel of slack: a zoomed page can leave a fraction of one to scroll.
  const hidden = element.scrollWidth - element.clientWidth;
  return {
    wider: hidden > 1,
    atEnd: Math.abs(element.scrollLeft) >= hidden - 1,
    head: element.querySelector('thead')?.getBoundingClientRect().height ?? 0,
  };
}

export function SideScroll({
  localized = false,
  className,
  children,
}: {
  /** The page follows the administrator's language (People). */
  localized?: boolean;
  className: string;
  children: ReactNode;
}) {
  const { t } = useWords(localized);
  const scroller = useRef<HTMLDivElement>(null);
  const [overflow, setOverflow] = useState<Overflow>({ wider: false, atEnd: true, head: 0 });
  const measure = useCallback(() => {
    const element = scroller.current;
    if (!element) return;
    const next = overflowOf(element);
    setOverflow((current) =>
      current.wider === next.wider && current.atEnd === next.atEnd && current.head === next.head
        ? current
        : next,
    );
  }, []);
  useEffect(() => {
    const element = scroller.current;
    if (!element) return undefined;
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    // The card narrows with the window; the table widens as its rows arrive.
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    if (element.firstElementChild) observer.observe(element.firstElementChild);
    return () => observer.disconnect();
  }, [measure]);
  const move = () => {
    const element = scroller.current;
    if (!element) return;
    element.scrollTo({
      left: overflow.atEnd ? 0 : inlineSign(element) * element.scrollWidth,
      behavior: motionAllowed(element) ? 'smooth' : 'auto',
    });
  };
  const label = t(overflow.atEnd ? 'adminAccounts.firstColumns' : 'adminAccounts.moreColumns');
  return (
    <div className="flex">
      <div className="relative min-w-0 flex-1">
        <div ref={scroller} onScroll={measure} className={className}>
          {children}
        </div>
        {overflow.wider && !overflow.atEnd && (
          <div
            aria-hidden
            data-testid="more-columns-fade"
            className="pointer-events-none absolute inset-y-0 end-0 w-10 bg-gradient-to-l from-surface rtl:bg-gradient-to-r"
          />
        )}
      </div>
      {overflow.wider && (
        // The header row's ground carries on past the table, with the button in it.
        <div className="w-9 shrink-0">
          <div
            data-testid="columns-strip"
            className="flex items-center justify-center border-b border-border bg-surface-muted"
            style={{ height: overflow.head || undefined }}
          >
            <Tooltip content={label}>
              <button
                type="button"
                aria-label={label}
                onClick={move}
                // On touch its target reaches 10px past it on each side, to 44px.
                className="ui-focus-ring relative inline-flex h-6 w-6 [@media(pointer:coarse)]:before:absolute [@media(pointer:coarse)]:before:-inset-2.5 [@media(pointer:coarse)]:before:content-[''] items-center justify-center rounded-md border border-border bg-surface-raised text-muted shadow-xs transition-colors hover:bg-surface-hover hover:text-foreground"
              >
                <svg
                  aria-hidden="true"
                  viewBox="0 0 20 20"
                  fill="currentColor"
                  className={`h-3.5 w-3.5 ${overflow.atEnd ? 'rotate-180 rtl:rotate-0' : 'rtl:rotate-180'}`}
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
  );
}
