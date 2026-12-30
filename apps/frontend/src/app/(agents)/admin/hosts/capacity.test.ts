import { describe, expect, it } from 'vitest';

import type { AgentHostCapacity } from '@/lib/api/admin';

import {
  CAPACITY_FRESH_SECONDS,
  concurrencyFacts,
  cpuCell,
  executionSlotsCell,
  formatGib,
  formatGibPair,
  formatPercent,
  formatPercentCeil,
  formatPercentTenth,
  formatStoragePair,
  formatStorageSize,
  formatUtcAxisTick,
  formatUtcTimestamp,
  groupCapacityFacts,
  lastExpiryMs,
  liveAgeSeconds,
  memoryCell,
  missingReasonLabel,
  storageCell,
} from './capacity';
import { AT, capacity, GIB, host, inventory } from './capacityTestFixtures';
import { reasonLabel } from './sandboxCapacity';

const TIB = 1024 ** 4;

/**
 * The same observation with a measured storage block on it.
 *
 * The three byte figures are mutually consistent the way the control plane's
 * derivation leaves them: used = total - free, and the 15 GiB between `free`
 * and `available` is the root reserve that is still free — counted by neither
 * figure, and the reason the pair does not add up to the total.
 */
function storageCapacity(over: Partial<AgentHostCapacity> = {}): AgentHostCapacity {
  return capacity({
    storage_total_bytes: 1000 * GIB,
    storage_free_bytes: 665 * GIB,
    storage_available_bytes: 650 * GIB,
    storage_used_bytes: 335 * GIB,
    storage_used_percent: 100 * (335 / (335 + 650)),
    storage_source: 'linux_overlay_root_statvfs',
    storage_target: '/mnt/agent-docker',
    storage_missing_reason: null,
    ...over,
  });
}

describe('number formatting', () => {
  it('rounds a percentage for the table and keeps a tenth for a tooltip', () => {
    expect(formatPercent(37.24)).toBe('37%');
    expect(formatPercent(0)).toBe('0%');
    expect(formatPercent(null)).toBeNull();
    expect(formatPercent(Number.NaN)).toBeNull();
    expect(formatPercentTenth(37.24)).toBe('37.2%');
    expect(formatPercentTenth(Number.NaN)).toBeNull();
  });

  it('rounds the storage figure up, the way df does', () => {
    // The direction is the point: a disk with a third of a percent free is
    // full to the reader deciding whether to clear space, and df says 100%.
    expect(formatPercentCeil(99.4)).toBe('100%');
    expect(formatPercentCeil(0.1)).toBe('1%');
    expect(formatPercentCeil(0)).toBe('0%');
    expect(formatPercentCeil(null)).toBeNull();
    expect(formatPercentCeil(Number.NaN)).toBeNull();
    // Where it disagrees with the nearest-rounding helper beside it.
    expect(formatPercent(74.2)).toBe('74%');
    expect(formatPercentCeil(74.2)).toBe('75%');
  });

  it('reports GiB at a precision a reader can act on', () => {
    expect(formatGib(128 * GIB)).toBe('128');
    expect(formatGib(42 * GIB)).toBe('42');
    expect(formatGib(1.5 * GIB)).toBe('1.5');
    expect(formatGib(null)).toBeNull();
    expect(formatGibPair(42 * GIB, 128 * GIB)).toBe('42 / 128 GiB');
    // Half an answer is not an answer.
    expect(formatGibPair(42 * GIB, null)).toBeNull();
  });

  it('translates a bounded missing reason, and refuses to invent one', () => {
    expect(missingReasonLabel('warming_up')).toBe('Warming up');
    expect(missingReasonLabel('counter_reset')).toBe('Counter reset');
    expect(missingReasonLabel(null)).toBe('Not measured');
    // An unknown identifier is a gap, not a licence to guess.
    expect(missingReasonLabel('something_new')).toBe('Not measured');
    expect(reasonLabel('docker_timeout')).toBe('The Docker container listing timed out');
    expect(reasonLabel('brand_new_reason')).toBe('brand_new_reason');
  });
});

