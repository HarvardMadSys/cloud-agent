import type { AdminSandbox } from '@/lib/api/adminSandboxes';
import { amountInWords } from '@/lib/amounts';
import { finiteMetric, formatBinaryBytes } from '@/lib/metricFormat';

import { isIdle } from './sandboxKinds';

export const STALE_RESOURCE_SECONDS = 90;

/** Each row keeps its own monotonic page receipt time through pagination. */
export interface SandboxObservation {
  sandbox: AdminSandbox;
  observedAtMs: number;
  serverObservedAt?: string;
}

export function formatBytes(value: number | null | undefined): string {
  return formatBinaryBytes(value) ?? 'Unavailable';
}

export function formatCpu(value: number | null | undefined): string {
  const amount = finiteMetric(value);
  return amount === null ? 'Unavailable' : `${amount.toFixed(2)} cores`;
}

type SandboxDeletionStatus = 'pending' | 'deleted' | 'failed';

/**
 * Where an administrator's deletion of a sandbox stands, or null when none was requested.
 * A request whose automatic retries stopped waits for an administrator, as a failed one does.
 */
export function deletionStatus(sandbox: AdminSandbox): SandboxDeletionStatus | null {
  const state = sandbox.deletion_state;
  if (state === 'none') return null;
  if (state === 'deleted' || state === 'failed') return state;
  return sandbox.deletion_retry_exhausted_at ? 'failed' : 'pending';
}

export function formatDiskLimit(value: number): string {
  if (value === 0) return 'No disk quota';
  const amount = finiteMetric(value);
  if (amount === null) return 'Unavailable disk quota';
  return `${amountInWords(amount, 'MiB')} disk`;
}

const DOCKER_UNITS: Record<string, string> = { k: 'KiB', m: 'MiB', g: 'GiB' };

/** Docker's `4096m` as `4 GiB`. */
export function formatMemoryLimit(limit: string): string {
  const [, count, unit] = /^(\d+(?:\.\d+)?)([kmg])$/i.exec(limit) ?? [];
  return unit ? amountInWords(Number(count), DOCKER_UNITS[unit.toLowerCase()]) : limit;
}

/** The CPU cores a sandbox may use; null where its limit is no number. */
export function cpuLimit(limit: string): number | null {
  return limit.trim() ? finiteMetric(Number(limit)) : null;
}

export function formatCpuLimit(limit: string): string {
  const cores = cpuLimit(limit);
  return cores === null ? limit : amountInWords(cores, 'cores');
}

export function formatRate(value: number | null | undefined): string {
  return finiteMetric(value) === null ? 'Unavailable' : `${formatBytes(value)}/s`;
}

export function sampleFreshness(sandbox: AdminSandbox, observedAtMs: number, nowMs: number) {
  const usage = sandbox.resource_usage;
  const initialAge = finiteMetric(usage?.age_seconds);
  const ageSeconds =
    initialAge === null ? null : initialAge + Math.max(0, nowMs - observedAtMs) / 1000;
  return {
    ageSeconds,
    stale: !usage || ageSeconds === null || usage.stale || ageSeconds > STALE_RESOURCE_SECONDS,
  };
}

export function summarizeSandboxes(
  observations: SandboxObservation[],
  nowMs: number,
  /** The hosts that have stopped answering, whose sandboxes are not known to be idle. */
  silent?: { has: (host: string) => boolean },
) {
  const summary = {
    sandboxCount: observations.length,
    idle: 0,
    sessions: 0,
    hosts: new Set<string>(),
    cpuCores: 0,
    memoryBytes: 0,
    cpuCoverage: 0,
    memoryCoverage: 0,
    sampleCoverage: 0,
  };
  for (const { sandbox, observedAtMs } of observations) {
    if (isIdle(sandbox) && !silent?.has(sandbox.host)) summary.idle += 1;
    summary.sessions += finiteMetric(sandbox.member_count) ?? 0;
    summary.hosts.add(sandbox.host);
    if (sampleFreshness(sandbox, observedAtMs, nowMs).stale) continue;
    summary.sampleCoverage += 1;
    const cpu = finiteMetric(sandbox.resource_usage?.cpu_cores);
    if (cpu !== null) {
      summary.cpuCores += cpu;
      summary.cpuCoverage += 1;
    }
    const memory = finiteMetric(sandbox.resource_usage?.memory_bytes);
    if (memory !== null) {
      summary.memoryBytes += memory;
      summary.memoryCoverage += 1;
    }
  }
  return { ...summary, hosts: summary.hosts.size };
}
