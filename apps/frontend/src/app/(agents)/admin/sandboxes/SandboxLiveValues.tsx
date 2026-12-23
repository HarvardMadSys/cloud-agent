'use client';

import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { useMemo, type ComponentProps, type ReactNode } from 'react';
import { Fact, Facts } from '@/components/ui/Facts';
import { EMPTY_VALUE, FINE_PRINT, Meter } from '../console';
import { DATA_TD, NUMERIC } from '@/components/ui/dataTable';
import { countOf } from '../hosts/format';
import { ago, Time, timeTitle } from '../shared';
import {
  finiteMetric,
  formatBytes,
  formatCpu,
  formatDiskLimit,
  formatDuration,
  formatRate,
  sampleFreshness,
  STALE_RESOURCE_SECONDS,
  summarizeSandboxes,
  type SandboxObservation,
} from './present';
import { SandboxManagement } from './SandboxManagement';
import { BatchSandboxManagement } from './BatchSandboxManagement';
import { useSandboxClock } from './sandboxClock';

const STALE_HEARTBEAT_MS = 90_000;

function serverNow(observation: SandboxObservation, nowMs: number) {
  return (
    Date.parse(observation.serverObservedAt ?? '') + Math.max(0, nowMs - observation.observedAtMs)
  );
}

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

export function ResourceSampleAge({ observation }: { observation: SandboxObservation }) {
  const label = useSandboxClock((nowMs) => {
    const freshness = sampleFreshness(observation.sandbox, observation.observedAtMs, nowMs);
    return `${freshness.stale ? 'Stale sample' : 'Sample'} · ${formatDuration(freshness.ageSeconds)} old`;
  });
  return (
    <span
      className={`block whitespace-nowrap text-xs ${label.startsWith('Stale') ? 'text-status-warning' : 'text-secondary'}`}
    >
      {label}
    </span>
  );
}

export function SandboxAgeCell({
  observation,
  value,
  heartbeat = false,
}: {
  observation: SandboxObservation;
  value: string | null;
  heartbeat?: boolean;
}) {
  const display = useSandboxClock((nowMs) => {
    const now = serverNow(observation, nowMs);
    const time = Date.parse(value ?? '');
    const label = heartbeat && !Number.isFinite(time) ? 'Unknown' : ago(value, now);
    return (
      label + (heartbeat && Number.isFinite(time) && now - time > STALE_HEARTBEAT_MS ? '\\0' : '')
    );
  });
  const stale = display.endsWith('\\0');
  return (
    <td
      className={`${DATA_TD} ${NUMERIC} whitespace-nowrap text-secondary`}
      title={timeTitle(value)}
    >
      {stale ? display.slice(0, -2) : display}
      {stale && <span className="block text-xs text-status-warning">Stale</span>}
    </td>
  );
}

export function LiveSandboxManagement(
  props: Omit<ComponentProps<typeof SandboxManagement>, 'nowMs'>,
) {
  const nowMs = useSandboxClock();
  return <SandboxManagement {...props} nowMs={nowMs} />;
}

export function LiveBatchSandboxManagement(
  props: Omit<ComponentProps<typeof BatchSandboxManagement>, 'nowMs'>,
) {
  const nowMs = useSandboxClock((now) => (props.selected.length > 0 ? now : 0));
  return <BatchSandboxManagement {...props} nowMs={nowMs} />;
}

