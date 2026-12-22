// One physical server's retained-sandbox count, merged across the enrollment
// rows that share its `labels.physical_host`, for the Servers table and its
// expanded panel.
//
// The rules stated at the top of `capacity.ts` hold here. The one this module
// enforces is that counts from two sources are added only when they are
// provably disjoint.

import type {
  AgentHostCapacity,
  AgentHostCapacityInventory,
  AgentRunnerHost,
  CapacityInventoryStatus,
} from '@/lib/api/admin';

import { isReporting } from './format';

/** Fixed vocabulary of Docker states outside running and exited. */
const OTHER_CONTAINER_STATES = ['created', 'paused', 'restarting', 'removing', 'dead'] as const;

/**
 * Operator-facing text for the bounded reason identifiers a runner may send.
 *
 * The identifiers are a fixed vocabulary on the wire; these are the sentences
 * the page may show. An unknown one is shown as itself, because a reason the
 * client cannot translate is still better than no reason at all.
 */
const REASON_LABELS: Record<string, string> = {
  namespace_unset: 'This runner has no sandbox namespace configured',
  unknown_state: 'A container reported a state outside the fixed vocabulary',
  docker_timeout: 'The Docker container listing timed out',
  duplicate_sandbox_id: 'One sandbox id was seen on two containers',
  sources_not_summed: 'Two sources cannot be proven to describe the same Docker host',
  source_stale: 'An expired observation is excluded from the current count',
  inventory_not_reported: 'At least one enrollment on this server reported no inventory',
};

export function reasonLabel(reason: string): string {
  return REASON_LABELS[reason] ?? reason;
}

/** One contributing enrollment, as the expanded panel lists it. */
export interface SandboxSourceLine {
  host: string;
  namespace: string | null;
  status: CapacityInventoryStatus;
  /** `3 running · 7 stopped · 1 paused`, or `Not counted`. */
  counts: string;
  /** ISO-8601 UTC of the observation behind this line, or null. */
  sampledAt: string | null;
  reason: string | null;
  duplicateSandboxId: boolean;
}

export interface SandboxSummary {
  /** The cell's text: a total, a lower bound, per-environment counts, or a state. */
  text: string;
  /** True when `text` is not a complete total for this server. */
  partial: boolean;
  /** Bounded identifiers behind a partial or unavailable result. */
  reasons: string[];
  /** A sentence explaining a client-side decision the reasons cannot state. */
  explanation: string | null;
  /** Every contributing enrollment, newest first, for the expanded panel. */
  perSource: SandboxSourceLine[];
  /**
   * The enrollments whose counts are inside `text`. Empty when nothing was
   * counted, which is what tells the caller that a number on screen is a last
   * observation rather than a current total.
   */
  contributingHosts: string[];
  /**
   * True when every report behind `text` is stale: the number is the last
   * thing measured, and the caller must not draw it as the current count.
   */
  staleOnly: boolean;
  /**
   * True when this server's coverage is incomplete because an observation has
   * expired — either the counts shown are themselves the last observation, or
   * an environment this server holds is no longer being reported on. A stale
   * report that a current one already covers is neither: it is a superseded
   * duplicate of the same Docker host, not something missing.
   */
  stale: boolean;
}

interface Tally {
  running: number;
  stopped: number;
  other: Record<string, number>;
}

interface InventoryReport {
  host: string;
  capacity: AgentHostCapacity;
  inventory: AgentHostCapacityInventory;
}

/** One server's reports, sorted into the groups the merging rules name. */
interface ServerReports {
  /** Every report as the expanded panel lists it, newest first. */
  perSource: SandboxSourceLine[];
  /** Reporting enrollments that have sent no observation yet. */
  unreported: number;
  /** Reports whose observation has expired. */
  stale: InventoryReport[];
  /** The newest current report of each named namespace, newest first. */
  contributing: InventoryReport[];
  /** Current reports that name no namespace. */
  unscoped: InventoryReport[];
  /** Expired reports that no current report proves to describe the same host. */
  missing: InventoryReport[];
  /** Bounded reason identifiers, in the order they were found. */
  reasons: Set<string>;
}

function emptyTally(): Tally {
  return { running: 0, stopped: 0, other: {} };
}

