import { describe, expect, it } from 'vitest';

import type { ToldSpan } from '@/lib/trajectory/spans';
import { attemptLog, happened, told } from '@/test/trajectories';
import { eventFields } from './eventStep';
import type { RunOutcome } from './runOutcome';

type Fields = Omit<Partial<ToldSpan>, 'no' | 'data' | 'name'>;

const fieldsOf = (
  name: string | null,
  data: ToldSpan['data'] = {},
  { outcome = null, ...fields }: Fields & { outcome?: RunOutcome | null } = {},
) => eventFields(attemptLog([told('event', { name, data, ...fields })]).spans[0], outcome);

const FAILED = { state: 'failed' } as const;

describe('an event', () => {
  it.each([
    ['workspace', ['started', 'workspace_preparing', 'checked_out', 'shared_workspace_settled']],
    ['runtime', ['init', 'api_retry', 'rate_limit', 'compaction_start', 'result', 'error', 'raw']],
    ['system', ['attempt_superseded', 'constructor', 'something_new']],
    ['tool', ['diff']],
  ])('is of the %s by its name', (actor, names) => {
    expect(names.map((name) => fieldsOf(name).actor)).toEqual(names.map(() => actor));
  });

  it('is named as it was recorded', () => {
    expect(fieldsOf('rate_limit')).toMatchObject({
      kind: 'event',
      lane: 'other',
      label: 'rate_limit',
    });
    expect(fieldsOf('diff').lane).toBe('tools');
    expect(fieldsOf(null).label).toBe('event');
    expect(fieldsOf('runtime_log').labelKey).toBe('runtimeRecords');
  });

  it.each(['error', 'attempt_aborted', 'attempt_superseded', 'diff'])(
    'named %s counts as a step',
    (name) => {
      expect(fieldsOf(name).diagnostic).toBeUndefined();
    },
  );

  it.each([
    'init',
    'started',
    'result',
    'usage',
    'rate_limit',
    'context_injection',
    'compaction_start',
    'background_task_ended',
    'something_new',
  ])('named %s counts only when it failed', (name) => {
    expect(fieldsOf(name)).toMatchObject({ diagnostic: true, status: 'recorded' });
    expect(fieldsOf(name, {}, FAILED).diagnostic).toBeUndefined();
    expect(fieldsOf(name, {}, FAILED).status).toBe('failed');
  });

  it.each(['unread', 'unopened', 'agent', 'raw', 'runtime_log', 'turn_diff'])(
    'named %s is bookkeeping, however it came out',
    (name) => {
      expect(fieldsOf(name).diagnostic).toBe(true);
      expect(fieldsOf(name, {}, FAILED)).toMatchObject({ diagnostic: true });
      expect(fieldsOf(name).listed).toBeUndefined();
    },
  );

  it('that tells of an error failed, even one that a stop brought about', () => {
    for (const state of ['done', 'failed', 'stopped'] as const) {
      expect(fieldsOf('error', {}, { state }).status).toBe('failed');
    }
  });

  it('that stopped or goes on did not fail', () => {
    for (const state of ['open', 'stopped'] as const) {
      expect(fieldsOf('compaction_start', {}, { state }).status).toBe('recorded');
    }
  });
});

describe('a model request that was sent again', () => {
  it.each(['done', 'failed', 'open'] as const)('is listed without a number (%s)', (state) => {
    expect(fieldsOf('api_retry', { attempt: 1, max_retries: 5 }, { state })).toMatchObject({
      label: 'api_retry',
      detail: 'attempt: 1 · max_retries: 5',
      status: 'recorded',
      diagnostic: true,
      listed: true,
    });
  });
});

