'use client';

import type { ReactNode } from 'react';

import { Disclosure } from '@/components/ui/Disclosure';
import { Fact, Facts } from '@/components/ui/Facts';
import { Section } from '@/components/ui/Section';
import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { useLiveClock } from '@/lib/liveClock';
import { finiteMetric, runClock, wholeDuration } from '@/lib/metricFormat';
import { type Resource } from '@/design/colors/charts';

import { EMPTY_VALUE } from '../../console';
import { SILENT_AFTER_MS } from '../../hosts/hostState';
import { formatAge, Time } from '../../shared';
import { serverNow } from '../liveReadings';
import {
  cpuLimit,
  formatBytes,
  formatCpuLimit,
  formatDiskLimit,
  formatMemoryLimit,
  formatRate,
  sampleFreshness,
  type SandboxObservation,
} from '../present';
import { percentOf, ShareBar } from '../Share';

function terminalCount({ sandbox }: SandboxObservation, now: number) {
  const terminals = finiteMetric(sandbox.terminal_count);
  if (terminals === null) return 'Unknown';
  const observed = Date.parse(
    sandbox.terminal_count_observed_at ?? sandbox.host_last_heartbeat_at ?? '',
  );
  if (!Number.isFinite(observed)) return `${terminals}, age unknown`;
  return `${terminals}${now - observed > SILENT_AFTER_MS ? `, ${formatAge((now - observed) / 1000)}` : ''}`;
}

const lengthOf = (seconds: number | null) =>
  seconds === null || !Number.isFinite(seconds)
    ? 'Unavailable'
    : runClock(seconds * 1000, wholeDuration);

const total = (bytes: number | null | undefined, rate: number | null | undefined) =>
  finiteMetric(bytes) === null ? 'Unavailable' : `${formatBytes(bytes)}, ${formatRate(rate)}`;

function Value({ children }: { children: ReactNode }) {
  return children === 'Unavailable' || children === 'Unknown' ? (
    <span className={EMPTY_VALUE}>{children}</span>
  ) : (
    <>{children}</>
  );
}

export const Code = ({ children }: { children: ReactNode }) => (
  <span className="break-all font-mono text-[13px]">{children}</span>
);

/** `2 cores, 4 GiB memory, 10 GiB disk`. */
export const limitsSet = ({
  cpu_limit: cpu,
  memory_limit: memory,
  disk_limit_mib: disk,
}: SandboxObservation['sandbox']) =>
  `${formatCpuLimit(cpu)}, ${formatMemoryLimit(memory)} memory, ${formatDiskLimit(disk)}`;

/** Everything the server measured or said about the sandbox that the strip has no room for. */
function Readings({ observation }: { observation: SandboxObservation }) {
  const nowMs = useLiveClock();
  const { sandbox } = observation;
  const usage = sandbox.resource_usage;
  const { ageSeconds, stale } = sampleFreshness(sandbox, observation.observedAtMs, nowMs);
  const now = serverNow(observation, nowMs);
  const cpuWindow = finiteMetric(usage?.cpu_window_seconds);
  const created = Date.parse(sandbox.created_at);
  const readings: [string, ReactNode][] = [
    ['Network received', total(usage?.net_rx_bytes, usage?.net_rx_bytes_per_second)],
    ['Network sent', total(usage?.net_tx_bytes, usage?.net_tx_bytes_per_second)],
    ['Disk read', total(usage?.io_read_bytes, usage?.io_read_bytes_per_second)],
    ['Disk written', total(usage?.io_write_bytes, usage?.io_write_bytes_per_second)],
    ['Processes', finiteMetric(usage?.pids) ?? 'Unavailable'],
    ['Terminals', terminalCount(observation, now)],
    ['Operations under way', sandbox.active_operation_count],
    [
      'CPU measured over',
      cpuWindow === null
        ? 'Unavailable'
        : `${cpuWindow.toLocaleString('en-US', { maximumFractionDigits: 3 })} s`,
    ],
    [
      'Reading’s age',
      usage ? `${lengthOf(ageSeconds)}${stale ? ', too old to count' : ''}` : 'Unavailable',
    ],
    ['Sampled', <Time key="sampled" value={usage?.sampled_at} seconds />],
    ['Received', <Time key="received" value={usage?.received_at} seconds />],
    ['Memory limit reported', formatBytes(usage?.memory_limit_bytes)],
    ['Limits set', limitsSet(sandbox)],
    ['Sandbox’s age', lengthOf((now - created) / 1000)],
    ['Container name', <Code key="name">{sandbox.container_name}</Code>],
    [
      'Container ID',
      sandbox.container_id ? <Code key="id">{sandbox.container_id}</Code> : 'Unavailable',
    ],
  ];
  return (
    <Facts label="More readings" look="columns">
      {readings.map(([label, value]) => (
        <Fact key={label} label={label}>
          <Value>{value}</Value>
        </Fact>
      ))}
    </Facts>
  );
}

