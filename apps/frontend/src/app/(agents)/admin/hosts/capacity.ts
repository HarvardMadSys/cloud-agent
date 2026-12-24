// Capacity cells and aggregation for the Servers table. The retained-sandbox
// count is in `sandboxCapacity.ts`, and the capacity charts' series and
// geometry are in `chartGeometry.ts`.
//
// **A sibling of `format.ts`, for the reason that module gives.** `page.tsx`
// may not export anything but its default component, so everything the table
// and the expanded panel need lives here or in those two modules, where it is
// tested directly instead of through a rendered table.
//
// Three rules run through these modules, because each of them is a way of
// stating something the server never said:
//
//   * a missing number is never rendered as zero — "never measured" and "idle"
//     are different facts, and only one of them is good news;
//   * counts from two sources are added only when they are provably disjoint —
//     the same namespace reported twice must not double, and two Docker hosts
//     behind one physical name must not merge;
//   * an age advances with local monotonic time, never with the browser's wall
//     clock, so a clock adjustment cannot make an hour-old reading look new.
//
// The server's contract is in `cloud_agent/schemas/capacity_protocol.py`; where a name
// in these modules differs from that module it is deliberate (the chart's
// `value` is the percentage the curve plots, not the raw field).

import type { AgentHostCapacity, AgentRunnerHost, CapacityRange } from '@/lib/api/admin';

import { type SandboxSummary, observedAtMs, summarizeSandboxes } from './sandboxCapacity';

// ── Numbers ────────────────────────────────────────────────────────────

const BYTES_PER_GIB = 1024 ** 3;
const BYTES_PER_TIB = 1024 ** 4;

/** Whole percent, for the table. A tenth here is false precision. */
export function formatPercent(value: number | null): string | null {
  if (value === null || !Number.isFinite(value)) return null;
  return `${Math.round(value)}%`;
}

/**
 * Whole percent, rounded **up** — the one figure on this page that does not
 * round to nearest.
 *
 * GNU `df` rounds its capacity percentage up, and this cell is the page's
 * rendering of the same number, so an operator comparing the two must not find
 * them a point apart. The direction is also the safer one for the only
 * question the column answers: 99.4% full is 100% full to anyone deciding
 * whether to clear space, and rounding it down would say there is room for
 * another round of builds on a disk that has none.
 */
export function formatPercentCeil(value: number | null): string | null {
  if (value === null || !Number.isFinite(value)) return null;
  return `${Math.ceil(value)}%`;
}

/** One decimal, for tooltips, where the reader is comparing two nearby points. */
export function formatPercentTenth(value: number | null): string | null {
  if (value === null || !Number.isFinite(value)) return null;
  return `${value.toFixed(1)}%`;
}

/**
 * A figure in some size unit, at the precision a reader can act on.
 *
 * Above ten units the tenth is noise and the integer is what an operator
 * compares against a machine's nameplate; below it, the tenth is the
 * difference between a snug machine and a comfortable one.
 *
 * One function rather than one rule per unit, because the Memory and the
 * Storage cells sit side by side on a single table row: two spellings of this
 * rule would print the same quantity two ways on that row, and a reader would
 * be left working out which of the two was the real reading.
 */
function unitNumber(value: number): string {
  return value >= 10 ? `${Math.round(value)}` : `${Math.round(value * 10) / 10}`;
}

/** Bytes as GiB, at `unitNumber`'s precision. */
export function formatGib(bytes: number | null): string | null {
  if (bytes === null || !Number.isFinite(bytes)) return null;
  return unitNumber(bytes / BYTES_PER_GIB);
}

/** `42 / 128 GiB`, or null when either half is unknown. */
export function formatGibPair(bytes: number | null, total: number | null): string | null {
  const used = formatGib(bytes);
  const whole = formatGib(total);
  return used === null || whole === null ? null : `${used} / ${whole} GiB`;
}

