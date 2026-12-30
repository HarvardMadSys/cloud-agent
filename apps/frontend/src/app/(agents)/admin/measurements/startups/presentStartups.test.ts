// @vitest-environment node
import { describe, expect, it } from 'vitest';

import { inTimeZone } from '@/test/timeZone';

import { groupKey, groupRows, heldTo, recordedLate, stageRows, whyNone } from './presentStartups';
import { NO_STARTUP_SELECTION } from './startupSelection';
import {
  noStartups,
  startupGroup,
  startupStage,
  startupSummary,
  UNTIL,
} from './startupTestFixtures';

inTimeZone('America/New_York');

describe('groupRows', () => {
  it('names the path and the agent, and says what the times leave out', () => {
    const [row] = groupRows([startupGroup()]);
    expect(row).toMatchObject({
      label: 'New sandbox',
      detail: 'Claude Code 2.1.0',
      samples: 86,
      excluded: { label: '2 failed', failed: true },
      p50: { display: '6.93 s' },
    });
    expect(groupRows([startupGroup({ failed: 0 })])[0].excluded).toBeNull();
  });

  it('says the isolation only where the groups differ in it', () => {
    const rows = groupRows([
      startupGroup(),
      startupGroup({ execution_profile: 'a-newer-profile' }),
    ]);
    expect(rows.map(({ detail }) => detail)).toEqual([
      expect.stringMatching(/^Claude Code 2\.1\.0 · /),
      'Claude Code 2.1.0 · a-newer-profile',
    ]);
  });

  it('shows what was not recorded as missing, and selects it by name', () => {
    const [row] = groupRows([
      startupGroup({ path: null, runtime_version: null, p50_ms: null, min_ms: null }),
    ]);
    expect(row).toMatchObject({
      label: 'Path not recorded',
      detail: 'Claude Code version not recorded',
      narrows: { agent: 'claude-code', version: 'unknown', path: 'unknown' },
      min: { exact: null },
      p50: { exact: null },
    });
    expect(row.p50!.display).not.toMatch(/\d/);
  });

  it('keeps the rows apart that select the same startups', () => {
    const rows = groupRows([startupGroup({ path: null }), startupGroup({ path: 'unknown' })]);
    expect(rows[0].key).toBe(groupKey(rows[0].narrows!));
    expect(rows[1].key).not.toBe(rows[0].key);
  });

  it('shows a path that this release does not know as it came', () => {
    expect(groupRows([startupGroup({ path: 'a_newer_path' })])[0].label).toBe('a_newer_path');
  });
});

describe('heldTo', () => {
  const none = { agent: null, version: null, profile: null, path: null };
  it.each([
    [{}, null],
    [{ path: 'reuse_live' }, 'Live sandbox reused'],
    [{ path: 'unknown' }, 'Path not recorded'],
    [{ agent: 'codex', version: '0.98.0', path: 'new_group' }, 'New sandbox · Codex 0.98.0'],
    [{ agent: 'codex' }, 'Codex'],
    [{ version: '0.98.0' }, 'Version 0.98.0'],
  ])('of %j is %s', (held, words) => {
    expect(heldTo({ ...none, ...held })).toBe(words);
  });
});

describe('stageRows', () => {
  const inside = { part: 'sandbox_manager', within: 'supervisor_acquire' } as const;
  const stages = [
    startupStage('claim', [9, 10, 20]),
    startupStage('supervisor_acquire', [9, 100, 300]),
    startupStage('container_start', [9, 90, 5_000], inside),
    startupStage('checkout', [9, 1, 900]),
    startupStage(null, [1, null, null], { failed: 1 }),
  ];

  it('keeps their order, and says which ran inside another and who ran it', () => {
    expect(
      stageRows(stages).map(({ name, inside: within, bySandboxManager }) => [
        name,
        within,
        bySandboxManager,
      ]),
    ).toEqual([
      ['Taking the turn', false, false],
      ['Getting the sandbox', false, false],
      ['Starting the container', true, true],
      ['Checking out the code', false, false],
      ['Unknown stage', false, false],
    ]);
    expect(stageRows(stages)[4].p50.exact).toBeNull();
  });

  it('shows the slowest first, each with the stage it ran inside', () => {
    expect(stageRows(stages, 2).map(({ recorded }) => recorded)).toEqual([
      'supervisor_acquire',
      'container_start',
    ]);
  });
});

describe('whyNone', () => {
  const why = (over: Parameters<typeof noStartups>[0], server: string | null = null) =>
    whyNone(noStartups(over), NO_STARTUP_SELECTION, server);

  it('is nothing for a period with startups', () => {
    expect(whyNone(startupSummary(), NO_STARTUP_SELECTION, null)).toBeNull();
  });

  it('says that no turn started, and on which server', () => {
    expect(why({})).toBe('No turn started in the last 7 days.');
    expect(why({}, 'atlas')).toBe('No turn started on atlas in the last 7 days.');
  });

  it('does not say that no turn started where one began without a startup', () => {
    expect(why({ attempts: 3 })).toBe('No startup was recorded in the last 7 days.');
    expect(why({ attempts: 3, never_started: 3 })).toBe(
      'No startup in the last 7 days. 3 runs ended before their startup began.',
    );
    expect(why({ attempts: 1, never_started: 1 })).toBe(
      'No startup in the last 7 days. 1 run ended before its startup began.',
    );
  });

  it('says that nothing is recorded yet', () => {
    expect(why({ recorded_since: null })).toBe(
      'No startup has been recorded yet. Every turn records its own.',
    );
  });

  it('says since when they are recorded, for a period that begins or lies before', () => {
    expect(why({ recorded_since: '2026-12-27T12:00:00Z' })).toMatch(
      /^No turn started in the last 7 days\. Startups are recorded since 27 Dec( 2026)?, 07:00\.$/,
    );
    expect(why({ recorded_since: UNTIL })).toMatch(
      /^Startups are recorded since 28 Dec( 2026)?, 09:30, after this period\.$/,
    );
  });
});

it('knows a period that begins before the first stage was recorded', () => {
  expect(recordedLate(startupSummary())).toBeNull();
  expect(recordedLate(startupSummary({ recorded_since: null }))).toBeNull();
  const late = '2026-12-27T12:00:00Z';
  expect(recordedLate(startupSummary({ recorded_since: late }))).toBe(late);
});
