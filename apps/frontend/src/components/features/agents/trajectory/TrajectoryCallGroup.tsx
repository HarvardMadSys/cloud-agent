'use client';

// The line that stands for a group of repeated calls in the step list. It opens and folds their
// rows.

import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { useT } from '@/components/providers';
import { Duration } from '@/components/ui/Duration';
import type { CallGroup } from './callGroups';
import { failedCount, sectionDuration } from './planSections';
import { TOOL_INK } from '@/design/colors/trajectory';
import { stepLabel } from './trajectoryStepText';

export function CallGroupHeader({
  group,
  open,
  tone,
  range,
  onToggle,
}: {
  group: CallGroup;
  open: boolean;
  /** Classes that fade a group the fork inherited; else empty. */
  tone: string;
  /** With an interval selected on the overview, whether any of its calls is in it. */
  range?: 'inside' | 'outside';
  onToggle: () => void;
}) {
  const t = useT();
  const [first] = group.steps;
  const failed = failedCount(group);
  return (
    <div className={range === 'outside' ? 'opacity-25' : undefined}>
      <button
        type="button"
        data-list-row=""
        data-call-group={group.key}
        data-timeline-focus={range}
        aria-expanded={open}
        onClick={onToggle}
        className={`ui-focus-ring flex min-h-8 w-full scroll-mb-52 items-baseline gap-3 py-1.5 pl-3 pr-3 text-left text-[12px] transition-colors [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:py-3 hover:bg-surface-hover ${tone}`}
      >
        {/* The role column of a step's row, empty as a call's is. */}
        <span aria-hidden="true" className="w-[68px] shrink-0" />
        <span className={`max-w-48 shrink-0 truncate font-mono font-medium ${TOOL_INK}`}>
          {stepLabel(t, first)}
        </span>
        <span className="flex min-w-0 flex-1 items-center gap-2">
          <span className="rounded-md bg-surface-hover px-1.5 tabular-nums text-foreground">
            {t('trajectory.group.calls', { count: group.steps.length })}
          </span>
          <DisclosureChevron open={open} className="text-muted" />
        </span>
        {failed > 0 ? (
          <span className="shrink-0 tabular-nums text-status-error">
            {t('trajectory.section.failed', { count: failed })}
          </span>
        ) : null}
        <Duration whole ms={sectionDuration(group)} className="shrink-0 tabular-nums text-muted" />
      </button>
    </div>
  );
}
