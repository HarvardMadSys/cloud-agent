import { describe, expect, it } from 'vitest';

import { attemptLog, happened } from '@/test/trajectories';
import { eventRow, lifecyclePhaseLabel, toolErrorCount } from './events';
import { ownerFailureMessage } from './jobState';

const AT = '2026-12-20T10:00:00Z';

function rowOf(...event: Parameters<typeof happened>) {
  return eventRow(attemptLog([happened(...event)]).spans[0]);
}

const error = (output: unknown) => rowOf('error', {}, { state: 'failed', output });

describe('an error', () => {
  it("says the agent stopped responding, without its server's internal requests", () => {
    const failure =
      'agent server failed: event stream lost: timed out; native abort failed: POST /session/ses_a/abort failed: timed out';
    const text = 'The agent stopped responding, so this response could not finish.';
    expect(error(failure)).toEqual({ kind: 'lifecycle', text });
    // The turn's own row words the same stored reason through this.
    expect(ownerFailureMessage(failure)).toBe(text);
  });

  it.each([
    ['sandbox failed: exit 137', 'The sandbox failed while running this response.'],
    ['Repository not found', 'Repository not found'],
    [
      'Failed to authenticate. API Error: 403 This account has no active API key',
      'Failed to authenticate. API Error: 403 This account has no active API key',
    ],
    [null, 'An error occurred'],
    ['', 'An error occurred'],
  ])('gives the owner’s reading of %j', (output, text) => {
    expect(error(output)).toEqual({ kind: 'lifecycle', text });
  });

  it('shows the words of an agent as said, even one named like a built-in', () => {
    for (const word of ['__proto__', 'constructor']) {
      expect(error(`agent reported an error: ${word}`)).toEqual({ kind: 'lifecycle', text: word });
    }
    expect(lifecyclePhaseLabel('__proto__')).toEqual({ text: '  proto  ', milestone: false });
    expect(lifecyclePhaseLabel('constructor')).toEqual({ text: 'constructor', milestone: false });
  });

  it("leaves a CLI's own debug lines out of what the owner reads", () => {
    // Claude Code lists them among an `error_during_execution` result's reasons.
    expect(error('[ede_diagnostic] result_type=user last_content_type=n/a')).toBeNull();
    expect(
      error('agent reported an error: overloaded; [ede_diagnostic] result_type=user'),
    ).toMatchObject({ text: 'overloaded' });
    expect(
      error('Reached maximum number of turns (8); [ede_diagnostic] result_type=assistant'),
    ).toMatchObject({ text: 'Reached maximum number of turns (8)' });
  });

  it.each(['1 tool call(s) failed', '1 tool call failed', '3 tool calls failed'])(
    'has no row for the host’s count %j: each call says so itself',
    (count) => {
      expect(error(count)).toBeNull();
    },
  );
});

describe('a retry of a request to the model', () => {
  it('has the numbers that the CLI recorded', () => {
    const data = { attempt: 2, max_retries: 10, retry_delay_ms: 1500, error_status: 503 };
    expect(rowOf('api_retry', data, { started_at: AT })).toEqual({
      kind: 'model_retry',
      attempt: 2,
      maxRetries: 10,
      delayMs: 1500,
      unavailable: true,
      at: AT,
    });
  });

  it.each([
    [
      { attempt: 1, retry_delay_ms: 0 },
      { attempt: 1, delayMs: 0 },
    ],
    [{ retry_delay_ms: 4500 }, { delayMs: 4500 }],
    [{ attempt: 0, max_retries: 10, retry_delay_ms: -1, error_status: 529 }, {}],
    [{ attempt: '2', max_retries: Number.NaN }, {}],
    [{ attempt: 3, max_retries: 2 }, { attempt: 3 }],
  ])('invents no number that %j does not have', (data, known) => {
    expect(rowOf('api_retry', data)).toEqual({ kind: 'model_retry', at: null, ...known });
  });

  it('says why the request failed', () => {
    expect(rowOf('api_retry', {}, { output: ' Overloaded\n' })).toMatchObject({
      message: 'Overloaded',
    });
  });
});