describe('cells', () => {
  it('states the concurrency quota without inventing a ceiling', () => {
    const plain = {
      status: 'online' as const,
      slots_desired: null,
      launch_error: null,
      new_sandbox_error: null,
    };
    expect(executionSlotsCell({ ...plain, slots_used: 2, slots_total: 3 })).toMatchObject({
      text: '2 / 3 in use',
      note: '1 free',
      title: null,
    });
    // Over-subscribed is clamped, never negative — and named as finishing,
    // because those turns were admitted before the limit came down.
    expect(executionSlotsCell({ ...plain, slots_used: 5, slots_total: 3 }).note).toBe(
      '0 free · 2 finishing',
    );
    // No report and no saved number: the running count is a fact, the free
    // count is not.
    expect(executionSlotsCell({ ...plain, slots_used: 2, slots_total: null })).toMatchObject({
      text: 'Limit not set',
      note: '2 in use',
    });
  });

  it('counts against what is enforced, never against what was merely saved', () => {
    const host = { status: 'online' as const, launch_error: null, new_sandbox_error: null };
    // Saved below what the host reports: the lower number is the denominator
    // at once, before the host has even heard about it.
    expect(
      executionSlotsCell({ ...host, slots_used: 1, slots_total: 4, slots_desired: 2 }),
    ).toMatchObject({ text: '1 / 2 in use', note: '1 free · applying 2' });
    // Saved above: the host's own number still bounds it until it confirms.
    expect(
      executionSlotsCell({ ...host, slots_used: 1, slots_total: 2, slots_desired: 5 }),
    ).toMatchObject({ text: '1 / 2 in use', note: '1 free · applying 5' });
    // Confirmed: nothing to say beyond the numbers.
    expect(
      executionSlotsCell({ ...host, slots_used: 1, slots_total: 4, slots_desired: 4 }),
    ).toMatchObject({ text: '1 / 4 in use', note: '3 free', title: null });
    // Lowered while full: the surplus turns finish, they are not cut short.
    expect(
      executionSlotsCell({ ...host, slots_used: 5, slots_total: 5, slots_desired: 2 }),
    ).toMatchObject({ text: '5 / 2 in use', note: '0 free · applying 2 · 3 finishing' });
    // Nothing reported but a number saved: that number is the only bound.
    expect(
      executionSlotsCell({ ...host, slots_used: 1, slots_total: null, slots_desired: 3 }),
    ).toMatchObject({ text: '1 / 3 in use', note: '2 free · applying 3' });
  });

  it('says an offline host cannot apply a saved number until it reports in', () => {
    const offline = executionSlotsCell({
      status: 'offline',
      slots_used: 0,
      slots_total: 3,
      slots_desired: 6,
      launch_error: null,
      new_sandbox_error: null,
    });
    expect(offline.note).toBe('3 free · 6 not applied');
    expect(offline.title).toContain('offline');
  });

  it('says the same of one held from new turns that has gone silent', () => {
    const held = { slots_used: 0, slots_total: 3, slots_desired: 6, status: 'draining' };
    const cell = (silentMs: number | null) =>
      executionSlotsCell({ ...held, launch_error: null, new_sandbox_error: null, silentMs });
    expect(cell(null).note).toBe('3 free · applying 6');
    expect(cell(300_000).note).toBe('3 free · 6 not applied');
    expect(cell(300_000).title).toMatch(/is silent and cannot take it up until it reports in/);
  });

  it('reports the facts behind the cell separately', () => {
    const facts = concurrencyFacts({
      status: 'online',
      slots_used: 5,
      slots_total: 5,
      slots_desired: 2,
      launch_error: '',
      new_sandbox_error: '',
    });

    expect(facts).toMatchObject({
      state: 'pending',
      requested: 2,
      enforced: 2,
      running: 5,
      free: 0,
      finishing: 3,
      launchError: null,
      newSandboxError: null,
    });
  });

  it('never renders an unmeasured CPU as zero', () => {
    expect(cpuCell(null).text).toBe('Not measured');
    expect(cpuCell(capacity({ cpu_percent: null, cpu_missing_reason: 'warming_up' })).text).toBe(
      'Warming up',
    );
    expect(cpuCell(capacity({ cpu_percent: null, cpu_missing_reason: 'counter_reset' })).text).toBe(
      'Counter reset',
    );
    expect(cpuCell(capacity({ cpu_percent: null, cpu_missing_reason: null })).text).toBe(
      'Not measured',
    );
    const cell = cpuCell(capacity());
    expect(cell.text).toBe('37%');
    expect(cell.note).toBe('32 logical CPUs');
    expect(cell.title).toContain('averaged over 30s');
  });

  it('states memory as a share and an absolute pair, with what is free', () => {
    const cell = memoryCell(capacity());
    expect(cell.text).toBe('33% · 42 / 128 GiB');
    expect(cell.note).toBe('86 GiB available');
    expect(memoryCell(null).text).toBe('Not measured');
    // A percentage without its absolute pair is still worth showing.
    const bare = memoryCell(capacity({ memory_used_bytes: null, memory_total_bytes: null }));
    expect(bare.text).toBe('33%');
    expect(bare.note).toBe('86 GiB available');
    expect(
      memoryCell(capacity({ memory_used_percent: null, memory_missing_reason: 'invalid_sample' }))
        .text,
    ).toBe('Invalid sample');
  });
});