const MISSING_REASONS: Record<string, string> = {
  warming_up: 'Warming up',
  counter_reset: 'Counter reset',
  source_unavailable: 'Not measured',
  invalid_sample: 'Invalid sample',
  not_reported: 'Not measured',
  disabled: 'Storage measurement disabled',
  unsupported: 'Storage not supported on this host',
  unverified: 'Storage not verified',
};

/**
 * A bounded missing-measurement reason as words.
 *
 * One table serves CPU, memory and storage: the three vocabularies overlap
 * (`source_unavailable` and `invalid_sample` mean the same gap whichever
 * metric hit them) and the keys that do not overlap cannot collide, so a
 * single lookup cannot pick the wrong sentence. Only the storage entries are
 * about a deployment rather than a failed sample — `disabled` is a setting,
 * `unsupported` is a topology the probe refused, and `unverified` is an
 * attestation that has not happened yet.
 *
 * An unrecognized reason reads as "Not measured" rather than as itself: a raw
 * identifier is not an explanation, and inventing one for a value this client
 * does not know would be worse than admitting the gap.
 */
export function missingReasonLabel(reason: string | null): string {
  return reason === null ? 'Not measured' : (MISSING_REASONS[reason] ?? 'Not measured');
}

// ── Cells ──────────────────────────────────────────────────────────────

/**
 * One table cell: a first line, an optional smaller second line, and the full
 * sentence a `title` carries when the two lines cannot hold it.
 */
export interface CapacityCell {
  text: string;
  note: string | null;
  title: string | null;
}

/**
 * The ceiling the scheduler enforces on one host: the lower of the limit the
 * host reports and the one an operator asked for, or null when neither is set.
 *
 * Taking the lower one is what makes a change safe in both directions. A
 * number the host has not confirmed admits only what the host has agreed to
 * run, and a number that was lowered stops admitting before the host has even
 * heard about it.
 */
export function executionCeiling(reported: number | null, requested: number | null): number | null {
  if (reported === null) return requested;
  if (requested === null) return reported;
  return Math.min(reported, requested);
}

/** Whether the host has taken up the number an operator saved, and if not, why. */
type ConcurrencyState =
  | 'default' // nothing saved; the host runs its own
  | 'applied' // saved, and the host reports the same limit
  | 'pending' // saved; the host has not confirmed it yet
  | 'offline'; // saved; nothing will confirm it until the host comes back

/**
 * What an operator needs to read off one host's concurrency, as facts.
 *
 * Saving a number and a host serving it are two different events, and a page
 * that showed only the saved number would report a change that had not
 * happened. So every field here is separately true: `requested` is what was
 * saved, `reported` is what the host last said it serves, `enforced` is what
 * the scheduler will actually admit against, `running` is what is running, and
 * `finishing` is how many of those are above a limit that has since come down.
 */
interface ConcurrencyFacts {
  state: ConcurrencyState;
  requested: number | null;
  reported: number | null;
  enforced: number | null;
  running: number;
  free: number | null;
  /** Turns and environment runs admitted before the limit came down. They are never interrupted. */
  finishing: number;
  /** Why a host with room is claiming nothing, straight from the host. */
  launchError: string | null;
  /** Why it takes only turns of the sandboxes it holds, straight from the host. */
  newSandboxError: string | null;
  explanation: string | null;
}

export function concurrencyFacts(
  host: Pick<
    AgentRunnerHost,
    'slots_used' | 'slots_total' | 'slots_desired' | 'status' | 'launch_error' | 'new_sandbox_error'
  >,
): ConcurrencyFacts {
  const requested = host.slots_desired;
  const reported = host.slots_total;
  const enforced = executionCeiling(reported, requested);
  const running = host.slots_used;
  const launchError = (host.launch_error ?? '').trim() || null;
  const newSandboxError = (host.new_sandbox_error ?? '').trim() || null;
  const offline = host.status === 'offline' || host.status === 'enrolling';

  let state: ConcurrencyState = 'default';
  let explanation: string | null = null;
  if (requested !== null) {
    if (reported === requested) {
      state = 'applied';
    } else if (offline) {
      state = 'offline';
      explanation = `Saved, but this host is ${host.status} and cannot take it up until it reports in.`;
    } else {
      state = 'pending';
      explanation = `Saved. This host still reports ${reported === null ? 'no limit' : reported} and takes the new one up on its next heartbeat.`;
    }
  }

  return {
    state,
    requested,
    reported,
    enforced,
    running,
    free: enforced === null ? null : Math.max(enforced - running, 0),
    finishing: enforced === null ? 0 : Math.max(running - enforced, 0),
    launchError,
    newSandboxError,
    explanation,
  };
}

