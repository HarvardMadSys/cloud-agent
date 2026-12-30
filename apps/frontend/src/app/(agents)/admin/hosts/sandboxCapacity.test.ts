import { describe, expect, it } from 'vitest';

import { capacity, host, inventory } from './capacityTestFixtures';
import { summarizeSandboxes } from './sandboxCapacity';

describe('retained sandboxes', () => {
  it('names running and stopped and appends only non-zero other states', () => {
    expect(summarizeSandboxes([host()]).text).toBe('3 running · 7 stopped');
    const paused = summarizeSandboxes([
      host({
        capacity: capacity({
          inventory: inventory({
            other_states: { created: 0, paused: 1, restarting: 0, removing: 0, dead: 2 },
          }),
        }),
      }),
    ]);
    expect(paused.text).toBe('3 running · 7 stopped · 1 paused · 2 dead');
    expect(paused.partial).toBe(false);
  });

  it('counts one namespace once when several replicas report it', () => {
    const older = host({
      host: 'runner-a',
      capacity: capacity({
        sampled_at: '2026-09-11T12:34:01Z',
        inventory: inventory({ running: 3, stopped: 7 }),
      }),
    });
    const newer = host({
      host: 'runner-b',
      capacity: capacity({
        sampled_at: '2026-09-11T12:35:01Z',
        inventory: inventory({ running: 4, stopped: 9 }),
      }),
    });
    const summary = summarizeSandboxes([older, newer]);
    // Three replicas of one deployment are one Docker host seen three times.
    expect(summary.text).toBe('4 running · 9 stopped');
    expect(summary.partial).toBe(false);
    // Both reports are still listed, so the panel can show what each said.
    expect(summary.perSource.map((line) => line.host)).toEqual(['runner-b', 'runner-a']);
  });

  it('adds distinct explicitly named namespaces on the same boot', () => {
    const summary = summarizeSandboxes([
      host({ host: 'runner-a', capacity: capacity({ inventory: inventory() }) }),
      host({
        host: 'runner-b',
        capacity: capacity({
          inventory: inventory({ namespace: 'example-agent-runc', running: 1, stopped: 2 }),
        }),
      }),
    ]);
    expect(summary.text).toBe('4 running · 9 stopped');
    expect(summary.partial).toBe(false);
  });

  it('lists per-environment counts rather than a sum it cannot prove', () => {
    const summary = summarizeSandboxes([
      host({ host: 'runner-a', capacity: capacity({ inventory: inventory() }) }),
      host({
        host: 'runner-b',
        capacity: capacity({
          // No boot id: nothing proves this is the same Docker host as runner-a.
          linux_boot_id: null,
          inventory: inventory({ namespace: 'example-agent-runc', running: 1, stopped: 2 }),
        }),
      }),
    ]);
    expect(summary.text).toBe(
      'example-agent-kata 3 running · 7 stopped | example-agent-runc 1 running · 2 stopped',
    );
    expect(summary.partial).toBe(true);
    expect(summary.reasons).toContain('sources_not_summed');
    expect(summary.explanation).toContain('cannot be proven');
  });

  it('says of counts it cannot add that an expired one is not among them', () => {
    const summary = summarizeSandboxes(
      [
        host({ host: 'runner-a', capacity: capacity() }),
        host({
          host: 'runner-b',
          capacity: capacity({
            linux_boot_id: null,
            inventory: inventory({ namespace: 'example-agent-runc' }),
          }),
        }),
        host({
          host: 'runner-c',
          capacity: capacity({ inventory: inventory({ namespace: 'example-agent-old' }) }),
        }),
      ],
      (member) => member.host === 'runner-c',
    );
    expect(summary.explanation).toContain('cannot be proven');
    expect(summary.reasons).toEqual(['sources_not_summed', 'source_stale']);
  });

  it('reports a partial count as a lower bound and carries its reason', () => {
    const summary = summarizeSandboxes([
      host({
        capacity: capacity({
          inventory: inventory({
            status: 'partial',
            running: 3,
            stopped: null,
            reason: 'unknown_state',
          }),
        }),
      }),
    ]);
    expect(summary.text).toBe('3 observed · Partial');
    expect(summary.partial).toBe(true);
    expect(summary.reasons).toEqual(['unknown_state']);
  });

  it('shows Unavailable, never zero, and Not measured when nothing was ever reported', () => {
    const unavailable = summarizeSandboxes([
      host({
        capacity: capacity({
          inventory: inventory({
            status: 'unavailable',
            running: null,
            stopped: null,
            other_states: null,
            reason: 'docker_timeout',
          }),
        }),
      }),
    ]);
    expect(unavailable.text).toBe('Unavailable');
    expect(unavailable.reasons).toEqual(['docker_timeout']);
    expect(summarizeSandboxes([host({ capacity: null })]).text).toBe('Not measured');
    expect(summarizeSandboxes([]).text).toBe('Not measured');
  });

  it('treats an unattributable report as partial rather than as a total', () => {
    const summary = summarizeSandboxes([
      host({ capacity: capacity({ inventory: inventory({ namespace: null }) }) }),
    ]);
    expect(summary.text).toBe('10 observed · Partial');
    expect(summary.reasons).toContain('namespace_unset');
  });

  it('marks the total partial when one source could not count everything', () => {
    const summary = summarizeSandboxes([
      host({ host: 'runner-a', capacity: capacity({ inventory: inventory() }) }),
      host({
        host: 'runner-b',
        capacity: capacity({
          inventory: inventory({
            namespace: 'example-agent-runc',
            status: 'unavailable',
            running: null,
            stopped: null,
            other_states: null,
            reason: 'docker_timeout',
          }),
        }),
      }),
    ]);
    expect(summary.text).toBe('10 observed · Partial');
    expect(summary.reasons).toEqual(['docker_timeout']);
  });

  it('does not count a record that is neither reporting nor reporting anything', () => {
    // The row a rename leaves behind: the machine's previous identity, offline
    // since it stopped answering under that name, and never having sent an
    // observation. It is not a source this page can be short of — its
    // containers, if it has any, are on this same Docker host under the name
    // that is still reporting.
    const summary = summarizeSandboxes([
      host({
        host: 'rtx6000b-kata',
        status: 'online',
        capacity: capacity({ inventory: inventory({ running: 0, stopped: 18 }) }),
      }),
      host({ host: 'rtx6000b', status: 'offline', capacity: null }),
    ]);

    expect(summary.text).toBe('0 running · 18 stopped');
    expect(summary.partial).toBe(false);
    expect(summary.reasons).toEqual([]);
  });

  it('still bounds the total when a *reporting* enrollment sent no observation', () => {
    // The case the lower bound exists for: a runner alive on this machine whose
    // first observation has not arrived, holding containers the page cannot
    // see, so the machines that did report are not the whole machine. Silence
    // from a machine that is answering is a gap; silence from a record that is
    // not answering is not.
    const summary = summarizeSandboxes([
      host({ host: 'runner-a', status: 'online', capacity: capacity({ inventory: inventory() }) }),
      host({ host: 'runner-b', status: 'online', capacity: null }),
      host({ host: 'runner-old', status: 'offline', capacity: null }),
    ]);

    expect(summary.text).toBe('10 observed · Partial');
    expect(summary.partial).toBe(true);
    expect(summary.reasons).toEqual(['inventory_not_reported']);
  });

  it('keeps the newest report of a namespace in any order, and the later receipt on a tie', () => {
    const newer = host({
      host: 'runner-new',
      capacity: capacity({
        sampled_at: '2026-09-11T12:35:01Z',
        inventory: inventory({ running: 4, stopped: 9 }),
      }),
    });
    const older = host({
      host: 'runner-old',
      capacity: capacity({
        sampled_at: '2026-09-11T12:34:01Z',
        inventory: inventory({ running: 3, stopped: 7 }),
      }),
    });
    const summary = summarizeSandboxes([newer, older]);
    expect(summary.text).toBe('4 running · 9 stopped');

    // Two replicas sampled at the same instant: the one received later counts.
    const receivedFirst = host({
      host: 'runner-first',
      capacity: capacity({
        received_at: '2026-09-11T12:34:31Z',
        inventory: inventory({ running: 1, stopped: 1 }),
      }),
    });
    const receivedLater = host({
      host: 'runner-later',
      capacity: capacity({
        received_at: '2026-09-11T12:34:41Z',
        inventory: inventory({ running: 2, stopped: 2 }),
      }),
    });
    expect(summarizeSandboxes([receivedFirst, receivedLater]).text).toBe('2 running · 2 stopped');
    expect(summarizeSandboxes([receivedLater, receivedFirst]).text).toBe('2 running · 2 stopped');
  });

  it('lists each report’s own reasons first, then the gaps among the reports', () => {
    const summary = summarizeSandboxes(
      [
        host({
          host: 'runner-a',
          capacity: capacity({
            inventory: inventory({
              status: 'partial',
              reason: 'unknown_state',
              duplicate_sandbox_id: true,
            }),
          }),
        }),
        host({
          host: 'runner-b',
          capacity: capacity({ inventory: inventory({ namespace: null }) }),
        }),
        host({ host: 'runner-c', status: 'online', capacity: null }),
        host({
          host: 'runner-d',
          capacity: capacity({
            freshness: 'stale',
            inventory: inventory({
              namespace: 'example-agent-runc',
              status: 'unavailable',
              running: null,
              stopped: null,
              other_states: null,
              reason: 'docker_timeout',
            }),
          }),
        }),
      ],
      (member) => member.host === 'runner-d',
    );

    expect(summary.text).toBe('10 observed · Partial');
    expect(summary.reasons).toEqual([
      'unknown_state',
      'duplicate_sandbox_id',
      'docker_timeout',
      'namespace_unset',
      'inventory_not_reported',
    ]);
    expect(summary.stale).toBe(true);
    expect(summary.explanation).toContain('runner-d');
  });

  it('leaves the explanation to the reason when a report’s own status is all that is partial', () => {
    const summary = summarizeSandboxes([
      host({
        capacity: capacity({
          inventory: inventory({ status: 'partial', reason: 'unknown_state' }),
        }),
      }),
    ]);
    expect(summary.text).toBe('10 observed · Partial');
    expect(summary.reasons).toEqual(['unknown_state']);
    expect(summary.explanation).toBeNull();
  });
});