describe('storage cell', () => {
  it('states the share, the pair and what is still writable, from the figure the tooltip explains', () => {
    const observation = storageCapacity();
    const cell = storageCell(observation);
    // 100 × 335 / (335 + 650) = 34.01%, and the table rounds up where CPU and
    // memory round to nearest.
    expect(cell.text).toBe('35% · 335 / 1000 GiB');
    // 650 GiB, not 665: `available` excludes the root reserve that is still
    // free, and it is the number a writer can actually use.
    expect(cell.note).toBe('650 GiB available');
    // Section 9 of the design asks for the current value and the tooltip to
    // come from one formula. The cell prints the ceil of the DTO's own figure,
    // and the tenth is that figure unchanged.
    const percent = observation.storage_used_percent as number;
    expect(cell.text).toContain(`${Math.ceil(percent)}%`);
    expect(formatPercentTenth(percent)).toBe('34.0%');
  });

  it('draws no cell at all when no observation has ever arrived', () => {
    const cell = storageCell(null);
    expect(cell).toEqual({
      text: 'Not measured',
      note: null,
      title: 'No capacity observation has arrived from this host.',
    });
  });

  it('tells a genuinely empty disk from a disk nobody measured', () => {
    // 0% is a reading: every byte of the denominator is free, and the cell
    // says so rather than falling back to a reason.
    const empty = storageCell(
      storageCapacity({
        storage_total_bytes: 500 * GIB,
        storage_free_bytes: 500 * GIB,
        storage_available_bytes: 500 * GIB,
        storage_used_bytes: 0,
        storage_used_percent: 0,
        storage_missing_reason: null,
      }),
    );
    // The used figure is a real zero and not a gap, which is the whole point.
    // It prints as `0` and not `0.0`: storage reads at formatGib's precision,
    // so a whole number of units carries no trailing tenth here any more than
    // memory's `42 / 128 GiB` does.
    expect(empty.text).toBe('0% · 0 / 500 GiB');
    expect(empty.note).toBe('500 GiB available');
    // The absence of a measurement is not that reading: `0%` here would be an
    // empty disk reported for a machine nobody asked about.
    const missing = storageCell(capacity({ storage_missing_reason: 'not_reported' }));
    expect(missing.text).toBe('Not measured');
    expect(missing.note).toBeNull();
    expect(missing.text).not.toBe('0%');
  });

  it('reads a percentage without its bytes as the percentage alone', () => {
    // Half a payload is still not a reading: a percentage whose bytes are null
    // renders as the percentage alone, as memory does.
    expect(storageCell(storageCapacity({ storage_used_bytes: null })).text).toBe('35%');
  });

  it('names every missing reason rather than printing a zero', () => {
    const reasons: [AgentHostCapacity['storage_missing_reason'], string][] = [
      ['not_reported', 'Not measured'],
      ['disabled', 'Storage measurement disabled'],
      ['unsupported', 'Storage not supported on this host'],
      ['unverified', 'Storage not verified'],
      ['source_unavailable', 'Not measured'],
      ['invalid_sample', 'Invalid sample'],
    ];
    for (const [reason, label] of reasons) {
      const cell = storageCell(
        storageCapacity({ storage_used_percent: null, storage_missing_reason: reason }),
      );
      expect(cell.text).toBe(label);
      expect(cell.note).toBeNull();
      expect(cell.title).toBe(
        `Storage is not measured: ${reason}.${reason === 'unverified' ? ' The filesystem has not been verified as the one the retained sandboxes write to; a successful deployment verification would confirm it.' : ''}`,
      );
      expect(cell.text).not.toBe('0%');
    }
    // The reason is not a fact the wire requires; a null one still says the
    // right thing rather than showing an empty cell.
    expect(storageCell(storageCapacity({ storage_used_percent: null })).title).toBe(
      'Storage is not measured: reason not reported.',
    );
  });

  it('chooses the available figure’s unit independently of the total’s', () => {
    // A terabyte disk with 40 GiB left. In the total's unit that is `0 TiB`,
    // which reads as none — the reading an operator most needs to act on.
    const cell = storageCell(
      storageCapacity({
        storage_total_bytes: 2 * TIB,
        storage_free_bytes: 104 * GIB,
        storage_available_bytes: 40 * GIB,
        storage_used_bytes: 2 * TIB - 104 * GIB,
        storage_used_percent: 100 * ((2 * TIB - 104 * GIB) / (2 * TIB - 64 * GIB)),
      }),
    );
    expect(cell.text).toBe('98% · 1.9 / 2 TiB');
    expect(cell.note).toBe('40 GiB available');
    // The available figure is fitted to its own magnitude, not to 1 TiB: the
    // two formatters are not the same call with a different argument.
    expect(formatStorageSize(40 * GIB)).toBe('40 GiB');
    expect(formatStorageSize(1.5 * TIB)).toBe('1.5 TiB');
    expect(formatStorageSize(2 * TIB)).toBe('2 TiB');
    // A hair over a tenth still reads as that tenth: the figure is rounded to
    // the tenth once, so 1.2499 TiB is `1.2` and not `1.3`.
    expect(formatStorageSize(1.2499 * TIB)).toBe('1.2 TiB');
    expect(formatStorageSize(null)).toBeNull();
    expect(formatStorageSize(Number.NaN)).toBeNull();
  });

  it('keeps the pair in one unit so the two halves compare', () => {
    expect(formatStoragePair(335 * GIB, 1000 * GIB)).toBe('335 / 1000 GiB');
    // Below ten units a fractional figure keeps its tenth; at or above ten the
    // tenth is rounded away — the same rule, in the same function, that
    // formatGib applies to memory, so a whole number of units prints without a
    // trailing `.0`. Both halves are read in the total's unit, so `used` is
    // never printed on a scale its total is not on.
    expect(formatStoragePair(0.5 * TIB, TIB)).toBe('0.5 / 1 TiB');
    expect(formatStoragePair(512 * GIB, 2 * TIB)).toBe('0.5 / 2 TiB');
    // Half an answer is not an answer, whichever half is missing.
    expect(formatStoragePair(null, TIB)).toBeNull();
    expect(formatStoragePair(335 * GIB, null)).toBeNull();
  });

  it('explains the metric, the denominator and the filesystem it came from', () => {
    const title = storageCell(storageCapacity()).title ?? '';
    // What was measured, and where — the mount root, spelled as one.
    expect(title).toContain('writable layers');
    expect(title).toContain('the filesystem mounted at /mnt/agent-docker');
    // The definition, in the same words the figure is computed with, plus the
    // reserved-block caveat that keeps the two lines from being read as a
    // partition of the total.
    expect(title).toContain('used / (used + available)');
    // The caveat has to say what `used` *is* (total minus free), not that it
    // counts the reserve: it does not, and a reader who acts on the wrong
    // version concludes the disk is fuller than it is.
    expect(title).toContain('used is total minus free');
    expect(title).toContain('reserved blocks that are still free');
    expect(title).not.toContain('used counts the blocks');
    expect(title).toContain('Source: linux_overlay_root_statvfs.');
    // No target: the sentence is still grammatical rather than leaving a
    // dangling preposition.
    const targetless = storageCell(storageCapacity({ storage_target: null })).title ?? '';
    expect(targetless).not.toContain('mounted at');
    expect(targetless).toContain('writable layers.');
    // The probe's own identifier, not the payload's collector source.
    expect(storageCell(storageCapacity({ storage_source: null })).title).not.toContain('Source:');
  });

  it('says an unverified measurement needs a deployment to confirm it', () => {
    const unverified = storageCell(
      storageCapacity({ storage_used_percent: null, storage_missing_reason: 'unverified' }),
    );
    expect(unverified.text).toBe('Storage not verified');
    expect(unverified.title).toContain('a successful deployment verification');
    // The same sentence rides along on a measured cell: a verified figure can
    // go back to unverified when the filesystem is resized under it, and the
    // reader of the number needs to know that as much as the reader of the gap.
    const since = storageCell(storageCapacity({ storage_missing_reason: 'unverified' }));
    expect(since.text).toBe('35% · 335 / 1000 GiB');
    expect(since.title).toContain('a successful deployment verification');
    // No other reason gets the sentence: `disabled` is a decision, not a
    // verification still owed.
    expect(storageCell(storageCapacity()).title).not.toContain('confir');
  });
});

