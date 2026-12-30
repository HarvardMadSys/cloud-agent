'use client';

import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';

import { useApplePlatform } from '@/lib/keyboardShortcutPreferences';
import { Button, buttonClass } from '@/components/ui/Button';
import { Tooltip } from '@/components/ui/Tooltip';
import { announce } from '@/lib/announce';
import { chordAriaLabel } from '@/lib/keyboardShortcuts';

import { useValueWords } from './valueWords';

/** The main column of the app, which scrolls; without it the window does. */
const SCROLLER = '#agents-workspace';
/** What the bar takes of the bottom of the window, and with a second row in it. */
const ROOM_PX = 96;
const ROOM_WITH_TWO_PX = 176;
const SAY_AGAIN_MS = 1000;

interface SaveBarProps {
  count: number;
  /** The sections of the editor the changes are in. */
  places: string[];
  /** The name of the setting whose value keeps the review closed. */
  blockedBy?: string;
  /** What was entered and cannot be saved any more, and why. */
  leftOut?: { names: string; why: string; onDiscard: () => void };
  onDiscard: () => void;
  onReview: () => void;
  /** Puts the focus somewhere else, once the bar goes down with it. */
  onDown: () => void;
}

/** Scrolls what takes the focus clear of the bar while it is up. */
function useRoom(up: boolean, bar: RefObject<HTMLElement>, room: number) {
  useEffect(() => {
    if (!up || !bar.current) return undefined;
    const inApp = bar.current.closest<HTMLElement>(SCROLLER);
    const scroller = inApp ?? document.documentElement;
    // The console's notices set the padding there and add this (`AdminNoticePlace`).
    scroller.style.setProperty('--save-bar', `${room}px`);
    if (!inApp) scroller.style.setProperty('scroll-padding-bottom', 'var(--save-bar)');
    return () => {
      scroller.style.removeProperty('--save-bar');
      if (!inApp) scroller.style.removeProperty('scroll-padding-bottom');
    };
  }, [up, bar, room]);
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
  const { unsaved, noneUnsaved } = useValueWords();
  const said = useRef(count);
  useEffect(() => {
    if (said.current === count) return undefined;
    const timer = setTimeout(() => {
      said.current = count;
      announce(count ? unsaved(count) : noneUnsaved);
    }, SAY_AGAIN_MS);
    return () => clearTimeout(timer);
  }, [count, unsaved, noneUnsaved]);
}

/**
 * What is unsaved in an editor, and the way on. It rises over the bottom of the window when
 * something is entered, and nothing on the page moves for it: the column always ends with the room
 * to scroll its last row clear.
 */
export function SaveBar({
  count,
  places,
  blockedBy,
  leftOut,
  onDiscard,
  onReview,
  onDown,
}: SaveBarProps) {
  const up = count > 0 || leftOut !== undefined;
  const room = leftOut ? ROOM_WITH_TWO_PX : ROOM_PX;
  const words = useValueWords();
  const apple = useApplePlatform();
  const mark = useRef<HTMLDivElement>(null);
  const bar = useRef<HTMLElement>(null);
  const middle = useMiddle(mark);
  useRoom(up, mark, room);
  useDown(!up, bar, onDown);
  useSaidCount(count);
  const said = leftOut && words.notSaved(leftOut.names, leftOut.why);
  useEffect(() => {
    if (said) announce(said);
  }, [said]);
  // It goes down with what it said last.
  const last = useRef({ count, places, leftOut });
  if (up) last.current = { count, places, leftOut };
  const { count: shown, places: where, leftOut: left } = last.current;
  const reviewButton = useRef<HTMLButtonElement>(null);

  return (
    <>
      <div ref={mark} aria-hidden="true" style={{ height: room + 24 }} />
      <section
        ref={bar}
        aria-label={words.unsavedChanges}
        style={middle === null ? undefined : { left: middle }}
        className={`fixed bottom-[calc(var(--ui-safe-bottom)+max(20px,var(--console-notices,0px)))] left-1/2 z-30 max-w-[calc(100vw-24px)] -translate-x-1/2 rounded-[14px] border border-border bg-surface-raised text-sm shadow-card transition-[transform,opacity,visibility] max-[899px]:bottom-[calc(var(--ui-safe-bottom)+max(12px,var(--console-notices,0px)))] max-[899px]:!left-[calc(var(--ui-safe-left)+12px)] max-[899px]:right-[calc(var(--ui-safe-right)+12px)] max-[899px]:max-w-none max-[899px]:translate-x-0 ${up ? 'visible opacity-100 duration-enter' : 'invisible translate-y-[calc(100%+32px)] opacity-0 duration-exit'}`}
      >
        {left ? (
          <div className="flex max-w-[34rem] items-center gap-2 p-2 pl-4 text-[13px] leading-5 max-[899px]:pl-3.5">
            <p className="min-w-0 flex-1 text-secondary [overflow-wrap:anywhere]">
              {words.notSaved(left.names, left.why)}
            </p>
            <Button
              look="ghost"
              aria-label={words.discardOf(left.names)}
              onClick={() => {
                // This button goes with it.
                reviewButton.current?.focus();
                left.onDiscard();
              }}
              className="shrink-0"
            >
              {words.discard}
            </Button>
          </div>
        ) : null}
        {shown ? (
          <div
            className={`flex min-h-[50px] items-center gap-2 p-2 pl-4 max-[899px]:pl-3.5 ${left ? 'border-t border-border/60' : ''}`}
          >
            <p className="mr-4 min-w-0 truncate max-[899px]:mr-auto">
              <span className="font-medium">{words.unsaved(shown)}</span>
              <span className="ml-1.5 text-muted max-[899px]:hidden">{words.list(where)}</span>
            </p>
            <Button look="ghost" onClick={onDiscard} className="shrink-0">
              {words.discard}
            </Button>
            {/* A held `Button` ignores a press; this one goes to the value that is not allowed. */}
            <Tooltip
              content={blockedBy === undefined ? words.review : words.notAllowed(blockedBy)}
              shortcut={blockedBy === undefined ? (apple ? '⌘S' : 'Ctrl+S') : undefined}
            >
              <button
                ref={reviewButton}
                type="button"
                aria-label={words.review}
                aria-disabled={blockedBy !== undefined}
                aria-keyshortcuts={chordAriaLabel('S', apple)}
                onClick={onReview}
                className={`${buttonClass('primary')} ui-button-held shrink-0`}
              >
                {words.review}
              </button>
            </Tooltip>
          </div>
        ) : null}
      </section>
    </>
  );
}