/**
 * Concurrency as one table cell: `2 / 3 in use · 1 free`.
 *
 * The denominator is what the scheduler enforces, never the number that was
 * merely saved — a page that showed the saved number would claim a change the
 * host has not made. Everything the two can disagree about is said in the
 * note instead: a saved number still being taken up, one an offline host
 * cannot take up yet, and turns or environment runs that were admitted before
 * a limit came down and are finishing.
 *
 * A host with nothing reported and nothing saved has an unknown number of free
 * slots, not zero and not every number: it says `Limit not set` and the
 * running count, and no free count is invented from it.
 */
export function executionSlotsCell(
  host: Pick<
    AgentRunnerHost,
    'slots_used' | 'slots_total' | 'slots_desired' | 'status' | 'launch_error' | 'new_sandbox_error'
  >,
): CapacityCell {
  const facts = concurrencyFacts(host);
  if (facts.enforced === null) {
    return { text: 'Limit not set', note: `${facts.running} in use`, title: null };
  }
  const notes = [`${facts.free} free`];
  if (facts.state === 'pending') notes.push(`applying ${facts.requested}`);
  if (facts.state === 'offline') notes.push(`${facts.requested} not applied`);
  if (facts.finishing > 0) notes.push(`${facts.finishing} finishing`);
  if (facts.launchError !== null) notes.push('not claiming');
  else if (facts.newSandboxError !== null) notes.push('no new chats');
  return {
    text: `${facts.running} / ${facts.enforced} in use`,
    note: notes.join(' · '),
    title:
      [facts.explanation, facts.launchError, facts.newSandboxError].filter(Boolean).join(' ') ||
      null,
  };
}

/** CPU load, or why there is none. Never `0%` for a value nobody measured. */
export function cpuCell(capacity: AgentHostCapacity | null): CapacityCell {
  if (capacity === null) {
    return {
      text: 'Not measured',
      note: null,
      title: 'No capacity observation has arrived from this host.',
    };
  }
  const percent = formatPercent(capacity.cpu_percent);
  if (percent === null) {
    return {
      text: missingReasonLabel(capacity.cpu_missing_reason),
      note: null,
      title: `CPU is not measured: ${capacity.cpu_missing_reason ?? 'reason not reported'}.`,
    };
  }
  const logical = capacity.cpu_logical_count;
  const window = capacity.cpu_window_seconds;
  const windowText = window === null ? null : `${Math.round(window)}s`;
  return {
    text: percent,
    note: logical === null ? null : `${logical} logical CPUs`,
    title: `Host-wide CPU across every logical CPU, other processes included${
      windowText === null ? '.' : `, averaged over ${windowText}.`
    } Source: ${capacity.source}.`,
  };
}

/**
 * Memory load: `33% · 42 / 128 GiB` and how much is still available.
 *
 * The available figure is reported rather than computed from a sandbox's
 * declared limit: a container limit is not a reservation, and dividing the
 * free memory by it would answer a question about scheduling with a number
 * about capacity.
 */
