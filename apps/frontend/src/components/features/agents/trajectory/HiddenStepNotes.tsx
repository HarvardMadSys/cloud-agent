'use client';

// The step inspector's notes for a selected step the list does not show: the search or a filter
// chip hides it. Each note offers to take its own narrowing away.

import type { RefObject } from 'react';

import { useT } from '@/components/providers';
import { filterName, matchesFilter, type StepFilter } from './trajectoryNavigation';
import type { TrajectoryStep } from './trajectorySteps';
import { stepSearchText } from './trajectoryStepText';

const NOTE =
  'border-b border-amber-200 bg-amber-50 px-4 py-2 text-[12px] text-amber-800 dark:border-amber-500/25 dark:bg-amber-500/10 dark:text-amber-300';

function Note({
  text,
  action,
  onAction,
  focusAfter,
}: {
  text: string;
  action: string;
  onAction: () => void;
  focusAfter: RefObject<HTMLButtonElement | null>;
}) {
  return (
    <p role="note" className={NOTE}>
      {text}{' '}
      <button
        type="button"
        // The note and its button go with the narrowing, so focus moves to Close.
        onClick={() => {
          onAction();
          focusAfter.current?.focus();
        }}
        className="font-medium underline"
      >
        {action}
      </button>
    </p>
  );
}

export function HiddenStepNotes({
  step,
  query,
  filter,
  onClearQuery,
  onClearFilter,
  focusAfter,
}: {
  step: TrajectoryStep;
  query: string;
  filter: StepFilter | null;
  onClearQuery: () => void;
  onClearFilter: () => void;
  /** Where focus goes once a note's button has removed the note. */
  focusAfter: RefObject<HTMLButtonElement | null>;
}) {
  const t = useT();
  const hiddenByQuery = !stepSearchText(step, t).includes(query.trim().toLowerCase());
  const hiddenByFilter = filter !== null && !matchesFilter(step, filter);
  return (
    <>
      {hiddenByQuery ? (
        <Note
          text={t('stepDetails.hiddenBySearch')}
          action={t('stepDetails.clearSearch')}
          onAction={onClearQuery}
          focusAfter={focusAfter}
        />
      ) : null}
      {hiddenByFilter ? (
        <Note
          text={t('stepDetails.hiddenByFilter', { filter: filterName(t, filter) })}
          action={t('stepDetails.clearFilter')}
          onAction={onClearFilter}
          focusAfter={focusAfter}
        />
      ) : null}
    </>
  );
}