/** The headline figures. Until the list is read each is a dash, in the place its figure takes. */
export function FleetSummary({
  sandboxes,
  shown = sandboxes ?? [],
  mixed = false,
}: {
  sandboxes: SandboxObservation[] | null;
  /** The rows the list below shows after its search and filters. */
  shown?: SandboxObservation[];
  /** The list may hold sandboxes that are not running, so the line about them keeps its place. */
  mixed?: boolean;
}) {
  const running = useMemo(
    () => (sandboxes ?? []).filter(({ sandbox }) => sandbox.state === 'running'),
    [sandboxes],
  );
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
  const readSummary = useMemo(() => {
    let held: { expired: number; summary: ReturnType<typeof summarizeSandboxes> } | undefined;
    return (nowMs: number) => {
      const expired = expiredCount(deadlines, nowMs);
      if (!held || held.expired !== expired) {
        held = { expired, summary: summarizeSandboxes(running, nowMs) };
      }
      return held.summary;
    };
  }, [running, deadlines]);
  const summary = useSandboxClock(readSummary);
  const cards = [
    { label: 'Running sandboxes', value: summary.sandboxCount },
    { label: 'Active turns', value: summary.activeTurns },
    { label: 'Sessions', value: summary.sessions },
    { label: 'Hosts', value: summary.hosts },
    {
      label: 'Measured CPU',
      value: formatCpu(summary.cpuCoverage > 0 ? summary.cpuCores : null),
      coverage: summary.cpuCoverage,
    },
    {
      label: 'Measured memory',
      value: formatBytes(summary.memoryCoverage > 0 ? summary.memoryBytes : null),
      coverage: summary.memoryCoverage,
    },
  ];
  // The figures count running sandboxes only; beside a list that holds stopped
  // or lost ones too, "Hosts 0" would read as wrong without this line.
  const others = shown.filter(({ sandbox }) => sandbox.state !== 'running').length;
  return (
    <div className="flex flex-col gap-3">
      <StatStrip label="Sandbox fleet summary">
        {cards.map(({ label, value, coverage }) => (
          <Stat
            key={label}
            label={label}
            value={
              sandboxes ? <Figure text={String(value)} /> : <span className={EMPTY_VALUE}>—</span>
            }
            note={
              coverage !== undefined ? (
                // Two lines, since how many it takes changes with the counts.
                <span className={`block min-h-10 ${sandboxes ? '' : 'invisible'}`}>
                  {`${coverage} / ${countOf(summary.sandboxCount, 'sandbox', 'sandboxes')} · fresh samples only`}
                </span>
              ) : undefined
            }
          />
        ))}
      </StatStrip>
      {(mixed || others > 0) && (
        <p className={`${FINE_PRINT} ${others > 0 ? '' : 'invisible'}`}>
          These figures count running sandboxes only; the list below also shows {others}{' '}
          {others === 1 ? 'sandbox that is' : 'sandboxes that are'} not running.
        </p>
      )}
    </div>
  );
}

/** A headline figure with its unit, such as "3.42 cores", the unit in small type. */
function Figure({ text }: { text: string }) {
  const [amount, unit] = /^[\d.,]+ \S+$/.test(text) ? text.split(' ') : [text, ''];
  if (!unit) return <>{amount}</>;
  return (
    <>
      {amount} <span className="text-xs font-normal tracking-normal text-secondary">{unit}</span>
    </>
  );
}

/**
 * A measured value with a thin bar for its share of the limit. The bar is
 * decoration; the meter a screen reader finds carries the same share.
 */
export function ResourceCell({
  value,
  limit,
  formatted,
  label,
}: {
  value: number | null | undefined;
  limit: number | null | undefined;
  formatted: string;
  label: string;
}) {
  const amount = finiteMetric(value);
  const ceiling = finiteMetric(limit);
  const measured = amount !== null && ceiling !== null && ceiling > 0;
  return (
    <div>
      <span className="flex items-center gap-2 whitespace-nowrap">
        {measured && <Meter share={amount / ceiling} className="w-10" />}
        <span className="tabular-nums text-foreground">{formatted}</span>
      </span>
      {measured && (
        <>
          <meter
            min={0}
            max={ceiling}
            value={Math.min(amount, ceiling)}
            aria-label={label}
            className="sr-only"
          />
          <span className="block whitespace-nowrap text-xs tabular-nums text-muted">
            {Math.round((amount / ceiling) * 100)}% of limit
          </span>
        </>
      )}
    </div>
  );
}

function sandboxAge(createdAt: string | null, now: number) {
  const created = Date.parse(createdAt ?? '');
  return Number.isFinite(created)
    ? formatDuration(Math.max(0, now - created) / 1000)
    : 'Unavailable';
}