export function memoryCell(capacity: AgentHostCapacity | null): CapacityCell {
  if (capacity === null) {
    return {
      text: 'Not measured',
      note: null,
      title: 'No capacity observation has arrived from this host.',
    };
  }
  const percent = formatPercent(capacity.memory_used_percent);
  if (percent === null) {
    return {
      text: missingReasonLabel(capacity.memory_missing_reason),
      note: null,
      title: `Memory is not measured: ${capacity.memory_missing_reason ?? 'reason not reported'}.`,
    };
  }
  const pair = formatGibPair(capacity.memory_used_bytes, capacity.memory_total_bytes);
  const available = formatGib(capacity.memory_available_bytes);
  return {
    text: pair === null ? percent : `${percent} · ${pair}`,
    note: available === null ? null : `${available} GiB available`,
    title: `Used is total minus available, as reported by the Docker host. Source: ${capacity.source}.`,
  };
}

// ── Storage ────────────────────────────────────────────────────────────

/**
 * The size unit a figure is read in.
 *
 * Tie-break at 1 TiB, so a thousand-gigabyte disk reads `0.98 TiB` rather than
 * `1000 GiB`: four digits are read a digit at a time, and the point of the
 * column is comparing disks to each other at a glance. GiB below it is the
 * unit an operator quotes build sizes and image layers in.
 */
const STORAGE_TIB_THRESHOLD = BYTES_PER_TIB;

/**
 * The unit a total is read in, and the divisor that expresses any other byte
 * figure in the same unit.
 */
function storageUnit(total: number): readonly [string, number] {
  return total >= STORAGE_TIB_THRESHOLD
    ? (['TiB', BYTES_PER_TIB] as const)
    : (['GiB', BYTES_PER_GIB] as const);
}

/**
 * A byte figure as a bare number in `unit`.
 *
 * The precision rule is literally `formatGib`'s, applied one exponent up, and
 * it is decided on the figure itself: below ten units the tenth distinguishes
 * a snug disk from a comfortable one, at or above ten it is noise — which is
 * what keeps a four-digit disk readable. It is the same `unitNumber` memory
 * goes through rather than a second statement of the rule, so that a Memory
 * and a Storage cell on one row cannot round the same quantity differently.
 */
function storageNumber(bytes: number, unitDivisor: number): string {
  return unitNumber(bytes / unitDivisor);
}

/**
 * A byte figure in the largest unit it fits, or null when there is none.
 *
 * Used for the *available* figure, which is small when the disk is nearly full
 * and would otherwise be printed in the total's unit as `0 TiB`.
 */
export function formatStorageSize(bytes: number | null): string | null {
  if (bytes === null || !Number.isFinite(bytes)) return null;
  const [unit, divisor] = storageUnit(bytes);
  return `${storageNumber(bytes, divisor)} ${unit}`;
}

/**
 * `used / total`, in the unit the **total** is read in.
 *
 * Both halves are forced into the total's unit so the pair stays comparable:
 * `0.4 / 2 TiB` is a ratio a reader can take in, where `410 / 2` is two
 * scales wearing one label. Each half keeps its own precision, because the
 * precision rule is about how many digits a reader has to take in and 500 GiB
 * is not a coarser reading than 0.5 TiB — it is the same one in the unit the
 * total chose.
 */
export function formatStoragePair(used: number | null, total: number | null): string | null {
  if (used === null || total === null) return null;
  if (!Number.isFinite(used) || !Number.isFinite(total)) return null;
  const [unit, divisor] = storageUnit(total);
  return `${storageNumber(used, divisor)} / ${storageNumber(total, divisor)} ${unit}`;
}

/**
 * Storage load: `74% · 742 / 1000 GiB` and how much room is still writable.
 *
 * Deliberately not the memory cell with different field names. Both figures
 * are block space in `df` terms, and the differences are the ones a reader has
 * to be told about rather than left to infer:
 *
 *   * `used` is `total - free`, and the root reserve that is still free sits
 *     outside both it and `available` — free, but not to an unprivileged
 *     writer. The two lines are therefore not a partition, and the tooltip
 *     says so: computing used as `total - available` would count that unused
 *     reserve as written space;
 *   * the percentage is GNU `df`'s, and rounds up, unlike CPU and memory;
 *   * available space picks its own unit, so a nearly full terabyte disk does
 *     not report `0 TiB` still writable when the answer is 40 GiB.
 */
