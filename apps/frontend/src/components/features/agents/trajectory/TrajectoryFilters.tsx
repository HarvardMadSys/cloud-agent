'use client';

// The chips that narrow the step list to failed steps or to one lane, and the
// overview's lane names, which apply the chip of their lane. A lane and its
// chip have one name, so the overview, the chips and the list's badges use the
// same words. A chip is a status filter, beside the search and not part of it:
// a failed step matches Errors whatever its text says.

import { useT } from '@/components/providers';
import { Tooltip } from '@/components/ui/Tooltip';
import type { TrajectoryLane } from './trajectory';
import { STEP_FILTERS, filterName, type StepFilter } from './trajectoryNavigation';

const CHIP =
  'ui-focus-ring inline-flex h-6 items-center gap-1.5 rounded-md border px-2 text-[12px] transition-colors';

/** A chip's look: pressed, an error count to notice, or at rest. */
function chipTone(filter: StepFilter, pressed: boolean, count: number): string {
  if (pressed) {
    return filter === 'errors'
      ? 'border-rose-600 bg-rose-600 text-white dark:border-rose-500 dark:bg-rose-500'
      : 'border-gray-900 bg-gray-900 text-white dark:border-gray-100 dark:bg-gray-100 dark:text-gray-900';
  }
  if (filter === 'errors' && count > 0) {
    return 'border-rose-200 bg-rose-50 text-rose-700 hover:border-rose-300 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300 dark:hover:border-rose-500/50';
  }
  return 'border-gray-200 text-gray-600 hover:border-gray-300 hover:text-gray-900 dark:border-white/10 dark:text-gray-400 dark:hover:border-white/20 dark:hover:text-gray-100';
}

/** One line of chips, which scrolls sideways where the column is too narrow for them. */
export function StepFilterChips({
  filter,
  counts,
  onChange,
}: {
  filter: StepFilter | null;
  counts: Record<StepFilter, number>;
  onChange: (filter: StepFilter | null) => void;
}) {
  const t = useT();
  return (
    <div
      role="group"
      aria-label={t('trajectory.filter.label')}
      // The padding leaves room for a chip's focus ring, which this box would clip.
      className="-m-1 flex min-w-0 max-w-full items-center gap-1.5 overflow-x-auto p-1 [scrollbar-width:none]"
    >
      {STEP_FILTERS.map((item) => {
        const pressed = filter === item;
        return (
          <button
            key={item}
            type="button"
            aria-pressed={pressed}
            data-step-filter={item}
            title={item === 'other' ? t('trajectory.filter.otherTitle') : undefined}
            onClick={() => onChange(pressed ? null : item)}
            className={`${CHIP} shrink-0 ${chipTone(item, pressed, counts[item])}`}
          >
            {filterName(t, item)} <span className="tabular-nums opacity-80">{counts[item]}</span>
          </button>
        );
      })}
    </div>
  );
}

export function ShowKeysButton({
  singleKeys,
  onShowKeys,
}: {
  /** The account has keys pressed alone on, so `?` opens the list too. */
  singleKeys: boolean;
  onShowKeys: () => void;
}) {
  const t = useT();
  const keysLabel = t('trajectory.keys.title');
  return (
    <Tooltip content={singleKeys ? `${keysLabel} (?)` : keysLabel}>
      <button
        type="button"
        onClick={onShowKeys}
        aria-label={keysLabel}
        aria-keyshortcuts={singleKeys ? '?' : undefined}
        aria-haspopup="dialog"
        className={`${CHIP} shrink-0 border-gray-200 font-mono text-gray-500 hover:border-gray-300 hover:text-gray-900 dark:border-white/10 dark:text-gray-400 dark:hover:border-white/20 dark:hover:text-gray-100`}
      >
        ?
      </button>
    </Tooltip>
  );
}

/**
 * One lane's name and count beside the overview. Each lane has a chip of its
 * own, so its name is a button that applies it, and says when it is on.
 */
export function LaneLabel({
  lane,
  tone,
  count,
  tip,
  filter,
  onFilter,
}: {
  lane: TrajectoryLane;
  tone: string;
  count: number;
  tip: string;
  filter?: StepFilter | null;
  onFilter?: (filter: StepFilter | null) => void;
}) {
  const t = useT();
  const content = (
    <>
      <span aria-hidden="true" className={`h-1.5 w-1.5 shrink-0 rounded-full ${tone}`} />
      <span className="text-[12px] font-medium text-gray-600 dark:text-gray-300">
        {t(`trajectory.lane.${lane}`)}
      </span>{' '}
      <span className="ml-auto text-[12px] tabular-nums text-muted">{count}</span>
    </>
  );
  if (!onFilter) {
    return (
      <div className="flex h-5 items-center gap-2" title={tip}>
        {content}
      </div>
    );
  }
  const pressed = filter === lane;
  return (
    <button
      type="button"
      aria-pressed={pressed}
      title={tip}
      onClick={() => onFilter(pressed ? null : lane)}
      className={`ui-focus-ring -mx-1 flex h-5 w-[calc(100%+0.5rem)] items-center gap-2 rounded px-1 text-left transition-colors hover:bg-gray-100 dark:hover:bg-white/10 ${
        pressed ? 'bg-gray-100 ring-1 ring-gray-300 dark:bg-white/10 dark:ring-white/20' : ''
      }`}
    >
      {content}
    </button>
  );
}
