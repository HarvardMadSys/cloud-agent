'use client';

// The conversation's turn rail and the way back to the newest reply. Presentation only:
// `useConversationScroll` decides where a jump lands and which mark is current.

import { memo, useCallback, useEffect, useId, useRef, useState, type CSSProperties } from 'react';

import { ExitGhost } from '@/lib/exitGhost';
import { useT } from '@/components/providers';
import { SCROLL_AREA } from '@/components/ui/ScrollArea';

import type { ConversationTurnNavigationEntry } from './conversationTurnNavigation';

/**
 * Distance between neighbouring marks, and the height of each mark's hit area. Marks never
 * compress: a longer conversation scrolls inside the rail.
 */
const TURN_PITCH_PX = 24;
/** Height of the gradient fade marking a scrollable end of the rail. */
const FADE_PX = 24;
const RAIL_MAX_HEIGHT_PX = 420;
const PREVIEW_GAP_PX = 8;
/**
 * Grace period for the pointer to travel from a mark to the card, which is not its child, so
 * crossing is a leave followed by an enter.
 */
const PREVIEW_CLOSE_DELAY_MS = 80;
const MARK_HIT_WIDTH_PX = 32;
const PREVIEW_WIDTH_PX = 280;

interface TurnNavigationProps {
  entries: readonly ConversationTurnNavigationEntry[];
  activeKey: string | null;
  onNavigate: (key: string) => void;
}

const MARK_WIDTH_PX = { resting: 12, preview: 18, active: 20 } as const;
/** Nominal card height, for keeping the card inside the rail's band. */
const PREVIEW_NOMINAL_HEIGHT_PX = 96;

const STATE_KEYS = {
  queued: 'turnNavigation.state.queued',
  running: 'turnNavigation.state.running',
  needs_review: 'turnNavigation.state.needsReview',
  done: 'turnNavigation.state.done',
  failed: 'turnNavigation.state.failed',
  cancelled: 'turnNavigation.state.cancelled',
} as const;

function markWidth(active: boolean, preview: boolean): number {
  if (active) return MARK_WIDTH_PX.active;
  if (preview) return MARK_WIDTH_PX.preview;
  return MARK_WIDTH_PX.resting;
}

function markCenter(index: number): number {
  return index * TURN_PITCH_PX + TURN_PITCH_PX / 2;
}

function previewOffset(index: number, scrollTop: number, railHeight: number): number {
  const centre = markCenter(index) - scrollTop;
  const lowest = Math.max(0, railHeight - PREVIEW_NOMINAL_HEIGHT_PX);
  return Math.max(0, Math.min(centre - PREVIEW_NOMINAL_HEIGHT_PX / 2, lowest));
}

function railMask(canScrollUp: boolean, canScrollDown: boolean): CSSProperties {
  if (!canScrollUp && !canScrollDown) return {};
  const top = `transparent 0, #000 ${FADE_PX}px`;
  const bottom = `#000 calc(100% - ${FADE_PX}px), transparent 100%`;
  const gradient =
    canScrollUp && canScrollDown
      ? `linear-gradient(to bottom, ${top}, ${bottom})`
      : canScrollUp
        ? `linear-gradient(to bottom, ${top})`
        : `linear-gradient(to bottom, ${bottom})`;
  return { maskImage: gradient, WebkitMaskImage: gradient };
}

function TurnPreview({ entry }: { entry: ConversationTurnNavigationEntry }) {
  const t = useT();
  return (
    <>
      <div className="line-clamp-1 break-words text-[13px] font-medium leading-[18px] text-gray-800 dark:text-gray-100">
        {entry.goalRound === undefined
          ? entry.promptPreview || t('turnNavigation.emptyPreview')
          : t('turnNavigation.goalRound', { round: entry.goalRound })}
      </div>
      {entry.responsePreview ? (
        <div className="mt-1 line-clamp-3 break-words text-xs leading-[18px] text-secondary">
          {entry.responsePreview}
        </div>
      ) : null}
      <div className="sr-only">
        {entry.previewAttemptNo === undefined ? null : (
          <span>{t('turnNavigation.attempt', { attempt: entry.previewAttemptNo })}</span>
        )}{' '}
        {entry.state === undefined ? null : <span>{t(STATE_KEYS[entry.state])}</span>}
      </div>
    </>
  );
}

