'use client';

import { useMemo } from 'react';

import { Stat, StatStrip } from '@/components/ui/StatStrip';
import type { AdminOverview } from '@/lib/api/adminOverview';
import { useLiveClock } from '@/lib/liveClock';
import { finiteMetric } from '@/lib/metricFormat';

import { EMPTY_VALUE } from '../console';
import { NO_READING, turnsNow } from '../Figure';
import { RUNNING_HREF } from '../overview/present';
import { countOf } from '../shared';
import type { PartRead } from '../useAdminRead';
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
function useSummary(running: SandboxObservation[], silent: ReadonlyMap<string, string>) {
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
        held = { expired, summary: summarizeSandboxes(running, nowMs, silent) };
      return held.summary;
    };
  }, [running, deadlines, silent]);
  return useLiveClock(read);
}

const NONE: SandboxObservation[] = [];
const NONE_SILENT: ReadonlyMap<string, string> = new Map();

/** With three digits at least, so that a large total keeps its unit beside it on a narrow page. */
function shortened(value: string): string {
  const amount = Number(value);
  if (!(amount >= 10)) return value;
  return String(Number(amount.toFixed(amount >= 100 ? 0 : 1)));
}

/** With the place of its note. */
const UNREAD = { value: <span className={EMPTY_VALUE}>—</span>, note: <span>&nbsp;</span> };

/**
 * The turns that are recorded as running, which is what the Overview says and Activity lists. One
 * whose server has gone silent is among them until it is given up, and in no sandbox's own count.
 */
function TurnsRunning({ overview: { data, error } }: { overview: PartRead<AdminOverview> }) {
  if (data) return <Stat label={TURNS} href={RUNNING_HREF} {...turnsNow(data.turns, null)} />;
  return <Stat label={TURNS} {...(error === null ? UNREAD : NO_READING)} />;
}
const TURNS = 'Turns running';

/**
 * The running sandboxes in five figures, whatever the list under them shows. Those removed from the
 * list are left out. Until they are read each figure is a dash, with its note's line kept.
 */
export function SandboxFigures({
  running,
  silent = NONE_SILENT,
  overview,
}: {
  running: SandboxObservation[] | null;
  /** The turns now, as the Overview counts them. */
  overview: PartRead<AdminOverview>;
  /** The hosts that have stopped answering. */
  silent?: ReadonlyMap<string, string>;
}) {
  const summary = useSummary(running ?? NONE, silent);
  const count = summary.sandboxCount;
  /** `3.4 cores`, the unit apart, and the whole amount on hover where the figure is shortened. */
  const amount = (text: string, covered: number) => {
    if (covered === 0) return { value: <span className={EMPTY_VALUE}>—</span> };
    const [value, unit] = text.split(' ');
    return { value: <span title={text}>{shortened(value)}</span>, unit };
  };
  const measured = (covered: number) => `${covered} of ${count} measured`;
  const figures = [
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
    // A number and its unit stay on one line.
    <div className="[&_dt+dd]:whitespace-nowrap">
      <StatStrip label="Running sandboxes">
        <Stat
          label="Running"
          {...(running ? { value: count, note: `${summary.idle} idle` } : UNREAD)}
        />
        <TurnsRunning overview={overview} />
        {figures.map(({ label, ...figure }) => (
          <Stat key={label} label={label} {...(running ? figure : UNREAD)} />
        ))}
      </StatStrip>
    </div>
  );
}
