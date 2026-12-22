'use client';

// The line that stands for a group of repeated calls in the step list: the
// tool, how many calls, how many failed and how long they took. It opens and
// folds their rows, which are drawn under it.

import { useLayoutEffect, useRef } from 'react';

import { useT } from '@/components/providers';
import { fadeIn } from '../conversation/useArrivals';
import { formatDuration } from '@/lib/metricFormat';
import type { CallGroup } from './callGroups';
import { failedCount, sectionDuration } from './planSections';
import { TOOL_INK } from './TrajectoryStepRow';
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
  const duration = formatDuration(sectionDuration(group));
  const frame = useRef<HTMLDivElement>(null);
  /** The reader pressed the line to open the group, and its rows are not drawn yet. */
  const pressed = useRef(false);
  // The calls a press shows fade in under the line. They are the rows that
  // follow it, each marked as one of a group. A group that starts open, or
  // that a selected step opens, draws as it is.
  useLayoutEffect(() => {
    if (!pressed.current) return;
    pressed.current = false;
    const rows: HTMLElement[] = [];
    let next = frame.current?.nextElementSibling;
    while (next instanceof HTMLElement && next.dataset.grouped !== undefined) {
      rows.push(next);
      next = next.nextElementSibling;
    }
    fadeIn(rows);
  }, [open]);
  return (
    <div ref={frame} className={range === 'outside' ? 'opacity-25' : undefined}>
      <button
        type="button"
        data-call-group={group.key}
        data-timeline-focus={range}
        aria-expanded={open}
        onClick={() => {
          pressed.current = !open;
          onToggle();
        }}
        className={`ui-focus-ring flex min-h-8 w-full scroll-mb-52 scroll-mt-[calc(var(--trajectory-header)+0.5rem)] items-baseline gap-3 py-1.5 pl-3 pr-3 text-left text-[12px] transition-colors hover:bg-surface-hover ${tone}`}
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
          <svg
            aria-hidden="true"
            viewBox="0 0 20 20"
            fill="none"
            stroke="currentColor"
            strokeWidth={1.6}
            className={`h-3.5 w-3.5 shrink-0 text-muted transition-transform duration-snappy ease-spring-snappy motion-reduce:transition-none ${open ? 'rotate-90' : ''}`}
          >
            <path strokeLinecap="round" strokeLinejoin="round" d="m8 6 4 4-4 4" />
          </svg>
        </span>
        {failed > 0 ? (
          <span className="shrink-0 tabular-nums text-status-error">
            {t('trajectory.section.failed', { count: failed })}
          </span>
        ) : null}
        {duration ? <span className="shrink-0 tabular-nums text-muted">{duration}</span> : null}
      </button>
    </div>
  );
}
