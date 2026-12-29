'use client';

import { RowLine } from '@/components/features/admin/list/ListTable';
import { useLiveClock } from '@/lib/liveClock';
import { finiteMetric } from '@/lib/metricFormat';

import { EMPTY_VALUE } from '../console';
import { formatAge } from '../shared';
import { Share } from './Share';
import { formatBytes, formatCpu, sampleFreshness, type SandboxObservation } from './present';

/** How long a server may be silent before what it said last is old. */
export const STALE_HEARTBEAT_MS = 90_000;

/** The server's clock now, from when it answered and the time on this page since. */
export function serverNow(observation: SandboxObservation, nowMs: number): number {
  return (
    Date.parse(observation.serverObservedAt ?? '') + Math.max(0, nowMs - observation.observedAtMs)
  );
}

/** `42m`, `3h`, `12d`: an age in one unit, for a narrow column. */
const shortAge = (seconds: number) => formatAge(seconds).replace(' ago', '');

const hasContainer = (state: string) => !['stopped', 'cold', 'lost'].includes(state);

/** How long the server of a sandbox that should run has said nothing; null while it answers. */
export function silentFor(observation: SandboxObservation, nowMs: number): number | null {
  const { sandbox } = observation;
  if (!hasContainer(sandbox.state) || sandbox.deletion_state === 'deleted') return null;
  const silent = serverNow(observation, nowMs) - Date.parse(sandbox.host_last_heartbeat_at ?? '');
  if (Number.isNaN(silent)) return sandbox.host_last_heartbeat_at ? null : Infinity;
  return silent > STALE_HEARTBEAT_MS ? silent : null;
}

/** Once the server has stopped answering: under its name, or `apart` from it on a phone. */
export function SilentServer({
  observation,
  apart = false,
}: {
  observation: SandboxObservation;
  apart?: boolean;
}) {
  const line = useLiveClock((nowMs) => {
    const silent = silentFor(observation, nowMs);
    if (silent === null) return null;
    const word = apart ? 'Server silent' : 'Silent';
    return Number.isFinite(silent) ? `${word} ${shortAge(silent / 1000)}` : word;
  });
  return line ? <RowLine className="!text-status-warning">{line}</RowLine> : null;
}

function StaleSample({ observation }: { observation: SandboxObservation }) {
  const line = useLiveClock((nowMs) => {
    const { stale, ageSeconds } = sampleFreshness(
      observation.sandbox,
      observation.observedAtMs,
      nowMs,
    );
    if (!stale) return null;
    return ageSeconds === null ? 'Age unknown' : `Read ${formatAge(ageSeconds)}`;
  });
  return line ? <RowLine className="!text-status-warning">{line}</RowLine> : null;
}

/** The CPU cores a sandbox may use; null where its limit is no number. */
export function cpuLimit(limit: string): number | null {
  return limit.trim() ? finiteMetric(Number(limit)) : null;
}

/** What a sandbox uses of its CPU or its memory, with the amounts on hover. */
export function UsageCell({
  observation,
  of,
}: {
  observation: SandboxObservation;
  of: 'cpu' | 'memory';
}) {
  const { sandbox } = observation;
  const usage = sandbox.resource_usage;
  const cpu = of === 'cpu';
  const value = finiteMetric(cpu ? usage?.cpu_cores : usage?.memory_bytes);
  if (value === null) return <span className={EMPTY_VALUE}>No reading</span>;
  const limit = cpu ? cpuLimit(sandbox.cpu_limit) : finiteMetric(usage?.memory_limit_bytes);
  const amount = cpu ? formatCpu(value) : formatBytes(value);
  const allowed = cpu
    ? `${sandbox.cpu_limit} cores`
    : limit === null
      ? `${sandbox.memory_limit} configured`
      : formatBytes(limit);
  return (
    <>
      <span title={`${amount} of ${allowed}`} className="whitespace-nowrap">
        {limit ? <Share share={value / limit} /> : amount}
      </span>
      <StaleSample observation={observation} />
    </>
  );
}
