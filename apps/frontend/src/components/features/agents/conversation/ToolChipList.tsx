'use client';

// The chips of a run of tool calls. They wrap onto as many rows as they need,
// so no chip sits out of sight past the end of a row that scrolls sideways.
//
// A run shows its latest two calls, which say what it did last, or what it is
// doing while the turn runs, and every call it pins however far back, such as
// one that starts a subagent or one that failed. The calls between fold into
// chips that count them, which the reader opens in place and closes again. A
// pinned call splits the fold, so every chip stays where its call is in the run.
// A single call between is shown rather than folded: the chip that counts it
// would take its place and say less.
//
// Every call keeps the reading anchor `transcriptGeometry` measures: a folded
// chip's anchors are laid over the chip that counts it, as grouped reasoning
// lays its own over the group.

import { useEffect, useRef, type ReactNode } from 'react';

import { useT } from '@/components/providers';

/** How many of a run's chips stay in view while it is folded, besides the pinned: its latest. */
const KEPT_LATEST = 2;

/** Chips `start` up to `end` that one chip counts while their run is folded. */
type FoldedChips = { start: number; end: number };

/**
 * The chips a run folds while collapsed, given which of them it pins: every
 * chip but the pinned and the latest `KEPT_LATEST`, as stretches of
 * neighbours. A pinned chip between two folded ones splits them into two
 * stretches. A stretch of one chip is not folded, since the chip that counts
 * it would only replace it. Empty when the run shows every chip.
 */
export function foldedChips(pinned: readonly boolean[]): FoldedChips[] {
  const latest = pinned.length - KEPT_LATEST;
  const folds: FoldedChips[] = [];
  for (const [index, keep] of pinned.entries()) {
    if (keep || index >= latest) continue;
    const last = folds.at(-1);
    if (last?.end === index) last.end += 1;
    else folds.push({ start: index, end: index + 1 });
  }
  return folds.filter(({ start, end }) => end - start > 1);
}

/** The fold and its way back, sized as a chip and outlined as a control. */
const TOGGLE =
  'ui-focus-ring inline-flex items-center rounded-md px-2 py-1 font-medium text-gray-700 ring-1 ring-inset ring-gray-300 transition-colors hover:bg-gray-100 hover:text-gray-900 dark:text-gray-300 dark:ring-gray-600 dark:hover:bg-white/10 dark:hover:text-gray-100';

/**
 * A run's chips, as a focusable list. `renderChip` draws one chip: an `li`
 * that holds the reading anchors `anchorsOf` names for its item. `pinned` says
 * which chips stay in view however long the run grows. `expanded` says whether
 * a long run shows every chip; the run keeps it with its other disclosures.
 */
export function ToolChipList<Item>({
  items,
  renderChip,
  anchorsOf,
  pinned,
  expanded,
  onExpandedChange,
}: {
  items: readonly Item[];
  renderChip: (item: Item, index: number) => ReactNode;
  anchorsOf: (item: Item) => readonly (string | undefined)[];
  pinned?: (item: Item) => boolean;
  expanded: boolean;
  onExpandedChange: (expanded: boolean) => void;
}) {
  const t = useT();
  const list = useRef<HTMLUListElement>(null);
  // The fold the reader opened, so closing the run hands focus back to it.
  const opened = useRef<number | null>(null);
  // Where the reader's own toggle sends focus once it has drawn: into the
  // first chip it revealed, or back to the fold that replaced them. A change
  // of presentation also opens or closes a run, and moves no focus. Focus
  // never scrolls: the transcript's scroll position is `useConversationScroll`'s.
  const focusAfter = useRef<number | 'fold' | null>(null);
  useEffect(() => {
    const target = focusAfter.current;
    focusAfter.current = null;
    if (target === null) return;
    const folds = list.current?.querySelectorAll<HTMLElement>('[data-chip-fold]') ?? [];
    const next =
      target === 'fold'
        ? ([...folds].find((fold) => fold.dataset.chipFold === String(opened.current)) ?? folds[0])
        : (list.current?.children.item(target)?.querySelector<HTMLElement>('button, a[href]') ??
          list.current);
    next?.focus({ preventScroll: true });
  }, [expanded]);

  const folds = foldedChips(items.map((item) => pinned?.(item) ?? false));
  const folded = expanded ? [] : folds;
  return (
    <ul
      ref={list}
      role="list"
      aria-label={t('transcript.calls')}
      tabIndex={0}
      className="flex min-w-0 flex-[0_1_auto] flex-wrap items-center gap-1.5 rounded-md focus-visible:outline-crimson"
    >
      {items.map((item, index) => {
        const fold = folded.find(({ start, end }) => index >= start && index < end);
        if (!fold) return renderChip(item, index);
        if (index > fold.start) return null;
        const hidden = items.slice(fold.start, fold.end);
        return (
          // Keyed by where it starts, which stays put as the run grows.
          <li key={`fold:${fold.start}`} className="relative inline-flex">
            <button
              type="button"
              data-chip-fold={fold.start}
              onClick={() => {
                opened.current = fold.start;
                focusAfter.current = fold.start;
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
      {folds.length && expanded ? (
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