describe('one physical server', () => {
  it('shows the freshest fresh observation, and ages only what it shows', () => {
    const fresh = host({
      host: 'runner-a',
      capacity: capacity({
        sample_age_seconds: 12,
        freshness: 'fresh',
        cpu_percent: 11,
        inventory: inventory({ namespace: 'example-agent-a' }),
      }),
    });
    const stale = host({
      host: 'runner-b',
      capacity: capacity({
        sample_age_seconds: 400,
        freshness: 'stale',
        cpu_percent: 90,
        inventory: inventory({ namespace: 'example-agent-b' }),
      }),
      labels: { physical_host: 'runner-a' },
    });
    const facts = groupCapacityFacts([stale, fresh]);
    expect(facts.source?.host).toBe('runner-a');
    expect(facts.capacity?.cpu_percent).toBe(11);
    // The row still says something on it has expired.
    expect(facts.stale).toBe(true);
  });

  it('expires an observation locally once the page stops hearing from the pool', () => {
    // The server's `freshness` describes the moment it answered. A page that
    // has been open, or failing to poll, for another two minutes is showing a
    // reading that has since expired — and the stale marker has to say so, or
    // the age ticking up beside a "fresh" label is the one reading that looks
    // current and is not.
    const members = [host({ capacity: capacity({ sample_age_seconds: 5, freshness: 'fresh' }) })];
    const expiresAfterMs = (CAPACITY_FRESH_SECONDS - 5) * 1000 + 1;
    expect(groupCapacityFacts(members, 0).stale).toBe(false);
    expect(groupCapacityFacts(members, 30_000).stale).toBe(false);
    // The threshold is on the age by now, not on the wait: exactly at it the
    // reading is still current, and one millisecond later it is not.
    expect(groupCapacityFacts(members, expiresAfterMs - 1).stale).toBe(false);
    expect(groupCapacityFacts(members, expiresAfterMs).stale).toBe(true);
  });

  it('shows the newest expired observation, with its own age', () => {
    // Two expired environments. The older one happens to come first in the
    // array; pairing its counts with the newer one's age is how a row ends up
    // describing two machines at once.
    const older = host({
      host: 'older',
      capacity: capacity({
        sample_age_seconds: 3600,
        freshness: 'stale',
        sampled_at: '2026-09-11T11:34:00Z',
        inventory: inventory({ namespace: 'ns-old', running: 9, stopped: 0 }),
      }),
    });
    const newer = host({
      host: 'newer',
      capacity: capacity({
        sample_age_seconds: 120,
        freshness: 'stale',
        sampled_at: '2026-09-11T12:32:00Z',
        inventory: inventory({ namespace: 'ns-new', running: 2, stopped: 0 }),
      }),
    });

    const facts = groupCapacityFacts([older, newer]);
    const summary = facts.sandboxes;

    expect(summary.text).toBe('2 running · 0 stopped');
    expect(summary.explanation).toContain('newer');
    // The number and the CPU describe the same machine.
    expect(facts.source?.host).toBe('newer');
    // With nothing fresh, the newest expired observation is the fallback.
    expect(facts.capacity).toEqual(newer.capacity);
    expect(facts.stale).toBe(true);
  });

  it('does not treat an unidentified expired source as covered', () => {
    // An expired report with no namespace cannot be shown to be the same
    // environment as anything, so it is a source this server cannot see — not
    // a duplicate to be quietly deduped away. Hiding it is the failure that
    // cannot be recovered from; saying "Partial" when the two turn out to be
    // one machine is the failure that can.
    const fresh = host({
      host: 'fresh',
      capacity: capacity({
        sample_age_seconds: 5,
        inventory: inventory({ namespace: 'ns-a', running: 2, stopped: 0 }),
      }),
    });
    const anonymous = host({
      host: 'anonymous',
      capacity: capacity({
        sample_age_seconds: 3600,
        freshness: 'stale',
        inventory: inventory({ namespace: null, running: 9, stopped: 0 }),
      }),
    });

    const facts = groupCapacityFacts([fresh, anonymous]);

    expect(facts.sandboxes.partial).toBe(true);
    expect(facts.stale).toBe(true);
    expect(facts.sandboxes.text).toBe('2 observed · Partial');
    // The unidentified source is named in the panel, where an operator can
    // see that a whole environment is not being counted.
    expect(facts.sandboxes.perSource.map((line) => line.host)).toContain('anonymous');
  });

  it('does not treat the same namespace on an unproven host as covered', () => {
    // A rebuilt machine keeps its name, so a namespace alone does not survive
    // it: the same namespace on another boot id is another Docker host, and an
    // unknown boot id proves nothing either way.
    const fresh = host({
      host: 'fresh',
      capacity: capacity({
        sample_age_seconds: 5,
        linux_boot_id: 'boot-a',
        inventory: inventory({ namespace: 'ns-a', running: 2, stopped: 0 }),
      }),
    });
    const otherBoot = host({
      host: 'other-boot',
      capacity: capacity({
        sample_age_seconds: 3600,
        freshness: 'stale',
        linux_boot_id: 'boot-b',
        inventory: inventory({ namespace: 'ns-a', running: 9, stopped: 0 }),
      }),
    });
    const unknownBoot = host({
      host: 'unknown-boot',
      capacity: capacity({
        sample_age_seconds: 3600,
        freshness: 'stale',
        linux_boot_id: null,
        inventory: inventory({ namespace: 'ns-a', running: 9, stopped: 0 }),
      }),
    });

    expect(groupCapacityFacts([fresh, otherBoot]).sandboxes.partial).toBe(true);
    expect(groupCapacityFacts([fresh, unknownBoot]).sandboxes.partial).toBe(true);

    // The proof works both ways: same namespace, same known boot id, is a
    // superseded duplicate and nothing is missing. Replicas report at slightly
    // different moments; marking one a beat behind Partial would put the badge
    // on every healthy server.
    const sameBoot = host({
      host: 'same-boot',
      capacity: capacity({
        sample_age_seconds: 3600,
        freshness: 'stale',
        linux_boot_id: 'boot-a',
        inventory: inventory({ namespace: 'ns-a', running: 2, stopped: 0 }),
      }),
    });
    const covered = groupCapacityFacts([fresh, sameBoot]);
    expect(covered.sandboxes.text).toBe('2 running · 0 stopped');
    expect(covered.sandboxes.partial).toBe(false);
    expect(covered.sandboxes.reasons).toEqual([]);
    expect(covered.stale).toBe(false);
    // Both are still listed, so the panel can show which replica is behind.
    expect(covered.sandboxes.perSource.map((line) => line.host)).toEqual(['fresh', 'same-boot']);
  });

  it('has no source at all for a host that never reported', () => {
    const facts = groupCapacityFacts([host({ capacity: null })]);
    expect(facts.source).toBeNull();
    expect(facts.capacity).toBeNull();
    expect(facts.stale).toBe(false);
  });
});