export function storageCell(capacity: AgentHostCapacity | null): CapacityCell {
  if (capacity === null) {
    return {
      text: 'Not measured',
      note: null,
      title: 'No capacity observation has arrived from this host.',
    };
  }
  const percent = formatPercentCeil(capacity.storage_used_percent);
  if (percent === null) {
    return {
      text: missingReasonLabel(capacity.storage_missing_reason),
      note: null,
      title: `Storage is not measured: ${
        capacity.storage_missing_reason ?? 'reason not reported'
      }.${unverifiedNote(capacity)}`,
    };
  }
  const total = capacity.storage_total_bytes;
  const used = capacity.storage_used_bytes;
  const pair = formatStoragePair(used, total);
  // The available figure is fitted with its own unit rather than the pair's:
  // on a 2 TiB disk with 40 GiB left, "0 TiB available" is a number nobody can
  // act on and reading it as zero would be worse than the number itself.
  const available = formatStorageSize(capacity.storage_available_bytes);
  return {
    text: pair === null ? percent : `${percent} · ${pair}`,
    note: available === null ? null : `${available} available`,
    title: storageTitle(capacity),
  };
}

/**
 * The extra sentence a missing cell owes a reader when the reason is
 * `unverified`.
 *
 * Only that reason: `disabled` is a decision somebody made and `unsupported` a
 * topology the probe refused, while `unverified` is work the deployment still
 * owes and will finish on its own — a `check` run, or the next `up`. The
 * sentence names the verification rather than promising a first one, because
 * the reason covers both "never attested" and "attested, but the filesystem is
 * no longer the size it was" — the control plane reports no figures either way,
 * so a reader must not be told the numbers on screen are merely unconfirmed.
 */
function unverifiedNote(capacity: AgentHostCapacity): string {
  if (capacity.storage_missing_reason !== 'unverified') return '';
  return (
    ' The filesystem has not been verified as the one the retained sandboxes write to; ' +
    'a successful deployment verification would confirm it.'
  );
}

/**
 * The storage tooltip: what was measured, in which terms, and where.
 *
 * A cell can only carry a percentage and a pair, and storage needs three facts
 * the two lines cannot hold — the reserved-block caveat, which filesystem the
 * numbers describe, and who measured them. `target` is the host mount root and
 * is spelled as such, because the value on its own (`/mnt/agent-docker`) reads
 * as a path the reader is expected to recognize.
 */
function storageTitle(capacity: AgentHostCapacity): string {
  const target = capacity.storage_target;
  const sentences = [
    `Block space of the filesystem holding the sandboxes’ writable layers${
      target ? `, the filesystem mounted at ${target}` : ''
    }.`,
    // One sentence on purpose: the reader's question is why the two lines do
    // not add up to the total, and the answer is a third quantity — the
    // reserve — that neither line counts.
    'The percentage is used / (used + available), as GNU df prints it: used is total minus free, and ' +
      'the reserved blocks that are still free are in neither figure, so used plus available need ' +
      'not equal the total.',
    // The same fact the CPU and memory charts state in the panel, said here
    // because this metric has no chart of its own: the column is a reading of
    // now, not a trend, and a disk filling over days is not something a
    // minutes-long window would show.
    'Like memory, it is an instantaneous observation rather than an average.',
  ];
  // The probe's own name, not the payload's: `source` describes the collector,
  // and only `storage_source` says which filesystem was actually measured.
  const source = capacity.storage_source;
  if (source) sentences.push(`Source: ${source}.`);
  return `${sentences.join(' ')}${unverifiedNote(capacity)}`;
}

// ── One physical server's capacity facts ───────────────────────────────

export interface HostGroupCapacity {
  /** The enrollment whose observation the row's CPU and memory cells show. */
  source: AgentRunnerHost | null;
  capacity: AgentHostCapacity | null;
  /** Age of the oldest contributing observation, at the pool read instant. */
  oldestSampleAgeSeconds: number | null;
  /** True when any contributing observation is stale. */
  stale: boolean;
  sandboxes: SandboxSummary;
}

