'use client';

// Which to-do sections of the step list are open. A section starts folded,
// except the one a live run is on. It then changes only when the reader folds
// or opens it, or when something reaches a step inside: a run that ends, or
// moves on to its next to-do, folds nothing under the reader.
//
// A search or filter shows its matches in open sections, with folds of its own
// that last until it changes.

import { useCallback, useState, type RefObject } from 'react';

import { stepKeyOf, type TodoSection, type TrajectoryPlan } from './planSections';

type Folds = ReadonlyMap<string, boolean>;

const NONE: Folds = new Map();

function withOpen(folds: Folds, keys: readonly string[], open: boolean): Folds {
  const next = new Map(folds);
  for (const key of keys) next.set(key, open);
  return next;
}

export interface SectionFolds {
  isOpen: (section: TodoSection) => boolean;
  setOpen: (sections: readonly TodoSection[], open: boolean) => void;
  /** Open the section that holds a step, so its row is in the list. */
  reveal: (stepKey: string) => void;
}

export function useSectionFolds({
  plan,
  narrowing,
  liveKey,
  loading,
  selectedKey,
  topKey,
}: {
  plan: TrajectoryPlan;
  /** The search and filter that are on, as one text; null without either. */
  narrowing: string | null;
  /** The section a live run is on. */
  liveKey: string | null;
  /** The conversation is still being read, so its last section may not be its newest. */
  loading: boolean;
  selectedKey: string | null;
  /** The row or section at the top of the view. */
  topKey: RefObject<string | null>;
}): SectionFolds {
  const { sectionOf } = plan;
  const [folds, setFolds] = useState<Folds>(NONE);
  const [narrowed, setNarrowed] = useState<{ by: string | null; folds: Folds }>({
    by: narrowing,
    folds: NONE,
  });
  const [revealed, setRevealed] = useState<string | null>(null);

  // Each of these follows from what changed, so it is settled while rendering:
  // the list's place is kept from the rows of one commit to those of the next.
  if (!loading && liveKey !== null && !folds.has(liveKey)) {
    setFolds((current) => withOpen(current, [liveKey], true));
  }
  if (narrowed.by !== narrowing) {
    setNarrowed({ by: narrowing, folds: NONE });
    // The selected row, or else the one at the top, stays where it is.
    const kept = selectedKey ?? topKey.current;
    const section = narrowing === null && kept ? sectionOf.get(stepKeyOf(kept)) : undefined;
    if (section) setFolds((current) => withOpen(current, [section.key], true));
  }
  const selected = selectedKey === null ? undefined : sectionOf.get(selectedKey);
  const reached = selected ? selectedKey : null;
  if (revealed !== reached) {
    setRevealed(reached);
    if (selected) {
      setFolds((current) => withOpen(current, [selected.key], true));
      setNarrowed(({ by, folds }) => ({ by, folds: withOpen(folds, [selected.key], true) }));
    }
  }

  const isOpen = useCallback(
    ({ key }: TodoSection) =>
      narrowing === null ? (folds.get(key) ?? key === liveKey) : (narrowed.folds.get(key) ?? true),
    [folds, liveKey, narrowed.folds, narrowing],
  );
  const setOpen = useCallback(
    (sections: readonly TodoSection[], open: boolean) => {
      const keys = sections.map((section) => section.key);
      if (narrowing === null) setFolds((current) => withOpen(current, keys, open));
      else setNarrowed(({ by, folds }) => ({ by, folds: withOpen(folds, keys, open) }));
    },
    [narrowing],
  );
  const reveal = useCallback(
    (stepKey: string) => {
      const section = sectionOf.get(stepKey);
      if (!section) return;
      setFolds((current) => withOpen(current, [section.key], true));
      setNarrowed(({ by, folds }) => ({ by, folds: withOpen(folds, [section.key], true) }));
    },
    [sectionOf],
  );
  return { isOpen, setOpen, reveal };
}