interface TurnRailProps extends TurnNavigationProps {
  /** Band the rail may occupy; JobDetail sizes it to the reading area. */
  maxHeightPx?: number;
}

/** The rail of marks beside the transcript, hidden below two turns. */
function TurnRailRail({
  entries,
  activeKey,
  onNavigate,
  maxHeightPx = RAIL_MAX_HEIGHT_PX,
}: TurnRailProps) {
  const t = useT();
  const [previewKey, setPreviewKey] = useState<string | null>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [scrollLimits, setScrollLimits] = useState({ up: false, down: false });
  const [railHeight, setRailHeight] = useState(0);
  const [focusIndex, setFocusIndex] = useState(0);
  const frameRef = useRef<HTMLElement | null>(null);
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const markRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const closeTimerRef = useRef<number | null>(null);
  const pointerInsideRef = useRef(false);
  const focusInsideRef = useRef(false);
  /**
   * Whether the reader is working the rail: the mark they are on must not move under the hand or
   * the focus ring.
   */
  const [interacting, setInteracting] = useState(false);
  const previewId = useId();

  const syncInteraction = useCallback(() => {
    setInteracting(pointerInsideRef.current || focusInsideRef.current);
  }, []);

  const cancelPreviewClose = useCallback(() => {
    if (closeTimerRef.current === null) return;
    window.clearTimeout(closeTimerRef.current);
    closeTimerRef.current = null;
  }, []);

  /**
   * Closing on the leave itself would end the preview in the gap between the rail and the card.
   * The interaction lasts as long, so the current mark does not slide under a pointer on the card.
   */
  const schedulePreviewClose = useCallback(() => {
    cancelPreviewClose();
    closeTimerRef.current = window.setTimeout(() => {
      closeTimerRef.current = null;
      pointerInsideRef.current = false;
      syncInteraction();
      setPreviewKey(null);
    }, PREVIEW_CLOSE_DELAY_MS);
  }, [cancelPreviewClose, syncInteraction]);

  useEffect(() => cancelPreviewClose, [cancelPreviewClose]);

  const syncScrollState = useCallback(() => {
    const scroller = scrollerRef.current;
    if (scroller === null) return;
    const top = scroller.scrollTop;
    const up = top > 1;
    const down = top < scroller.scrollHeight - scroller.clientHeight - 1;
    setScrollTop((current) => (current === top ? current : top));
    setScrollLimits((current) =>
      current.up === up && current.down === down ? current : { up, down },
    );
    setRailHeight((current) =>
      current === scroller.clientHeight ? current : scroller.clientHeight,
    );
  }, []);

  useEffect(() => {
    const scroller = scrollerRef.current;
    if (scroller === null || typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(syncScrollState);
    observer.observe(scroller);
    return () => observer.disconnect();
  }, [syncScrollState]);

  useEffect(syncScrollState, [entries.length, syncScrollState]);

  // Tab enters the rail on the current turn. While the rail holds focus, the arrow keys own the
  // tab stop.
  const activeIndex = entries.findIndex((entry) => entry.key === activeKey);
  useEffect(() => {
    if (activeIndex < 0) return;
    const frame = frameRef.current;
    if (frame !== null && frame.contains(document.activeElement)) return;
    setFocusIndex(activeIndex);
  }, [activeIndex]);

  // Keep the current mark in view, unless the reader is working the rail; re-runs when they let
  // go.
  useEffect(() => {
    const scroller = scrollerRef.current;
    if (scroller === null || activeIndex < 0 || interacting) return;
    const markTop = markCenter(activeIndex);
    const viewTop = scroller.scrollTop;
    const viewHeight = scroller.clientHeight;
    if (viewHeight <= 0) return;
    if (markTop >= viewTop + FADE_PX && markTop <= viewTop + viewHeight - FADE_PX) return;
    scroller.scrollTop = Math.max(0, markTop - viewHeight / 2);
    syncScrollState();
  }, [activeIndex, interacting, syncScrollState]);

  // Escape closes a preview wherever focus is, since a hovered mark never takes focus, and claims
  // the key so that it does not also stop the running task.
  useEffect(() => {
    if (previewKey === null) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      setPreviewKey(null);
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [previewKey]);

  if (entries.length < 2) return null;

  const previewIndex = entries.findIndex((entry) => entry.key === previewKey);
  const preview = previewIndex < 0 ? undefined : entries[previewIndex];
  const naturalHeight = entries.length * TURN_PITCH_PX;

  const moveFocus = (index: number) => {
    const next = Math.max(0, Math.min(entries.length - 1, index));
    setFocusIndex(next);
    markRefs.current[next]?.focus();
    setPreviewKey(entries[next].key);
  };

  return (
    <nav
      ref={frameRef}
      aria-label={t('turnNavigation.rail')}
      className="group/rail pointer-events-auto relative w-8 shrink-0"
      style={{ height: Math.min(naturalHeight, maxHeightPx) }}
      onPointerEnter={() => {
        cancelPreviewClose();
        pointerInsideRef.current = true;
        syncInteraction();
      }}
      onPointerLeave={schedulePreviewClose}
      onFocus={() => {
        focusInsideRef.current = true;
        syncInteraction();
      }}
      onBlur={(event) => {
        // Moving between two marks blurs one and focuses the other; only a focus that left the
        // rail ends the interaction.
        const next = event.relatedTarget instanceof Node ? event.relatedTarget : null;
        if (next !== null && event.currentTarget.contains(next)) return;
        focusInsideRef.current = false;
        syncInteraction();
      }}
      onKeyDown={(event) => {
        // Arrow keys move between marks; the transcript scrolls only on Enter or Space.
        const next = {
          ArrowDown: focusIndex + 1,
          ArrowRight: focusIndex + 1,
          ArrowUp: focusIndex - 1,
          ArrowLeft: focusIndex - 1,
          Home: 0,
          End: entries.length - 1,
        }[event.key];
        if (next === undefined) return;
        event.preventDefault();
        moveFocus(next);
      }}
    >
      <div
        ref={scrollerRef}
        onScroll={syncScrollState}
        className={`h-full ${SCROLL_AREA}`}
        style={{ scrollbarWidth: 'none', ...railMask(scrollLimits.up, scrollLimits.down) }}
      >
        <div className="relative" style={{ height: naturalHeight }}>
          {entries.map((entry, index) => {
            const active = entry.key === activeKey;
            const previewing = entry.key === previewKey;
            const width = markWidth(active, previewing);
            // Always one mark in the tab order, even if the list shrank under the focus index.
            const tabStop = index === Math.min(focusIndex, entries.length - 1);
            return (
              <div
                key={entry.key}
                className="absolute right-0"
                style={{
                  top: markCenter(index),
                  width: MARK_HIT_WIDTH_PX,
                  height: TURN_PITCH_PX,
                  transform: 'translateY(-50%)',
                }}
              >
                <button
                  type="button"
                  ref={(element) => {
                    markRefs.current[index] = element;
                  }}
                  tabIndex={tabStop ? 0 : -1}
                  aria-label={t('turnNavigation.jump', { turn: entry.displayNo })}
                  aria-current={active ? 'true' : undefined}
                  aria-describedby={previewing ? previewId : undefined}
                  onFocus={() => {
                    setFocusIndex(index);
                    setPreviewKey(entry.key);
                  }}
                  onClick={() => onNavigate(entry.key)}
                  onPointerEnter={() => setPreviewKey(entry.key)}
                  className="group flex h-full w-full items-center justify-end"
                >
                  <span
                    aria-hidden="true"
                    className={`block h-0.5 rounded-full transition-[width,background-color] motion-reduce:transition-none ${
                      active
                        ? 'bg-gray-900 dark:bg-gray-100'
                        : previewing
                          ? 'bg-gray-600 dark:bg-gray-400'
                          : 'bg-gray-300 group-focus-within/rail:bg-gray-500 group-hover/rail:bg-gray-500 dark:bg-white/25 dark:group-focus-within/rail:bg-white/40 dark:group-hover/rail:bg-white/40'
                    } group-focus-visible:bg-focus`}
                    style={{ width }}
                  />
                </button>
              </div>
            );
          })}
        </div>
      </div>
      {preview === undefined ? null : (
        <div
          id={previewId}
          role="tooltip"
          // The padding is a bridge the pointer can cross; a positional gap would end the preview
          // in transit.
          className="ui-enter pointer-events-auto absolute"
          style={{
            right: '100%',
            top: previewOffset(previewIndex, scrollTop, railHeight),
            paddingRight: PREVIEW_GAP_PX,
          }}
        >
          <div
            className="rounded-xl bg-white/95 px-3.5 py-2.5 text-left shadow-[0_4px_20px_rgba(15,23,42,0.08)] ring-1 ring-black/[0.06] backdrop-blur-sm dark:bg-zinc-900/95 dark:shadow-[0_4px_20px_rgba(0,0,0,0.2)] dark:ring-white/10"
            style={{ width: PREVIEW_WIDTH_PX, maxWidth: PREVIEW_WIDTH_PX }}
          >
            <TurnPreview entry={preview} />
          </div>
          <ExitGhost />
        </div>
      )}
    </nav>
  );
}

/** The page re-renders on every streamed event, and a long conversation has hundreds of marks. */
export const TurnRail = memo(TurnRailRail);

/**
 * 32px, to fit the 2.5rem gutter Chat's column keeps for the turn rail (`chatColumnPadding`); a
 * touch screen gets a 40x44 target around it.
 */
export function BackToBottom({
  hasNewContent,
  onReturn,
}: {
  hasNewContent: boolean;
  onReturn: () => void;
}) {
  const t = useT();
  const label = hasNewContent
    ? `${t('turnNavigation.backToBottom')} · ${t('turnNavigation.newContent')}`
    : t('turnNavigation.backToBottom');
  return (
    <button
      type="button"
      onClick={onReturn}
      aria-label={label}
      title={label}
      className="pointer-events-auto relative inline-flex h-8 w-8 items-center justify-center rounded-full border border-zinc-200 bg-white text-zinc-700 shadow-md ui-press hover:bg-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus focus-visible:ring-offset-2 dark:border-white/10 dark:bg-zinc-800 dark:text-zinc-100 dark:hover:bg-zinc-700 [@media(pointer:coarse)]:before:absolute [@media(pointer:coarse)]:before:-inset-x-1 [@media(pointer:coarse)]:before:-inset-y-1.5 [@media(pointer:coarse)]:before:content-['']"
    >
      {hasNewContent ? (
        // The button's name already says it; the tooltip names the dot alone.
        <span
          aria-hidden="true"
          title={t('turnNavigation.newContent')}
          className="absolute right-0 top-0 h-1.5 w-1.5 rounded-full bg-crimson ring-2 ring-white dark:bg-crimson-light dark:ring-zinc-800"
        />
      ) : null}
      <svg
        aria-hidden="true"
        className="h-[18px] w-[18px]"
        fill="none"
        viewBox="0 0 24 24"
        stroke="currentColor"
        strokeWidth={2}
      >
        <path strokeLinecap="round" strokeLinejoin="round" d="m7 10 5 5 5-5" />
      </svg>
    </button>
  );
}