/**
 * Counts a report is willing to stand behind.
 *
 * A null count contributes nothing, which makes the sum a lower bound rather
 * than a wrong total — the caller marks it partial for exactly that reason.
 */
function tallyOf(inventory: AgentHostCapacityInventory): Tally {
  const tally = emptyTally();
  tally.running += inventory.running ?? 0;
  tally.stopped += inventory.stopped ?? 0;
  for (const state of OTHER_CONTAINER_STATES) {
    tally.other[state] = inventory.other_states?.[state] ?? 0;
  }
  return tally;
}

function addTally(into: Tally, from: Tally): void {
  into.running += from.running;
  into.stopped += from.stopped;
  for (const state of OTHER_CONTAINER_STATES) {
    into.other[state] = (into.other[state] ?? 0) + (from.other[state] ?? 0);
  }
}

/** `3 running · 7 stopped · 1 paused`; zero states are left out, running and
 * stopped are always named. */
function countPhrase(tally: Tally): string {
  const parts = [`${tally.running} running`, `${tally.stopped} stopped`];
  for (const state of OTHER_CONTAINER_STATES) {
    const count = tally.other[state] ?? 0;
    if (count > 0) parts.push(`${count} ${state}`);
  }
  return parts.join(' · ');
}

function tallyTotal(tally: Tally): number {
  let total = tally.running + tally.stopped;
  for (const state of OTHER_CONTAINER_STATES) total += tally.other[state] ?? 0;
  return total;
}

export function observedAtMs(capacity: AgentHostCapacity): number {
  const sampled = Date.parse(capacity.sampled_at);
  return Number.isFinite(sampled) ? sampled : 0;
}

/**
 * Whether a current report proves an expired one measured the same host.
 *
 * Both halves of the identity are required, and the failure direction is
 * deliberate: when they cannot be established the expired report is *not*
 * covered, so the row keeps saying its coverage is incomplete. Assuming
 * sameness would let a machine that has stopped reporting disappear into a
 * neighbour's namespace.
 */
function provesSameHost(expired: InventoryReport, current: InventoryReport): boolean {
  const namespace = expired.inventory.namespace?.trim() ?? '';
  if (namespace === '') return false;
  if ((current.inventory.namespace?.trim() ?? '') !== namespace) return false;
  const bootId = expired.capacity.linux_boot_id;
  return bootId !== null && bootId !== undefined && bootId === current.capacity.linux_boot_id;
}

/** The later report of two, by sampled instant, then by receipt. */
function isNewer(candidate: InventoryReport, existing: InventoryReport): boolean {
  const bySample = observedAtMs(candidate.capacity) - observedAtMs(existing.capacity);
  if (bySample !== 0) return bySample > 0;
  return Date.parse(candidate.capacity.received_at) > Date.parse(existing.capacity.received_at);
}

/** Every count slot of a report, whether or not the report filled it in. */
function countValues(inventory: AgentHostCapacityInventory): (number | null)[] {
  return [
    inventory.running,
    inventory.stopped,
    ...OTHER_CONTAINER_STATES.map((state) => inventory.other_states?.[state] ?? null),
  ];
}

/**
 * One report's counts, in the words that report's own completeness allows.
 *
 * `countPhrase` formats a sum, where an unknown count contributes nothing and
 * the total is explicitly a lower bound. Using it for a *single* report prints
 * that same unknown as a zero — "3 running · 0 stopped" for a listing that
 * never got as far as counting the stopped ones — which is a specific claim
 * where there was none. Here the unknowns decide the shape of the sentence:
 * everything counted gets the full breakdown, something counted gets what was
 * observed, nothing counted says so.
 */
function countsPhrase(inventory: AgentHostCapacityInventory): string {
  if (inventory.status === 'unavailable') return NOT_COUNTED;
  const values = countValues(inventory);
  if (values.every((value) => value === null)) return NOT_COUNTED;
  if (values.every((value) => value !== null)) return countPhrase(tallyOf(inventory));
  return `${values.reduce<number>((sum, value) => sum + (value ?? 0), 0)} observed`;
}

/** What a source says when it established no count at all. */
const NOT_COUNTED = 'Not counted';

