'use client';

import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';

import { useApplePlatform } from '@/components/features/settings/keyboardShortcutPreferences';
import { Button, buttonClass } from '@/components/ui/Button';
import { Tooltip } from '@/components/ui/Tooltip';
import { announce } from '@/lib/announce';
import { chordAriaLabel } from '@/lib/keyboardShortcuts';

import { countOf } from './words';

/** The main column of the app, which scrolls; without it the window does. */
const SCROLLER = '#agents-workspace';
/** What the bar takes of the bottom of the window. */
const ROOM_PX = 96;
const SAY_AGAIN_MS = 1000;

interface SaveBarProps {
  count: number;
  /** The sections of the editor the changes are in. */
  places: string[];
  /** The name of the setting whose value keeps the review closed. */
  blockedBy?: string;
  onDiscard: () => void;
  onReview: () => void;
  /** Puts the focus somewhere else, once the bar goes down with it. */
  onDown: () => void;
}

/** Scrolls what takes the focus clear of the bar while it is up. */
function useRoom(up: boolean, bar: RefObject<HTMLElement>) {
  useEffect(() => {
    if (!up || !bar.current) return undefined;
    const inApp = bar.current.closest<HTMLElement>(SCROLLER);
    const scroller = inApp ?? document.documentElement;
    // The console's notices set the padding there and add this (`AdminNoticePlace`).
    scroller.style.setProperty('--save-bar', `${ROOM_PX}px`);
    if (!inApp) scroller.style.setProperty('scroll-padding-bottom', 'var(--save-bar)');
    return () => {
      scroller.style.removeProperty('--save-bar');
      if (!inApp) scroller.style.removeProperty('scroll-padding-bottom');
    };
  }, [up, bar]);
}

/** The middle of the column that `mark` spans, since the bar is fixed to the window. */
function useMiddle(mark: RefObject<HTMLElement>) {
  const [middle, setMiddle] = useState<number | null>(null);
  useLayoutEffect(() => {
    const column = mark.current;
    if (!column || typeof ResizeObserver === 'undefined') return undefined;
    const measure = () => {
      const { left, width } = column.getBoundingClientRect();
      if (width) setMiddle(left + width / 2);
    };
    const observer = new ResizeObserver(measure);
    observer.observe(column);
    // A sidebar that opens moves the column where it does not resize it.
    observer.observe(column.closest(SCROLLER) ?? document.documentElement);
    return () => observer.disconnect();
  }, [mark]);
  return middle;
}

/** Takes the bar out of reach while it is down, and lets go of a focus that it still has. */
function useDown(down: boolean, bar: RefObject<HTMLElement>, onDown: () => void) {
  const latest = useRef(onDown);
  latest.current = onDown;
  const wasDown = useRef(down);
  useLayoutEffect(() => {
    bar.current?.toggleAttribute('inert', down);
  }, [down, bar]);
  // After a dialog that closes with it has tried to give the focus back to it.
  useEffect(() => {
    const went = down && !wasDown.current;
    wasDown.current = down;
    const { activeElement } = document;
    const lost = activeElement === document.body || bar.current?.contains(activeElement);
    if (went && lost) latest.current();
  }, [down, bar]);
}

/** Says how much is unsaved, at most once a second while the administrator types. */
function useSaidCount(count: number) {
  const said = useRef(count);
  useEffect(() => {
    if (said.current === count) return undefined;
    const timer = setTimeout(() => {
      said.current = count;
      announce(count ? countOf(count, 'unsaved change') : 'No unsaved changes');
    }, SAY_AGAIN_MS);
    return () => clearTimeout(timer);
  }, [count]);
}

/**
 * What is unsaved in an editor, and the way on. It rises over the bottom of the window when
 * something is entered, and nothing on the page moves for it: the column always ends with the room
 * to scroll its last row clear.
 */
export function SaveBar({ count, places, blockedBy, onDiscard, onReview, onDown }: SaveBarProps) {
  const up = count > 0;
  const apple = useApplePlatform();
  const mark = useRef<HTMLDivElement>(null);
  const bar = useRef<HTMLElement>(null);
  const middle = useMiddle(mark);
  useRoom(up, mark);
  useDown(!up, bar, onDown);
  useSaidCount(count);
  // It goes down with what it said last.
  const last = useRef({ count, places });
  if (up) last.current = { count, places };
  const { count: shown, places: where } = last.current;

  return (
    <>
      <div ref={mark} aria-hidden="true" className="h-[120px]" />
      <section
        ref={bar}
        aria-label="Unsaved changes"
        style={middle === null ? undefined : { left: middle }}
        className={`fixed bottom-[calc(var(--ui-safe-bottom)+max(20px,var(--console-notices,0px)))] left-1/2 z-30 flex min-h-[50px] max-w-[calc(100vw-24px)] -translate-x-1/2 items-center gap-2 rounded-[14px] border border-border bg-surface-raised p-2 pl-4 text-sm shadow-card transition-[transform,opacity,visibility] max-[899px]:bottom-[calc(var(--ui-safe-bottom)+max(12px,var(--console-notices,0px)))] max-[899px]:!left-[calc(var(--ui-safe-left)+12px)] max-[899px]:right-[calc(var(--ui-safe-right)+12px)] max-[899px]:max-w-none max-[899px]:translate-x-0 max-[899px]:pl-3.5 ${up ? 'visible opacity-100 duration-enter' : 'invisible translate-y-[calc(100%+32px)] opacity-0 duration-exit'}`}
      >
        <p className="mr-4 min-w-0 truncate max-[899px]:mr-auto">
          <span className="font-medium">{countOf(shown, 'unsaved change')}</span>
          <span className="ml-1.5 text-muted max-[899px]:hidden">{where.join(', ')}</span>
        </p>
        <Button look="ghost" onClick={onDiscard} className="shrink-0">
          Discard
        </Button>
        {/* A held `Button` ignores a press; this one goes to the value that is not allowed. */}
        <Tooltip
          content={
            blockedBy === undefined ? 'Review' : `${blockedBy} has a value that is not allowed`
          }
          shortcut={blockedBy === undefined ? (apple ? '⌘S' : 'Ctrl+S') : undefined}
        >
          <button
            type="button"
            aria-label="Review"
            aria-disabled={blockedBy !== undefined}
            aria-keyshortcuts={chordAriaLabel('S', apple)}
            onClick={onReview}
            className={`${buttonClass('primary')} ui-button-held shrink-0`}
          >
            Review
          </button>
        </Tooltip>
      </section>
    </>
  );
}