/** A host that has an observation, so its capacity is never null below. */
type MeasuredHost = AgentRunnerHost & { capacity: AgentHostCapacity };

/**
 * The freshest fresh observation in the group.
 *
 * CPU and memory describe the Docker host, not an executor, so one member's
 * numbers stand for the whole physical machine — picked, never averaged or
 * summed. A stale reading is used only when it is all there is; the row's
 * warning says when that happened.
 */
function capacitySource(reports: MeasuredHost[]): MeasuredHost | null {
  return (
    [...reports].sort(
      (a, b) =>
        Number(b.capacity.freshness === 'fresh') - Number(a.capacity.freshness === 'fresh') ||
        observedAtMs(b.capacity) - observedAtMs(a.capacity) ||
        a.host.localeCompare(b.host),
    )[0] ?? null
  );
}

/**
 * Every fact the row and its expanded panel need, derived in one place.
 *
 * `elapsedMs` is how long ago the pool answer arrived, by the browser's
 * monotonic clock. It is what makes staleness a live property: the server's
 * `freshness` describes the moment it answered, and a page that has been open
 * — or that has been failing to poll — can keep the last reading while marking
 * it stale once it expires. Without it the page would keep old numbers styled
 * as current forever.
 */
export function groupCapacityFacts(members: AgentRunnerHost[], elapsedMs = 0): HostGroupCapacity {
  const measured = members.filter((member): member is MeasuredHost => member.capacity !== null);
  const isStale = (member: AgentRunnerHost): boolean => capacityIsStale(member.capacity, elapsedMs);
  const fresh = measured.filter((member) => !isStale(member));
  const source = capacitySource(fresh) ?? capacitySource(measured);
  const sandboxes = summarizeSandboxes(members, isStale);
  // The age is the oldest of what the row actually shows: the CPU and memory
  // source, plus the sources whose counts are in the sandbox cell. A source
  // that was deduped away or has expired is not one of them — letting it set
  // the age would make the row look older than anything on it.
  const ingredients = new Set(sandboxes.contributingHosts);
  if (source !== null) ingredients.add(source.host);
  const ages = measured
    .filter((member) => ingredients.has(member.host))
    .map((member) => member.capacity.sample_age_seconds)
    .filter((age) => Number.isFinite(age))
    .map((age) => Math.max(0, age));
  return {
    source,
    capacity: source?.capacity ?? null,
    // The oldest ingredient decides: a fresh CPU sample must not pass an
    // inventory from ten minutes ago off as having just been collected.
    oldestSampleAgeSeconds: ages.length === 0 ? null : Math.max(...ages),
    // Expired data on this row, in either of the two shapes it takes: the
    // counts shown are a last observation, or an environment this server
    // holds has stopped reporting. A stale report that a current one already
    // covers is a superseded duplicate of the same Docker host and is neither
    // — the sandbox summary is where that distinction is made, because it is
    // the only place that knows which reports were deduped away.
    stale: sandboxes.stale || (source !== null && isStale(source)),
    sandboxes,
  };
}

// ── Age ────────────────────────────────────────────────────────────────

/**
 * How old an observation may be before the page stops calling it current.
 *
 * The control plane's own threshold (`FRESH_AFTER_SECONDS` in
 * `cloud_agent/schemas/capacity_protocol.py`). Mirrored rather than re-derived: the
 * two answer the same question and must not drift, or a host would be stale on
 * one side of the wire and fresh on the other.
 */
export const CAPACITY_FRESH_SECONDS = 90;

/**
 * Whether an observation has expired by now, rather than when it was read.
 *
 * The server's `freshness` is true as of its answer and stays true on screen
 * however long ago that was. Adding locally observed monotonic elapsed time to
 * the age it reported is what keeps a page that stopped polling from going on
 * presenting an old reading as a current one.
 */