function sourceLine(report: InventoryReport): SandboxSourceLine {
  return {
    host: report.host,
    namespace: report.inventory.namespace,
    status: report.inventory.status,
    counts: countsPhrase(report.inventory),
    sampledAt: report.capacity.sampled_at,
    reason: report.inventory.reason,
    duplicateSandboxId: report.inventory.duplicate_sandbox_id,
  };
}

/**
 * One physical server's retained-sandbox count, merged across the enrollment
 * rows that share its `labels.physical_host`.
 *
 * The merging rules are the whole of this function, and each exists because
 * the obvious alternative states a number nobody measured:
 *
 *   * the same namespace reported by several enrollment rows is one Docker
 *     host observed several times, so only the newest report is counted — the
 *     default host deployment runs three runner replicas against one
 *     enrollment, and adding them would triple every machine;
 *   * only explicitly named, distinct namespaces may be added;
 *   * a report with no boot id cannot be proven to describe the same Docker
 *     host as another, so the per-environment counts are listed instead of a
 *     sum that might be double;
 *   * a reporting host with no observation yet — one that has only just
 *     enrolled — leaves the total a lower bound rather than letting the
 *     machines that did report look like the whole server;
 *   * any partial, unavailable or unscoped contributor makes the whole a
 *     lower bound, and the reasons travel with it;
 *   * a stale report is not part of the current count at all. It describes a
 *     machine as it was an hour ago — a container that has since been stopped
 *     is still in it, and one started since is not — so counting it would
 *     state a total nobody measured. It is listed per source, with its time,
 *     and it makes the coverage incomplete.
 *
 * Args:
 *   members: The enrollment rows grouped under one physical name.
 *   isStale: Whether a member's observation has expired, by the server's own
 *     age plus however long ago that answer arrived. Passed in rather than
 *     read off `freshness` so that one definition of "stale" serves the row,
 *     the panel and this count.
 */
export function summarizeSandboxes(
  members: AgentRunnerHost[],
  isStale: (member: AgentRunnerHost) => boolean = () => false,
): SandboxSummary {
  const reports = reportsOf(members);
  const unreported = unreportedCount(members, reports);
  const perSource = [...reports]
    .sort((a, b) => observedAtMs(b.capacity) - observedAtMs(a.capacity))
    .map(sourceLine);
  const { fresh, stale } = splitByStaleness(members, reports, isStale);

  if (reports.length === 0) return notMeasured(perSource);

  const { contributing, unscoped } = newestPerNamespace(fresh);
  const reasons = collectReasons(reports, unscoped, unreported, stale);
  const missing = uncoveredStale(stale, contributing);
  if (missing.length > 0) reasons.add('source_stale');
  const server: ServerReports = {
    perSource,
    unreported,
    stale,
    contributing,
    unscoped,
    missing,
    reasons,
  };

  const counted = contributing.length > 0 ? contributing : unscoped;
  const countable = counted.filter((report) => report.inventory.status !== 'unavailable');
  // A report that came back without a single count is not a zero and not a
  // total: nothing here can be rendered as the current count of anything.
  const established = countable.filter((report) => countsPhrase(report.inventory) !== NOT_COUNTED);
  if (established.length === 0) return lastObservation(server);

  const countedHosts = countable.map((report) => report.host);
  if (!summable(countable)) {
    reasons.add('sources_not_summed');
    return perEnvironment(server, countable, countedHosts);
  }
  return totalOf(server, countable, countedHosts);
}

/** Each member's observation, in the order the members came. */
function reportsOf(members: AgentRunnerHost[]): InventoryReport[] {
  const reports: InventoryReport[] = [];
  for (const member of members) {
    const capacity = member.capacity;
    if (capacity) reports.push({ host: member.host, capacity, inventory: capacity.inventory });
  }
  return reports;
}

/** How many reporting enrollments have sent no observation yet. */
function unreportedCount(members: AgentRunnerHost[], reports: InventoryReport[]): number {
  // Enrollments that hold containers this server cannot see, so their silence
  // bounds the total from below.
  //
  // A *reporting* enrollment that has sent no observation yet is one of those:
  // a runner alive on this machine that has not described it. A row that is
  // neither reporting nor ever sent an observation is not: it is a record of a
  // machine that used to answer under this name — what a rename leaves behind
  // — and it holds nothing this page can be short of. Counting it made every
  // server that had ever been renamed report a lower bound forever, which is a
  // claim about coverage that nobody made.
  const observed = members.filter((member) => member.capacity !== null || isReporting(member));
  return observed.length - reports.length;
}