/** `8s ago`, in the words over the strip, live. */
function ReadAt({ observation }: { observation: SandboxObservation }) {
  const [age, stale] = useLiveClock((nowMs) => {
    const read = sampleFreshness(observation.sandbox, observation.observedAtMs, nowMs);
    return `${read.ageSeconds === null ? '' : formatAge(read.ageSeconds)}|${read.stale ? 1 : ''}`;
  }).split('|');
  return (
    <p className={`text-xs ${age && stale ? 'text-status-warning' : 'text-muted'}`}>
      {age ? `Read ${age}` : 'No reading'}
    </p>
  );
}

function Share({
  label,
  share,
  of = 'cpu',
  amount,
}: {
  label: string;
  of?: Resource;
  share: number | null;
  /** Under the bar: how much of what. */
  amount: string;
}) {
  return (
    <Stat
      label={label}
      value={share === null ? <span className={EMPTY_VALUE}>—</span> : percentOf(share)}
      unit={share === null ? undefined : '%'}
      note={
        <>
          <ShareBar share={share} of={of} className="mb-1.5 mt-1 block w-4/5" />
          {amount}
        </>
      }
    />
  );
}

/** `2.48 of 4 cores`; the two numbers that a percentage is of. */
function cpuAmount(cores: number | null, limit: string): string {
  return cores === null ? 'No reading' : `${cores.toFixed(2)} of ${formatCpuLimit(limit)}`;
}

/** What the sandbox uses, as its server last measured it. */
export function SandboxNow({ observation }: { observation: SandboxObservation }) {
  const { sandbox } = observation;
  const usage = sandbox.resource_usage;
  const cores = finiteMetric(usage?.cpu_cores);
  const memory = finiteMetric(usage?.memory_bytes);
  const allowed = finiteMetric(usage?.memory_limit_bytes);
  const cpus = cpuLimit(sandbox.cpu_limit);
  return (
    <Section
      title="Now"
      about="CPU is the cores in use between two samples. Memory leaves out inactive file cache. Network and disk count from the start of the container, with the rate between the last two samples."
      actions={<ReadAt observation={observation} />}
    >
      <div className="pt-2">
        <StatStrip label="Now">
          <Share
            label="CPU"
            share={cores === null || !cpus ? null : cores / cpus}
            amount={cpuAmount(cores, sandbox.cpu_limit)}
          />
          <Share
            label="Memory"
            of="memory"
            share={memory === null || !allowed ? null : memory / allowed}
            amount={
              memory === null
                ? 'No reading'
                : `${formatBytes(memory)} of ${allowed === null ? formatMemoryLimit(sandbox.memory_limit) : formatBytes(allowed)}`
            }
          />
          <Share
            label="Disk"
            share={null}
            amount={
              sandbox.disk_limit_mib === 0
                ? 'Use not measured, no limit'
                : `Use not measured, ${formatDiskLimit(sandbox.disk_limit_mib).replace(' disk', '')} limit`
            }
          />
        </StatStrip>
      </div>
      <Disclosure
        summary={
          <>
            <span className="font-medium text-foreground">More readings</span>
            <span className="ml-auto text-xs text-muted">Network, disk, processes, times</span>
          </>
        }
        className="mt-5"
        summaryClassName="!w-full border-b border-border/60 py-3 text-sm"
      >
        <Readings observation={observation} />
      </Disclosure>
    </Section>
  );
}