function capacityIsStale(capacity: AgentHostCapacity | null, elapsedMs: number): boolean {
  if (capacity === null) return false;
  if (capacity.freshness === 'stale') return true;
  const age = capacity.sample_age_seconds + Math.max(0, elapsedMs) / 1000;
  return Number.isFinite(age) && age > CAPACITY_FRESH_SECONDS;
}

/**
 * The time that decides which of `members`' readings have expired: 0 until the
 * first one does, then just past the latest expiry.
 *
 * `groupCapacityFacts` answers the same for it as for `elapsedMs`, and it
 * changes only when a reading expires, so a page that reads it from a clock is
 * not drawn again on every tick.
 */
export function lastExpiryMs(members: AgentRunnerHost[], elapsedMs: number): number {
  let latest = 0;
  for (const { capacity } of members) {
    if (capacity === null) continue;
    const expiry = (CAPACITY_FRESH_SECONDS - capacity.sample_age_seconds) * 1000;
    if (expiry >= 0 && expiry < elapsedMs) latest = Math.max(latest, expiry + 1);
  }
  return latest;
}

/**
 * A monotonic instant, in milliseconds.
 *
 * `performance.now()` is the source; the `Date.now()` fallback exists only for
 * an environment without it and is never mixed with it inside one comparison.
 */
export function monotonicNow(): number {
  return typeof performance !== 'undefined' && typeof performance.now === 'function'
    ? performance.now()
    : Date.now();
}

/**
 * An age as it stands now: the server's figure plus locally observed time.
 *
 * `elapsedMs` is a difference of two `monotonicNow()` readings. Recomputing
 * the age from `sampled_at` and the browser's wall clock would let a backwards
 * clock jump make an hour-old reading look new again, which is the one failure
 * an operator watching a sick machine must not have to notice.
 */
export function liveAgeSeconds(sampleAgeSeconds: number, elapsedMs: number): number {
  const base = Number.isFinite(sampleAgeSeconds) ? Math.max(0, sampleAgeSeconds) : 0;
  const elapsed = Number.isFinite(elapsedMs) ? Math.max(0, elapsedMs) : 0;
  return base + elapsed / 1000;
}

// ── UTC time ───────────────────────────────────────────────────────────

function pad(value: number): string {
  return String(value).padStart(2, '0');
}

interface UtcParts {
  date: string;
  time: string;
}

/** UTC calendar parts, or null for an absent or unparsable instant. */
function utcParts(iso: string | null): UtcParts | null {
  if (!iso) return null;
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return null;
  const at = new Date(ms);
  return {
    date: `${at.getUTCFullYear()}-${pad(at.getUTCMonth() + 1)}-${pad(at.getUTCDate())}`,
    time: `${pad(at.getUTCHours())}:${pad(at.getUTCMinutes())}`,
  };
}

/**
 * `2026-09-11 12:34 UTC`.
 *
 * Formatted from the instant's UTC parts rather than sliced out of the string:
 * the server may spell the same moment with a `Z` or a `+00:00` offset, and
 * only one of those survives a `slice`. The zone is always spelled out — an
 * admin comparing this page with a machine's own logs must not have to guess.
 */
export function formatUtcTimestamp(iso: string | null): string {
  const parts = utcParts(iso);
  return parts === null ? '' : `${parts.date} ${parts.time} UTC`;
}

/** Axis tick: `12:34` for an hour, `09-11 12:34` for the longer windows. */
export function formatUtcAxisTick(iso: string, range: CapacityRange): string {
  const parts = utcParts(iso);
  if (parts === null) return '';
  return range === '1h' ? parts.time : `${parts.date.slice(5)} ${parts.time}`;
}

/** The selector's label for a range. */
export function rangeLabel(range: CapacityRange): string {
  return range === '1h' ? 'Last 1h' : range === '6h' ? 'Last 6h' : 'Last 24h';
}

/** The windows the panel offers, shortest first. */
export const CAPACITY_RANGES: CapacityRange[] = ['1h', '6h', '24h'];