/** The reports, split by whether their member's observation has expired. */
function splitByStaleness(
  members: AgentRunnerHost[],
  reports: InventoryReport[],
  isStale: (member: AgentRunnerHost) => boolean,
): { fresh: InventoryReport[]; stale: InventoryReport[] } {
  const staleHosts = new Set(
    members.filter((member) => isStale(member)).map((member) => member.host),
  );
  const fresh = reports.filter((report) => !staleHosts.has(report.host));
  const stale = reports.filter((report) => staleHosts.has(report.host));
  return { fresh, stale };
}

/** The summary of a server that has sent no observation at all. */
function notMeasured(perSource: SandboxSourceLine[]): SandboxSummary {
  return {
    text: 'Not measured',
    partial: false,
    reasons: [],
    explanation: 'No capacity observation has arrived from this server.',
    perSource,
    contributingHosts: [],
    staleOnly: false,
    stale: false,
  };
}

/**
 * The newest current report of each named namespace, newest first, and the
 * current reports that name no namespace.
 */
function newestPerNamespace(fresh: InventoryReport[]): {
  contributing: InventoryReport[];
  unscoped: InventoryReport[];
} {
  const byNamespace = new Map<string, InventoryReport>();
  const unscoped: InventoryReport[] = [];
  for (const report of fresh) {
    const namespace = report.inventory.namespace?.trim() ?? '';
    if (!namespace) {
      unscoped.push(report);
      continue;
    }
    const existing = byNamespace.get(namespace);
    if (!existing || isNewer(report, existing)) byNamespace.set(namespace, report);
  }
  // Newest first, so the panel lists the freshest report at the top.
  const contributing = [...byNamespace.values()].sort(
    (a, b) => observedAtMs(b.capacity) - observedAtMs(a.capacity),
  );
  return { contributing, unscoped };
}

/** The reasons the reports carry, then the gaps among them, in the order found. */
function collectReasons(
  reports: InventoryReport[],
  unscoped: InventoryReport[],
  unreported: number,
  stale: InventoryReport[],
): Set<string> {
  const reasons = new Set<string>();
  for (const report of reports) {
    if (report.inventory.reason) reasons.add(report.inventory.reason);
    if (report.inventory.duplicate_sandbox_id) reasons.add('duplicate_sandbox_id');
  }
  if (unscoped.length > 0) reasons.add('namespace_unset');
  if (unreported > 0) reasons.add('inventory_not_reported');
  if (stale.length > 0) reasons.add('source_stale');
  return reasons;
}

/** The expired reports that no current report proves to describe the same host. */
function uncoveredStale(
  stale: InventoryReport[],
  contributing: InventoryReport[],
): InventoryReport[] {
  // An expired report means something is missing unless a current report
  // *proves* it describes the same environment. The default deployment runs
  // three replicas against one namespace, so the usual "stale" report is a
  // superseded duplicate of one that is right here, and treating that as
  // incomplete coverage would put "Partial" on every server whose replicas
  // beat at slightly different moments.
  //
  // Proving it takes both halves of the identity. A missing namespace cannot
  // name an environment at all, and a namespace on its own does not survive a
  // rebuilt machine: the same name on a different boot id is a different
  // Docker host, and an unknown boot id is not evidence of anything. Anything
  // short of that stays visible as incomplete coverage rather than being
  // quietly deduped away — over-reporting a gap is recoverable, hiding one is
  // not.
  return stale.filter((report) => !contributing.some((current) => provesSameHost(report, current)));
}

/**
 * The summary when no current report established a count: the newest expired
 * count, marked as not current, or Unavailable when there is none.
 */
function lastObservation({ stale, reasons, perSource }: ServerReports): SandboxSummary {
  // Nothing current was counted. The newest expired report that actually
  // established a count is still worth showing — an operator wants to know
  // what the server last looked like — but never as the current total, and
  // never with counts that were never taken.
  const last = newestWithCounts(stale);
  if (last !== null) {
    return {
      text: countsPhrase(last.inventory),
      partial: true,
      reasons: [...reasons],
      explanation:
        `The newest observation for this server is stale. This is what ${last.host} ` +
        'last reported, not the current count.',
      perSource,
      // The counts in `text` do belong to this host, so the row's age is
      // this host's age. `staleOnly` is what says they are not current.
      contributingHosts: [last.host],
      staleOnly: true,
      stale: true,
    };
  }
  return {
    text: 'Unavailable',
    partial: true,
    reasons: [...reasons],
    explanation: 'No source established a count for this server.',
    perSource,
    contributingHosts: [],
    staleOnly: false,
    stale: false,
  };
}

