'use client';

// The chips of a run of tool calls. They wrap onto as many rows as they need,
// so no chip sits out of sight past the end of a row that scrolls sideways.
//
// A long run keeps its first and latest chips and folds the ones between into
// one chip that counts them, which the reader opens in place and closes again.
// The first show how the run began, such as the subagents it started; the
// latest show what it did last, or what it is doing while the turn runs.
//
// Every call keeps the reading anchor `transcriptGeometry` measures: a folded
// chip's anchors are laid over the chip that counts it, as grouped reasoning
// lays its own over the group.

import { useEffect, useRef, type ReactNode } from 'react';

import { useT } from '@/components/providers';

/** How many chips a folded run keeps before the ones it folds, and after them. */
const KEPT_FIRST = 4;
const KEPT_LATEST = 3;

/**
 * The chips a run of `count` folds while collapsed, from `start` up to `end`,
 * or null when it shows every chip. It never folds a lone chip, which the chip
 * that counts it would only replace.
 */
export function foldedChips(count: number): { start: number; end: number } | null {
  const end = count - KEPT_LATEST;
  return end - KEPT_FIRST > 1 ? { start: KEPT_FIRST, end } : null;
}

/** The fold and its way back, sized as a chip and outlined as a control. */
const TOGGLE =
  'ui-focus-ring inline-flex items-center rounded-md px-2 py-1 font-medium text-gray-700 ring-1 ring-inset ring-gray-300 transition-colors hover:bg-gray-100 hover:text-gray-900 dark:text-gray-300 dark:ring-gray-600 dark:hover:bg-white/10 dark:hover:text-gray-100';

/**
 * A run's chips, as a focusable list. `renderChip` draws one chip: an `li`
 * that holds the reading anchors `anchorsOf` names for its item. `expanded`
 * says whether a long run shows every chip; the run keeps it with its other
 * disclosures.
 */
export function ToolChipList<Item>({
  items,
  renderChip,
  anchorsOf,
  expanded,
  onExpandedChange,
}: {
  items: readonly Item[];
  renderChip: (item: Item, index: number) => ReactNode;
  anchorsOf: (item: Item) => readonly (string | undefined)[];
  expanded: boolean;
  onExpandedChange: (expanded: boolean) => void;
}) {
  const t = useT();
  const list = useRef<HTMLUListElement>(null);
  const fold = useRef<HTMLButtonElement>(null);
  // Where the reader's own toggle sends focus once it has drawn: into the
  // first chip it revealed, or back to the fold that replaced them. A change
  // of presentation also opens or closes a run, and moves no focus. Focus
  // never scrolls: the transcript's scroll position is `useConversationScroll`'s.
  const focusAfter = useRef<number | 'fold' | null>(null);
  useEffect(() => {
    const target = focusAfter.current;
    focusAfter.current = null;
    if (target === null) return;
    const revealed = target === 'fold' ? null : list.current?.children.item(target);
    const next =
      target === 'fold'
        ? fold.current
        : (revealed?.querySelector<HTMLElement>('button, a[href]') ?? list.current);
    next?.focus({ preventScroll: true });
  }, [expanded]);

  const range = foldedChips(items.length);
  const folded = expanded ? null : range;
  return (
    <ul
      ref={list}
      role="list"
      aria-label={t('transcript.calls')}
      tabIndex={0}
      className="flex min-w-0 flex-[1_1_20rem] flex-wrap items-center gap-1.5 rounded-md focus-visible:outline-crimson"
    >
      {items.map((item, index) => {
        if (!folded || index < folded.start || index >= folded.end) return renderChip(item, index);
        if (index > folded.start) return null;
        const hidden = items.slice(folded.start, folded.end);
        return (
          <li key="fold" className="relative inline-flex">
            <button
              ref={fold}
              type="button"
              onClick={() => {
                focusAfter.current = folded.start;
                onExpandedChange(true);
              }}
              className={TOGGLE}
            >
              {t('transcript.moreCalls', { count: hidden.length })}
            </button>
            {hidden
              .flatMap((item) => anchorsOf(item))
              .map((anchor, position) => (
                <span
                  key={anchor ?? position}
                  data-block-key={anchor}
                  aria-hidden="true"
                  className="pointer-events-none absolute inset-0"
                />
              ))}
          </li>
        );
      })}
      {range && expanded ? (
        <li key="fewer" className="inline-flex">
          <button
            type="button"
            onClick={() => {
              focusAfter.current = 'fold';
              onExpandedChange(false);
            }}
            className={TOGGLE}
          >
            {t('transcript.fewerCalls')}
          </button>
        </li>
      ) : null}
    </ul>
  );
}