describe('a milestone', () => {
  it.each([
    'started',
    'init',
    'setup',
    'workspace_ready',
    'compact_boundary',
    'summary_replaced',
    'cancelled_by_owner',
  ])('%s is a row with its time', (name) => {
    expect(rowOf(name, {}, { started_at: AT })).toEqual({ kind: 'lifecycle', text: name, at: AT });
    expect(lifecyclePhaseLabel(name).milestone).toBe(true);
  });

  it.each([
    [{ reused: true, temporary: true }, 'workspace_reused', 'Reusing this task\u2019s workspace'],
    [{ reused: false, temporary: true }, 'workspace_created', 'Empty workspace ready'],
    [{ reused: false }, 'checked_out', 'Repository ready'],
    [{ reused: 'yes', temporary: 1 }, 'checked_out', 'Repository ready'],
  ])('says what workspace %j is', (data, text, label) => {
    expect(rowOf('checked_out', data, { started_at: AT })).toEqual({
      kind: 'lifecycle',
      text,
      at: AT,
    });
    expect(lifecyclePhaseLabel(text)).toEqual({ text: label, milestone: true });
  });

  it('says when the workspace was ready, once it was', () => {
    const row = { kind: 'lifecycle', text: 'workspace_preparing', at: AT };
    const preparing = (fields: Parameters<typeof happened>[2]) =>
      rowOf('workspace_preparing', {}, { started_at: AT, ...fields });
    expect(preparing({ state: 'open' })).toEqual(row);
    expect(preparing({ duration_ms: 1500 })).toEqual({
      ...row,
      endedAt: '2026-12-20T10:00:01.500Z',
    });
    // It was ready, at a time that is not known.
    expect(preparing({ duration_ms: null })).toEqual({ ...row, endedAt: AT });
  });

  it('says that the conversation was compacted once it was', () => {
    const compaction = (state: 'open' | 'done' | 'stopped' | 'failed') =>
      rowOf('compaction_start', {}, { state, started_at: AT, duration_ms: 2000 });
    expect(compaction('done')).toEqual({
      kind: 'lifecycle',
      text: 'compact_boundary',
      at: '2026-12-20T10:00:02.000Z',
    });
    for (const state of ['open', 'stopped', 'failed'] as const) {
      expect(compaction(state)).toBeNull();
    }
  });

  it('renders an interruption without its internal reason', () => {
    expect(rowOf('attempt_superseded', { reason: 'lease_expired' })).toEqual({
      kind: 'lifecycle',
      text: 'attempt_superseded',
    });
    expect(lifecyclePhaseLabel('attempt superseded (lease_expired)').text).toBe('Run interrupted');
  });
});

describe('a notice', () => {
  it.each([
    [{ info: { status: 'rejected' } }, 'Model usage limit reached'],
    [{ info: { status: 'allowed_warning' } }, 'Approaching model usage limit'],
  ])('says of %j: %s', (data, text) => {
    expect(rowOf('rate_limit', data)).toEqual({ kind: 'lifecycle', text });
  });

  it.each([{ info: { status: 'allowed' } }, { info: null }, { info: 'rejected' }, {}])(
    'says nothing of the usage limit %j',
    (data) => {
      expect(rowOf('rate_limit', data)).toBeNull();
    },
  );

  it('says what went wrong in the sandbox', () => {
    expect(rowOf('sandbox_incident', { incident: 'out_of_memory' })).toEqual({
      kind: 'lifecycle',
      text: 'The environment ran out of memory, and some processes were stopped.',
      message: { key: 'sandboxIncident.outOfMemory' },
    });
    expect(rowOf('sandbox_incident')).toEqual({
      kind: 'lifecycle',
      text: 'Something went wrong in the environment.',
      message: { key: 'sandboxIncident.unknown' },
    });
  });
});

describe('what Chat leaves to the Trajectory', () => {
  it.each([
    'result',
    'turn_started',
    'usage',
    'diff',
    'runtime_log',
    'thinking_tokens',
    'shared_workspace_settled',
    'shared_tool_errors_observed',
    'background_task_ended',
    'agent',
    'Started',
    '__proto__',
    'constructor',
    'toString',
  ])('has no row for %j', (name) => {
    expect(rowOf(name, { text: 'something' }, { output: 'something', started_at: AT })).toBeNull();
  });

  it('has no row for a notification of Codex, whatever its name', () => {
    expect(rowOf('error', { notification: { method: 'error' } })).toBeNull();
    expect(eventRow(attemptLog([{ kind: 'event' }]).spans[0])).toBeNull();
  });

  it('is no milestone where its name reaches a reader', () => {
    expect(lifecyclePhaseLabel('thinking_tokens')).toEqual({
      text: 'thinking tokens',
      milestone: false,
    });
  });
});

describe('toolErrorCount', () => {
  it("reads the host's count, in both plurals and the older form", () => {
    expect(toolErrorCount('1 tool call failed')).toBe(1);
    expect(toolErrorCount('3 tool calls failed')).toBe(3);
    expect(toolErrorCount('2 tool call(s) failed')).toBe(2);
  });

  it('reads no count in any other error', () => {
    for (const text of [
      'boom',
      'agent reported an error: 2 tool calls failed',
      '2 tool calls failed.',
      'tool calls failed',
      '',
    ]) {
      expect(toolErrorCount(text)).toBeNull();
    }
  });
});
