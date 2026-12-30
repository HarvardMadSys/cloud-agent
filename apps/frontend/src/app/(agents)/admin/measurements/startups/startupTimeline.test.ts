// @vitest-environment node
import { describe, expect, it } from 'vitest';

import type { Span } from '@/lib/api/agents/spans';

import { GAP_NAME } from '../present';
import { isCutOff, startupTimeline } from './startupTimeline';
import { SPANS, stageSpan } from './startupTestFixtures';

const rowsOf = (spans: Span[]) => startupTimeline({ spans, status: 'finished' })!.rows;
const lines = (spans: Span[]) =>
  rowsOf(spans).map(({ depth, name, startUs, durationUs }) => [depth, name, startUs, durationUs]);
const MS = 1_000;

describe('whether a stage never ended', () => {
  it.each<[Span['state'], string, boolean]>([
    ['open', 'superseded', true],
    ['open', 'aborted', true],
    ['open', 'finished', true],
    ['open', 'running', false],
    ['done', 'superseded', false],
    ['failed', 'finished', false],
    ['stopped', 'finished', false],
  ])('%s in a run that is %s: %s', (state, runStatus, cutOff) => {
    expect(isCutOff(state, runStatus)).toBe(cutOff);
  });
});

describe('startupTimeline', () => {
  it('puts the whole startup first and its stages in the order they began', () => {
    const { rows, totalUs } = startupTimeline({ spans: SPANS, status: 'finished' })!;
    expect(totalUs).toBe(6_930 * MS);
    expect(rows[0]).toMatchObject({ name: 'Whole startup', whole: true, durationUs: 6_930 * MS });
    expect(rows.map(({ name }) => name).slice(1, 5)).toEqual([
      'Taking the turn',
      'Cloning the repository',
      'Checking the server',
      'Reserving the sandbox',
    ]);
    // None has a share: they overlap, so they are no parts of a sum.
    expect(rows.every(({ share }) => share === null)).toBe(true);
  });

  it('shows the Sandbox Manager’s stages inside the runner’s that called it', () => {
    const rows = rowsOf(SPANS);
    const at = rows.findIndex(({ name }) => name === 'Getting the sandbox');
    expect(rows[at]).toMatchObject({ depth: 0, source: null });
    expect(rows.slice(at + 1, at + 4)).toMatchObject([
      { name: 'Setting network rules', depth: 1, source: 'sandbox_manager' },
      { name: 'Creating the container', depth: 1, source: 'sandbox_manager' },
      { name: 'Starting the container', depth: 1, source: 'sandbox_manager' },
    ]);
    expect(rows[at + 4]).toMatchObject({ depth: 0, source: null });
  });

  it('keeps stages that ran at the same time at their own places', () => {
    const [, clone, sandbox] = lines([
      stageSpan(1, 'startup', [0, 1_000], { parent: 0 }),
      stageSpan(2, 'clone', [0, 900]),
      stageSpan(3, 'supervisor_acquire', [100, 900]),
    ]);
    expect(clone).toEqual([0, 'Cloning the repository', 0, 900 * MS]);
    expect(sandbox).toEqual([0, 'Getting the sandbox', 100 * MS, 900 * MS]);
  });

  it('has a row for an interval that no stage covers, and none for one that a clone covers', () => {
    expect(
      lines([
        stageSpan(1, 'startup', [0, 1_000], { parent: 0 }),
        stageSpan(2, 'clone', [0, 500]),
        stageSpan(3, 'claim', [0, 100]),
        stageSpan(4, 'checkout', [400, 200]),
        stageSpan(5, 'prompt_dispatch', [800, 100]),
      ]).filter(([, name]) => name === GAP_NAME),
    ).toEqual([
      [0, GAP_NAME, 600 * MS, 200 * MS],
      [0, GAP_NAME, 900 * MS, 100 * MS],
    ]);
  });

  it('shows the name of a stage that this release does not know as it came', () => {
    expect(rowsOf(SPANS).map(({ name }) => name)).toContain('a_newer_stage');
  });

  it('says how a stage stands that did not end well', () => {
    const spans = [
      stageSpan(1, 'startup', [0, 100], { parent: 0, state: 'failed' }),
      stageSpan(2, 'clone', [0, 100], { state: 'failed' }),
      stageSpan(3, 'checkout', [10, null], { state: 'open' }),
      stageSpan(4, 'environment', [30, 20], { state: 'stopped' }),
    ];
    const standings = (status: string) =>
      startupTimeline({ spans, status })!.rows.map(({ problem, standing }) => [problem, standing]);
    const before = [
      ['Failed', undefined],
      ['Failed', undefined],
    ];
    expect(standings('running')).toEqual([...before, [null, 'Under way'], [null, 'Stopped']]);
    expect(standings('superseded')).toEqual([...before, ['Cut off', undefined], [null, 'Stopped']]);
  });

  it('gives no length to a stage without one, and no place to one without a beginning', () => {
    const spans = [
      stageSpan(1, 'startup', [0, null], { parent: 0, state: 'open' }),
      stageSpan(2, 'reserve', [null, 40]),
      stageSpan(3, 'claim', [0, 30]),
      stageSpan(4, 'supervisor_acquire', [200, null], { state: 'open' }),
    ];
    const { rows, totalUs } = startupTimeline({ spans, status: 'running' })!;
    // As long as what is known of it.
    expect(totalUs).toBe(30 * MS);
    expect(rows[0]).toMatchObject({ name: 'Whole startup', durationUs: null });
    expect(
      rows.slice(1).map(({ name, startUs, durationUs }) => [name, startUs, durationUs]),
    ).toEqual([
      ['Taking the turn', 0, 30 * MS],
      [GAP_NAME, 30 * MS, 170 * MS],
      ['Getting the sandbox', 200 * MS, null],
      ['Reserving the sandbox', null, 40 * MS],
    ]);
  });

  it('shows a stage inside one that was not kept as the startup’s own', () => {
    expect(
      lines([
        stageSpan(1, 'startup', [0, 100], { parent: 0 }),
        stageSpan(9, 'cli_spawn', [0, 100], { parent: 7 }),
      ])[1],
    ).toEqual([0, 'Starting the agent’s process', 0, 100 * MS]);
  });

  it('is nothing for an attempt without a startup', () => {
    expect(startupTimeline({ spans: [], status: 'finished' })).toBeNull();
    const attempt = stageSpan(0, 'attempt', [0, 10], { kind: 'attempt' });
    expect(startupTimeline({ spans: [attempt], status: 'finished' })).toBeNull();
  });
});
