'use client';

import { useMemo } from 'react';

import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { useLiveClock } from '@/lib/liveClock';
import { finiteMetric } from '@/lib/metricFormat';

import { EMPTY_VALUE } from '../console';
import { countOf } from '../shared';
import {
  formatBytes,
  formatCpu,
  STALE_RESOURCE_SECONDS,
  summarizeSandboxes,
  type SandboxObservation,
} from './present';

/** Count crossed deadlines in O(log N), without reducing the fleet on each tick. */
function expiredCount(deadlines: number[], nowMs: number) {
  let low = 0;
  let high = deadlines.length;
  while (low < high) {
    const middle = (low + high) >>> 1;
    if (deadlines[middle] < nowMs) low = middle + 1;
    else high = middle;
  }
  return low;
}

/** The totals, reduced again only when a reading becomes too old to count. */
function useSummary(running: SandboxObservation[]) {
  const deadlines = useMemo(
    () =>
      running
        .flatMap(({ sandbox, observedAtMs }) => {
          const usage = sandbox.resource_usage;
          const age = finiteMetric(usage?.age_seconds);
          return !usage || usage.stale || age === null
            ? []
            : [observedAtMs + (STALE_RESOURCE_SECONDS - age) * 1000];
        })
        .sort((left, right) => left - right),
    [running],
  );
  const read = useMemo(() => {
    let held: { expired: number; summary: ReturnType<typeof summarizeSandboxes> } | undefined;
    return (nowMs: number) => {
      const expired = expiredCount(deadlines, nowMs);
      if (!held || held.expired !== expired)
        held = { expired, summary: summarizeSandboxes(running, nowMs) };
      return held.summary;
    };
  }, [running, deadlines]);
  return useLiveClock(read);
}

const NONE: SandboxObservation[] = [];

/**
 * The running sandboxes in five figures, whatever the list under them shows. Until they are read
 * each figure is a dash, with its note's line kept.
 */
export function SandboxFigures({ running }: { running: SandboxObservation[] | null }) {
  const summary = useSummary(running ?? NONE);
  const count = summary.sandboxCount;
  /** `3.4 cores`, the unit apart. */
  const amount = (text: string, covered: number) => {
    const [value, unit] = covered > 0 ? text.split(' ') : ['—'];
    return { value: covered > 0 ? value : <span className={EMPTY_VALUE}>—</span>, unit };
  };
  const measured = (covered: number) => `${covered} of ${count} measured`;
  const figures = [
    {
      label: 'Running',
      value: count,
      note: `${summary.idle} idle`,
    },
    { label: 'Turns running', value: summary.activeTurns },
    {
      label: 'Tasks',
      value: summary.sessions,
      note: `on ${countOf(summary.hosts, 'server', 'servers')}`,
    },
    {
      label: 'CPU in use',
      ...amount(formatCpu(summary.cpuCores), summary.cpuCoverage),
      note: measured(summary.cpuCoverage),
    },
    {
      label: 'Memory in use',
      ...amount(formatBytes(summary.memoryBytes), summary.memoryCoverage),
      note: measured(summary.memoryCoverage),
    },
  ];
  return (
    <StatStrip label="Running sandboxes">
      {figures.map(({ label, note, ...figure }) => (
        <Stat
          key={label}
          label={label}
          {...(running ? figure : { value: <span className={EMPTY_VALUE}>—</span> })}
          note={note && (running ? note : <span>&nbsp;</span>)}
        />
      ))}
    </StatStrip>
  );
}