/**
 * The expired report with a real count that was sampled most recently.
 *
 * Ordered by observation time, not by array position: the two are different
 * facts, and pairing the first element's counts with the newest element's age
 * is how a row ends up describing two machines at once. Reports whose listing
 * failed are skipped — their counts are null, and a null is not a zero.
 */
function newestWithCounts(reports: InventoryReport[]): InventoryReport | null {
  const usable = reports.filter((report) => countsPhrase(report.inventory) !== NOT_COUNTED);
  if (usable.length === 0) return null;
  return [...usable].sort((a, b) => observedAtMs(b.capacity) - observedAtMs(a.capacity))[0];
}

/**
 * Whether the counted reports may be added: there is only one, or every one
 * names the same boot id.
 */
function summable(countable: InventoryReport[]): boolean {
  const bootIds = new Set(
    countable
      .map((report) => report.capacity.linux_boot_id)
      .filter((bootId): bootId is string => Boolean(bootId)),
  );
  const unknownBootId = countable.some((report) => !report.capacity.linux_boot_id);
  return countable.length === 1 || (!unknownBootId && bootIds.size === 1);
}

/** The summary that lists each environment's counts because they cannot be added. */
function perEnvironment(
  { reasons, perSource, missing }: ServerReports,
  countable: InventoryReport[],
  countedHosts: string[],
): SandboxSummary {
  return {
    text: countable
      .map(
        (report) =>
          `${report.inventory.namespace ?? report.host} ${countsPhrase(report.inventory)}`,
      )
      .join(' | '),
    partial: true,
    reasons: [...reasons],
    explanation:
      'These sources cannot be proven to describe the same Docker host, so their counts are' +
      ' listed per environment rather than added together.',
    perSource,
    contributingHosts: countedHosts,
    staleOnly: false,
    stale: missing.length > 0,
  };
}

/** The summary that adds the counts: a complete total, or a lower bound. */
function totalOf(
  { perSource, unreported, contributing, unscoped, missing, reasons }: ServerReports,
  countable: InventoryReport[],
  countedHosts: string[],
): SandboxSummary {
  const total = emptyTally();
  for (const report of countable) addTally(total, tallyOf(report.inventory));
  // A total is complete only when every report that could be attributed was
  // counted in full and nothing was left outside the sum — including anything
  // that has since expired, which is outside it by definition.
  const complete =
    unscoped.length === 0 &&
    unreported === 0 &&
    missing.length === 0 &&
    countable.length === contributing.length &&
    countable.every((report) => report.inventory.status === 'available');
  if (complete) {
    return {
      text: countPhrase(total),
      partial: false,
      reasons: [],
      explanation: null,
      perSource,
      contributingHosts: countedHosts,
      staleOnly: false,
      stale: false,
    };
  }
  return {
    text: `${tallyTotal(total)} observed · Partial`,
    partial: true,
    reasons: [...reasons],
    explanation: staleExplanations(missing, unreported, countable, contributing, unscoped),
    perSource,
    contributingHosts: countedHosts,
    staleOnly: false,
    // The row is missing coverage from an environment whose last reading has
    // expired: what is on screen is current, but it is not the whole server.
    stale: missing.length > 0,
  };
}

/** Why a total came out a lower bound, in the words the panel shows. */
function staleExplanations(
  stale: InventoryReport[],
  unreported: number,
  counted: InventoryReport[],
  contributing: InventoryReport[],
  unscoped: InventoryReport[],
): string | null {
  if (stale.length > 0) {
    const names = stale.map((report) => report.host).join(', ');
    return (
      `Expired observations are excluded from the total: ${names}. ` +
      'Their last counts are listed per source below.'
    );
  }
  if (unreported > 0 || counted.length !== contributing.length || unscoped.length > 0) {
    return 'The count is a lower bound: at least one source could not count everything.';
  }
  return null;
}