describe('the line of an event', () => {
  it('is its words alone', () => {
    const facts = { subtype: 'success', terminal_reason: 'api_error' };
    expect(fieldsOf('error', facts, { output: 'API Error:\n 500' }).detail).toBe('API Error: 500');
  });

  it('is its plain facts where it has no words', () => {
    const facts = {
      status: 'started',
      percent: 0,
      forced: false,
      note: '',
      usage_scope: 'attempt',
      usage: { input_tokens: 3 },
      steps: ['install'],
    };
    for (const output of [null, '', ' ']) {
      expect(fieldsOf('compaction_start', facts, { output }).detail).toBe(
        'status: started · percent: 0 · forced: false',
      );
    }
  });

  it('is never the answer that a turn’s result repeats', () => {
    expect(fieldsOf('result', { num_turns: 3 }, { output: 'All done.' }).detail).toBe(
      'num_turns: 3',
    );
    expect(fieldsOf('result', {}, { output: 'All done.' }).detail).toBe('');
  });

  it('is one line, cut at its end', () => {
    const { detail } = fieldsOf('error', {}, { output: 'word\n'.repeat(100) });
    expect(detail).toHaveLength(160);
    expect(detail).toMatch(/^word word .*…$/);
  });
});

describe('a notification of Codex that nothing here reads', () => {
  const notice = (params: unknown) =>
    fieldsOf('config/warning', { notification: { method: 'config/warning', params } });

  it('counts as a step of the runtime', () => {
    expect(notice({ summary: 'Old key' })).toMatchObject({
      actor: 'runtime',
      label: 'config/warning',
      status: 'recorded',
    });
    expect(notice({}).diagnostic).toBeUndefined();
  });

  it.each([
    [{ summary: 'Old key', message: 'Use the new one' }, 'Old key'],
    [{ message: 'Use the new one' }, 'Use the new one'],
    [{ error: { code: 7 } }, '{"code":7}'],
    [{ path: 'config.toml' }, '{"path":"config.toml"}'],
    [undefined, '{}'],
  ])('with %j reads %s', (params, detail) => {
    expect(notice(params).detail).toBe(detail);
  });
});

describe('a result whose call is not known', () => {
  const result = (fields: Fields) => fieldsOf('tool_result', { tool_use_id: 'toolu_9' }, fields);

  it('is a step among the calls, with what came back', () => {
    expect(result({ output: 'one\ntwo', facts: { exit_code: 0 } })).toEqual({
      kind: 'tool',
      lane: 'tools',
      actor: 'tool',
      label: 'Tool result',
      labelKey: 'toolResult',
      detail: 'one two',
      status: 'recorded',
      result: { text: 'one\ntwo', isError: false, exitCode: 0 },
    });
  });

  it.each([
    [{ state: 'failed', facts: { exit_code: 2 } }, 'failed', true],
    [{ facts: { status: 'skipped' } }, 'skipped', false],
  ] as const)('of %j is %s', (fields, status, isError) => {
    expect(result(fields)).toMatchObject({ status, result: { isError } });
  });
});

describe('the host’s count of failed calls', () => {
  const count = (outcome: RunOutcome | null, output = '2 tool calls failed') =>
    fieldsOf('error', {}, { ...FAILED, output, outcome });

  it.each([
    ['completed', 'runCompleted', 'completed', '2 recovered tool errors'],
    ['failed', 'runFailed', 'failed', '2 tool calls failed'],
    ['stopped', 'runStopped', 'cancelled', '2 tool calls failed'],
    ['cancelled', 'runCancelled', 'cancelled', '2 tool calls failed'],
    [null, 'toolErrors', 'recorded', '2 tool calls failed'],
  ] as const)('ends a run that was %s', (outcome, labelKey, status, detail) => {
    const fields = count(outcome);
    expect(fields).toMatchObject({
      labelKey,
      status,
      detail,
      runOutcome: { outcome, toolErrors: 2 },
    });
    expect(fields.diagnostic).toBeUndefined();
  });

  it('is no other error, whatever the run ended as', () => {
    const other = count('completed', 'One of 2 tool calls failed');
    expect(other).toMatchObject({ label: 'error', status: 'failed' });
    expect(other.runOutcome).toBeUndefined();
  });
});

it('keeps what the runtime reported about the harness it started', () => {
  const { harness } = eventFields(
    attemptLog([happened('init', { harness: { tools: ['Bash'] }, model: 'glm-5.1' })]).spans[0],
    null,
  );
  expect(harness).toMatchObject({ tools: ['Bash'], model: 'glm-5.1' });
  expect(fieldsOf('init', { model: 'glm-5.1' })).not.toHaveProperty('harness');
});