describe('one physical server', () => {
  it('excludes an expired source from the current sandbox count', () => {
    // Two environments behind one physical name, one of them measured an hour
    // ago. Adding them states a total for a machine nobody measured: the old
    // one still holds containers that have since been stopped and cannot know
    // about any started since. It is excluded, named, and the total becomes a
    // lower bound.
    const now = host({
      host: 'runner-now',
      labels: { physical_host: 'box' },
      capacity: capacity({
        sample_age_seconds: 5,
        inventory: inventory({ namespace: 'example-a', running: 2, stopped: 0 }),
      }),
    });
    const old = host({
      host: 'runner-old',
      labels: { physical_host: 'box' },
      capacity: capacity({
        sample_age_seconds: 3600,
        freshness: 'stale',
        inventory: inventory({ namespace: 'example-b', running: 9, stopped: 0 }),
      }),
    });

    const summary = summarizeSandboxes([now, old], (member) => member.host === 'runner-old');

    expect(summary.text).toBe('2 observed · Partial');
    expect(summary.partial).toBe(true);
    // Said once: the explanation names the source.
    expect(summary.reasons).toEqual([]);
    expect(summary.explanation).toContain('runner-old');

    // Both sources are still listed, each with the time it belongs to.
    expect(summary.perSource.map((line) => line.host)).toEqual(['runner-now', 'runner-old']);
    expect(summary.perSource[1].counts).toBe('9 running · 0 stopped');
  });

  it('shows a last observation as stale rather than as the current count', () => {
    // Nothing current was measured, so there is no total to give. The last
    // reading is still worth showing — with the host and the fact that it has
    // expired attached to it, and with nothing counted as current.
    const only = host({
      host: 'runner-old',
      capacity: capacity({
        sample_age_seconds: 3600,
        freshness: 'stale',
        inventory: inventory({ running: 9, stopped: 0 }),
      }),
    });

    const summary = summarizeSandboxes([only], () => true);

    expect(summary.text).toBe('9 running · 0 stopped');
    expect(summary.staleOnly).toBe(true);
    expect(summary.partial).toBe(true);
    expect(summary.stale).toBe(true);
    expect(summary.explanation).toContain('runner-old');
  });

  it('never turns an unavailable listing into zero, however old it is', () => {
    // A listing that timed out has no counts at all. Showing it as the last
    // observation is right; showing the nulls it carries as zeroes would state
    // a number that was never measured, and this is the one branch where that
    // could happen — the fresh path refuses unavailable reports already.
    const failed = host({
      host: 'runner-a',
      capacity: capacity({
        sample_age_seconds: 3600,
        freshness: 'stale',
        inventory: inventory({
          status: 'unavailable',
          running: null,
          stopped: null,
          other_states: null,
          reason: 'docker_timeout',
        }),
      }),
    });

    const summary = summarizeSandboxes([failed], () => true);

    expect(summary.text).toBe('Unavailable');
    expect(summary.staleOnly).toBe(false);
    expect(summary.reasons).toContain('docker_timeout');
  });

  it('never renders the unknown counts of a partial listing as zero', () => {
    // The heartbeat model accepts `partial` with every count null and a
    // reason, which is the honest shape a listing gets when it can say what
    // happened but not how many. Formatting those nulls as zeroes states a
    // very specific nothing.
    const nothingCounted = host({
      host: 'nothing',
      capacity: capacity({
        sample_age_seconds: 3600,
        freshness: 'stale',
        inventory: inventory({
          status: 'partial',
          running: null,
          stopped: null,
          other_states: null,
          reason: 'unknown_state',
        }),
      }),
    });
    const someCounted = host({
      host: 'some',
      capacity: capacity({
        sample_age_seconds: 3600,
        freshness: 'stale',
        inventory: inventory({
          status: 'partial',
          running: 2,
          stopped: null,
          reason: 'unknown_state',
        }),
      }),
    });

    const none = summarizeSandboxes([nothingCounted], () => true);
    expect(none.text).toBe('Unavailable');
    expect(none.staleOnly).toBe(false);
    expect(none.perSource[0].counts).toBe('Not counted');

    const some = summarizeSandboxes([someCounted], () => true);
    expect(some.text).toBe('2 observed');
    expect(some.text).not.toContain('stopped');
    expect(some.staleOnly).toBe(true);
    expect(some.perSource[0].counts).toBe('2 observed');
  });
});
