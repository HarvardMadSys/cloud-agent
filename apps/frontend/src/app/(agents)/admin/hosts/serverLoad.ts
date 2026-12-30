// What the server inventory says about one server's load: turns running
// against its limit, and the CPU and memory of the machine behind it. The
// details panel holds the full reading; this is the one line a list is read by.

import type { AgentRunnerHost } from '@/lib/api/admin';

import {
  concurrencyFacts,
  cpuCell,
  executionSlotsCell,
  formatPercent,
  groupCapacityFacts,
  memoryCell,
} from './capacity';
import { isReporting } from './format';

/** One measured share of a whole: its text, and the share when it was measured. */
export interface LoadCell {
  text: string;
  /** From 0 to 1, or null when nothing was measured. */
  share: number | null;
  title: string | null;
}

/** From this share on, a machine has little CPU or memory left for another sandbox. */
export const HIGH_SHARE = 0.8;

export interface ServerLoad {
  /** `limit` is null where a host has none. */
  slots: { text: string; title: string | null; running: number; limit: number | null };
  cpu: LoadCell;
  memory: LoadCell;
  /** The reading is older than the page calls current. */
  stale: boolean;
}

function slotsOf(hosts: AgentRunnerHost[]): ServerLoad['slots'] {
  const facts = hosts.map((host) => concurrencyFacts(host));
  const running = facts.reduce((total, fact) => total + fact.running, 0);
  const limits = facts.map((fact) => fact.enforced);
  const notes = hosts
    .map((host) => executionSlotsCell(host))
    .map((cell) => cell.title ?? cell.note);
  const limit = limits.every((each): each is number => each !== null)
    ? limits.reduce((total, each) => total + each, 0)
    : null;
  return {
    text: limit === null ? `${running} in use` : `${running} / ${limit}`,
    running,
    limit,
    title: hosts.length === 1 ? notes[0] : null,
  };
}

/**
 * The load of one inventory row. `machines` holds the row's enrollments, one
 * list per physical machine. A row of several machines shows the busiest one's
 * CPU and memory, since one machine's share is not another's.
 */
export function serverLoad(machines: AgentRunnerHost[][], elapsedMs = 0): ServerLoad | null {
  const reporting = machines
    .map((members) => members.filter((member) => member.status !== 'disabled'))
    .filter((members) => members.length > 0);
  if (reporting.length === 0) return null;
  const facts = reporting.map((members) => groupCapacityFacts(members, elapsedMs));
  const busiest = (read: (index: number) => number | null | undefined) =>
    facts.reduce(
      (best, _fact, index) => ((read(index) ?? -1) > (read(best) ?? -1) ? index : best),
      0,
    );
  const several = reporting.length > 1 ? ` The busiest of ${reporting.length} machines.` : '';
  const byCpu = facts[busiest((index) => facts[index].capacity?.cpu_percent)];
  const byMemory = facts[busiest((index) => facts[index].capacity?.memory_used_percent)];
  const cpu = cpuCell(byCpu.capacity);
  const memory = memoryCell(byMemory.capacity);
  const cpuPercent = byCpu.capacity?.cpu_percent ?? null;
  const memoryPercent = byMemory.capacity?.memory_used_percent ?? null;
  return {
    slots: slotsOf(reporting.flat()),
    cpu: {
      text: cpu.text,
      share: cpuPercent === null ? null : cpuPercent / 100,
      title: cpu.title === null ? null : `${cpu.title}${several}`,
    },
    memory: {
      text: formatPercent(memoryPercent) ?? memory.text,
      share: memoryPercent === null ? null : memoryPercent / 100,
      title: [memoryPercent === null ? null : `${memory.text}.`, memory.title, several.trim()]
        .filter(Boolean)
        .join(' '),
    },
    stale: facts.some((fact) => fact.stale),
  };
}

/**
 * How many turns the servers run at once; null when one has not said. One that stopped reporting
 * counts only while it has turns, which are among those said to be running.
 */
export function turnsAtOnce(hosts: AgentRunnerHost[]): number | null {
  return hosts
    .filter((host) => isReporting(host) || host.slots_used > 0)
    .map((host) => concurrencyFacts(host).enforced)
    .reduce((sum, limit) => (sum === null || limit === null ? null : sum + limit), 0);
}
