'use client';

// The chips that narrow the step list to failed steps or to one lane, and the overview's lane
// names, which apply the chip of their lane.

import { useT } from '@/components/providers';
import { FilterChip } from '@/components/ui/FilterChip';
import { Tooltip } from '@/components/ui/Tooltip';
import { LANE_TONE } from '@/design/colors/trajectory';
import { STEP_FILTERS, filterName, type StepFilter } from './trajectoryNavigation';
import type { TrajectoryLane } from './trajectorySteps';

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
        // Errors is red while there is one to find.
        const red = item === 'errors' && counts.errors > 0 ? 'text-status-error' : undefined;
        return (
          <FilterChip
            key={item}
            pressed={pressed}
            count={<span className={red}>{counts[item]}</span>}
            data-step-filter={item}
            title={item === 'other' ? t('trajectory.filter.otherTitle') : undefined}
            onClick={() => onChange(pressed ? null : item)}
            className="shrink-0"
          >
            {item === 'errors' ? null : (
              <span
                aria-hidden="true"
                data-lane-dot={item}
                className={`h-1.5 w-1.5 shrink-0 rounded-full ${LANE_TONE[item]}`}
              />
            )}
            <span className={red}>{filterName(t, item)}</span>
          </FilterChip>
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
        className="ui-focus-ring ui-press inline-flex h-6 shrink-0 items-center justify-center rounded-md px-2 font-mono text-[12px] text-muted [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:min-w-11 hover:bg-surface-hover hover:text-foreground"
      >
        ?
      </button>
    </Tooltip>
  );
}

/** One lane's name and count beside the overview, as a button that applies the lane's chip. */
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
      <span aria-hidden="true" className={`h-1.5 w-1.5 shrink-0 rounded-[2px] ${tone}`} />
      <span className="text-[12px] font-medium text-secondary">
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
      className={`ui-focus-ring -mx-1 flex h-5 w-[calc(100%+0.5rem)] items-center gap-2 rounded px-1 text-left ui-press-wide hover:bg-surface-hover ${
        pressed ? 'bg-surface-hover ring-1 ring-border-control' : ''
      }`}
    >
      {content}
    </button>
  );
}
