'use client';

import Link from 'next/link';
import { createContext, useContext, useLayoutEffect, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

import { useCut } from '@/lib/useCut';

/** Undefined where no page of the console is drawn, null until the place is. */
const Place = createContext<HTMLElement | null | undefined>(undefined);

/**
 * Keeps what the notices would cover clear of them: the bar that reviews an edited setting sticks
 * above them, and the page scrolls a control that takes the focus out from under them.
 */
function useRoomFor(place: HTMLElement | null) {
  useLayoutEffect(() => {
    const canvas = place?.parentElement;
    if (!place || !canvas || typeof ResizeObserver === 'undefined') return undefined;
    const scroller = canvas.closest<HTMLElement>('#agents-workspace');
    const observer = new ResizeObserver(() => {
      const height = `${place.offsetHeight}px`;
      canvas.style.setProperty('--console-notices', height);
      // An editor's bar of unsaved changes stands over them (`SaveBar`).
      scroller?.style.setProperty(
        'scroll-padding-bottom',
        `calc(${height} + var(--save-bar, 0px))`,
      );
    });
    observer.observe(place);
    return () => {
      observer.disconnect();
      scroller?.style.removeProperty('scroll-padding-bottom');
    };
  }, [place]);
}

/**
 * A console page over the place for the notices any page may show. They are read after the page is
 * drawn and there usually are none, so they stick to the foot of the page: over it, one that
 * arrives would push all of it down.
 */
export function AdminNoticePlace({ children }: { children: ReactNode }) {
  const [place, setPlace] = useState<HTMLElement | null>(null);
  useRoomFor(place);
  return (
    <Place.Provider value={place}>
      {children}
      {/* Over a table's sticky cells. */}
      <div
        ref={setPlace}
        className="pointer-events-none sticky bottom-0 z-[25] mx-auto w-full max-w-[1440px] px-4 pb-4 empty:hidden sm:px-5 lg:px-6"
      />
    </Place.Provider>
  );
}

/** Puts a notice in that place, or where it stands when there is none. */
export function AtFoot({ children }: { children: ReactNode }) {
  const place = useContext(Place);
  if (place === undefined) return children;
  return place && createPortal(children, place);
}

const TONES = {
  alarm: {
    box: 'border-red-200 bg-red-50 text-red-950 dark:border-red-900 dark:bg-red-950/30 dark:text-red-100',
    dot: 'bg-red-500 dark:bg-red-300',
  },
  setup: {
    box: 'border-amber-200 bg-amber-50 text-amber-950 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-100',
    dot: 'bg-amber-500 dark:bg-amber-300',
  },
} as const;

/**
 * One of those notices, on one line since it lies over the page: a longer text is cut, and More
 * shows all of it. The link to where it is resolved is never cut.
 */
export function ConsoleNotice({
  tone,
  lead,
  text,
  href,
  action,
}: {
  tone: keyof typeof TONES;
  /** The words in bold before the text. */
  lead?: string;
  text: string;
  href: string;
  action: string;
}) {
  const { line, cut } = useCut(text);
  const [open, setOpen] = useState(false);
  const { box, dot } = TONES[tone];
  return (
    // The tint is translucent in the dark theme, so the page's own surface lies under it.
    <div
      role={tone === 'alarm' ? 'alert' : 'status'}
      lang="en"
      className="pointer-events-auto mt-2 rounded-xl bg-surface shadow-card"
    >
      <div
        className={`flex flex-wrap items-baseline gap-x-4 gap-y-0.5 rounded-xl border px-4 py-2 text-sm leading-6 ${box}`}
      >
        <span
          aria-hidden
          className={`-mr-1 h-2 w-2 shrink-0 -translate-y-px rounded-full ${dot}`}
        />
        <span ref={line} className={`min-w-0 flex-1 basis-52 ${open ? '' : 'truncate'}`}>
          {lead && <span className="font-semibold">{lead} </span>}
          {text}
        </span>
        {(cut || open) && (
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen((value) => !value)}
            className="ui-focus-ring shrink-0 rounded underline underline-offset-2"
          >
            {open ? 'Less' : 'More'}
          </button>
        )}
        <Link
          href={href}
          className="ui-focus-ring shrink-0 rounded font-semibold underline underline-offset-2"
        >
          {action}
        </Link>
      </div>
    </div>
  );
}