describe('the time of the last expiry', () => {
  it('calls the same readings stale as the time it stands for, and moves only when one expires', () => {
    const ages = [12, 40.5, 95];
    const members = ages.map((age, index) =>
      host({ host: `h${index}`, capacity: capacity({ sample_age_seconds: age }) }),
    );
    const steps = new Set<number>();
    for (let elapsed = 0; elapsed <= 120_000; elapsed += 500) {
      const step = lastExpiryMs(members, elapsed);
      steps.add(step);
      for (const member of members)
        expect(groupCapacityFacts([member], step).stale).toBe(
          groupCapacityFacts([member], elapsed).stale,
        );
    }
    expect([...steps]).toEqual([0, 49_501, 78_001]);
  });
});

describe('ages advance monotonically', () => {
  it('adds locally observed elapsed time to the server figure', () => {
    expect(liveAgeSeconds(12, 5_000)).toBe(17);
    expect(liveAgeSeconds(12, 0)).toBe(12);
    // A backwards monotonic reading is ignored rather than reported.
    expect(liveAgeSeconds(12, -1_000)).toBe(12);
    expect(liveAgeSeconds(Number.NaN, 1_000)).toBe(1);
  });
});

describe('UTC time', () => {
  it('formats an instant the same way whichever offset spelling arrived', () => {
    expect(formatUtcTimestamp('2026-09-11T12:34:56Z')).toBe('2026-09-11 12:34 UTC');
    expect(formatUtcTimestamp('2026-09-11T12:34:56+00:00')).toBe('2026-09-11 12:34 UTC');
    expect(formatUtcTimestamp('2026-09-11T12:34:56.123456Z')).toBe('2026-09-11 12:34 UTC');
    expect(formatUtcTimestamp(null)).toBe('');
    expect(formatUtcTimestamp('not a time')).toBe('');
  });

  it('keeps the date off an hour-long axis and on the longer ones', () => {
    expect(formatUtcAxisTick(AT(4), '1h')).toBe('12:04');
    expect(formatUtcAxisTick(AT(4), '6h')).toBe('09-11 12:04');
    expect(formatUtcAxisTick(AT(4), '24h')).toBe('09-11 12:04');
  });
});