function terminalCount({ sandbox }: SandboxObservation, now: number) {
  const terminals = finiteMetric(sandbox.terminal_count);
  if (terminals === null) return 'Unknown';
  const observed = Date.parse(
    sandbox.terminal_count_observed_at ?? sandbox.host_last_heartbeat_at ?? '',
  );
  if (!Number.isFinite(observed)) return `${terminals} · Freshness unknown`;
  return `${terminals}${now - observed > STALE_HEARTBEAT_MS ? ' · Stale count' : ''}`;
}

export function SandboxDetails({
  id,
  observation,
}: {
  id: string;
  observation: SandboxObservation;
}) {
  const nowMs = useSandboxClock();
  const { sandbox, observedAtMs } = observation;
  const usage = sandbox.resource_usage;
  const freshness = sampleFreshness(sandbox, observedAtMs, nowMs);
  const observedNow = serverNow(observation, nowMs);
  const cpuWindow = finiteMetric(usage?.cpu_window_seconds);
  const stats: [string, ReactNode][] = [
    [
      'Network received',
      `${formatBytes(usage?.net_rx_bytes)} total · ${formatRate(usage?.net_rx_bytes_per_second)}`,
    ],
    [
      'Network sent',
      `${formatBytes(usage?.net_tx_bytes)} total · ${formatRate(usage?.net_tx_bytes_per_second)}`,
    ],
    [
      'Disk read',
      `${formatBytes(usage?.io_read_bytes)} total · ${formatRate(usage?.io_read_bytes_per_second)}`,
    ],
    [
      'Disk written',
      `${formatBytes(usage?.io_write_bytes)} total · ${formatRate(usage?.io_write_bytes_per_second)}`,
    ],
    ['Processes', finiteMetric(usage?.pids) ?? 'Unavailable'],
    [
      'CPU measurement window',
      cpuWindow === null
        ? 'Unavailable'
        : `${cpuWindow.toLocaleString('en-US', { maximumFractionDigits: 3 })}s`,
    ],
    [
      'Sample age',
      usage
        ? `${formatDuration(freshness.ageSeconds)}${freshness.stale ? ' · Stale' : ' · Fresh'}`
        : 'Unavailable',
    ],
    ['Sampled at', <Time key="sampled" value={usage?.sampled_at} />],
    ['Received at', <Time key="received" value={usage?.received_at} />],
    ['Sandbox age', sandboxAge(sandbox.created_at, observedNow)],
    ['Sessions / capacity', `${sandbox.member_count} / ${sandbox.resident_slot_capacity}`],
    ['Terminals', terminalCount(observation, observedNow)],
    ['Active operations', sandbox.active_operation_count],
    ['Idle timeout', <Time key="idle" value={sandbox.idle_deadline} />],
    ['Last activity', <Time key="last-activity" value={sandbox.last_activity_at} />],
    ['Execution profile', sandbox.execution_profile],
    [
      'Configured limits',
      `${sandbox.cpu_limit} CPU · ${sandbox.memory_limit} memory · ${formatDiskLimit(sandbox.disk_limit_mib)}`,
    ],
    ['Reported memory limit', formatBytes(usage?.memory_limit_bytes)],
    ['Container ID', sandbox.container_id ?? 'Unavailable'],
  ];
  return (
    <div
      id={id}
      role="region"
      aria-label={`Stats for ${sandbox.title ?? sandbox.origin_thread_id}`}
    >
      <p
        className={`mb-1 text-xs leading-5 ${usage && freshness.stale ? 'text-status-warning' : 'text-secondary'}`}
      >
        {usage
          ? `Container metrics from Docker stats${freshness.stale ? ' · stale values are excluded from fleet totals' : ''}. Network and disk I/O are cumulative counters, with rates from consecutive samples.`
          : 'Resource usage is unavailable until the host reports a container sample.'}
      </p>
      <Facts look="columns">
        {stats.map(([label, value]) => (
          <Fact key={label} label={label}>
            {value === 'Unavailable' || value === 'Unknown' ? (
              <span className={EMPTY_VALUE}>{value}</span>
            ) : (
              value
            )}
          </Fact>
        ))}
      </Facts>
    </div>
  );
}
