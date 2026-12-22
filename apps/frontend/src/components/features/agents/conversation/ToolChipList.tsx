'use client';

// The chips of a run of tool calls. A run shows its latest two calls and every pinned one, and the
// calls between fold into chips that count them. A folded chip's reading anchors are laid over the
// chip that counts it.

import { useEffect, useRef, type ReactNode } from 'react';

import { useT } from '@/components/providers';

/** How many of a run's chips stay in view while it is folded, besides the pinned: its latest. */
const KEPT_LATEST = 2;

type FoldedChips = { start: number; end: number };

/**
 * The stretches of neighbouring chips a run folds, between the pinned ones. A stretch of one chip
 * is not folded, since the chip that counts it would only replace it.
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

const TOGGLE =
  'ui-focus-ring inline-flex items-center rounded-md px-2 py-1 font-medium text-gray-700 ring-1 ring-inset ring-gray-300 transition-colors hover:bg-gray-100 hover:text-gray-900 dark:text-gray-300 dark:ring-gray-600 dark:hover:bg-white/10 dark:hover:text-gray-100';

/**
 * `renderChip` draws one chip: an `li` that holds the reading anchors `anchorsOf` names for its
 * item.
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
  const opened = useRef<number | null>(null);
  // Where the reader's own toggle sends focus once it has drawn: into the first chip it revealed,
  // or back to the fold. A change of presentation moves no focus, and focus never scrolls.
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
      className="flex min-w-0 flex-[0_1_auto] flex-wrap items-center gap-1.5 rounded-md focus-visible:outline-focus"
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
