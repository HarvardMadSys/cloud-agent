import { describe, expect, it, vi } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import {
  blockOf,
  resultTextOf,
  resultView,
  statusOfTool,
  timingOf,
  usageOf,
} from './trajectoryStepRecords';

function stored(
  id: number,
  event_type: string,
  payload: Record<string, unknown> | null,
  created_at: string | null = null,
): AgentThreadEventApi {
  return {
    id,
    job_id: 'job-1',
    turn_no: 1,
    attempt_id: 2,
    seq: id,
    event_type,
    payload,
    created_at,
  };
}

const idle = { isAttemptActive: () => false };

describe('timingOf', () => {
  const call = stored(1, 'tool_use', {}, '2026-08-19T10:00:00.000Z');
  const result = stored(2, 'tool_result', {}, '2026-08-19T10:00:02.500Z');

  it('brackets a call and its result by the times they were stored', () => {
    expect(timingOf(call, result)).toEqual({
      source: 'session_timestamps',
      startedAt: '2026-08-19T10:00:00.000Z',
      finishedAt: '2026-08-19T10:00:02.500Z',
      durationMs: 2500,
    });
  });

  it('keeps a real zero duration', () => {
    const same = stored(2, 'tool_result', {}, '2026-08-19T10:00:00.000Z');
    expect(timingOf(call, same).durationMs).toBe(0);
  });

  it('claims no duration for a negative or unreadable span', () => {
    const before = stored(2, 'tool_result', {}, '2026-08-19T09:59:59.000Z');
    expect(timingOf(call, before)).toEqual({
      source: 'session_timestamps',
      startedAt: '2026-08-19T10:00:00.000Z',
      finishedAt: '2026-08-19T09:59:59.000Z',
      durationMs: null,
    });
    expect(timingOf(call, stored(2, 'tool_result', {}, 'not a time')).durationMs).toBeNull();
    expect(timingOf(stored(1, 'tool_use', {}), result)).toEqual({
      source: 'session_timestamps',
      startedAt: null,
      finishedAt: '2026-08-19T10:00:02.500Z',
      durationMs: null,
    });
    expect(timingOf(call, stored(2, 'tool_result', {}))).toEqual({
      source: 'session_timestamps',
      startedAt: '2026-08-19T10:00:00.000Z',
      finishedAt: null,
      durationMs: null,
    });
  });

  it('gives a call with no result only its start', () => {
    expect(timingOf(call, undefined)).toEqual({
      source: null,
      startedAt: '2026-08-19T10:00:00.000Z',
      finishedAt: null,
      durationMs: null,
    });
    expect(timingOf(stored(1, 'tool_use', {}), undefined).startedAt).toBeNull();
  });

  it('gives a result with no call only its end', () => {
    expect(timingOf(undefined, result)).toEqual({
      source: 'session_timestamps',
      startedAt: null,
      finishedAt: '2026-08-19T10:00:02.500Z',
      durationMs: null,
    });
    expect(timingOf(undefined, stored(2, 'tool_result', {})).finishedAt).toBeNull();
    expect(timingOf(undefined, undefined)).toEqual({
      source: null,
      startedAt: null,
      finishedAt: null,
      durationMs: null,
    });
  });
});

describe('statusOfTool', () => {
  const call = stored(1, 'tool_use', {});
  const answered = (payload: Record<string, unknown>) =>
    statusOfTool(call, stored(2, 'tool_result', payload), idle);

  it('reads a result as cancelled, skipped, failed or completed', () => {
    expect(answered({ native_tool_status: 'cancelled', is_error: true })).toBe('cancelled');
    // An edit with nothing to change: an error on the wire, recorded as skipped.
    expect(answered({ native_tool_status: 'skipped', is_error: true })).toBe('skipped');
    expect(answered({ is_error: true })).toBe('failed');
    expect(answered({ exit_code: 2 })).toBe('failed');
    expect(answered({ exit_code: 0 })).toBe('completed');
    expect(answered({ exit_code: '2', is_error: 'yes' })).toBe('completed');
    expect(statusOfTool(call, stored(2, 'tool_result', null), idle)).toBe('completed');
  });

  it("takes a call's own native status when no result answered it", () => {
    for (const status of ['completed', 'failed', 'cancelled'] as const) {
      const native = stored(1, 'tool_use', { native_tool_status: status });
      expect(statusOfTool(native, undefined, idle)).toBe(status);
    }
  });

  it('waits for a result only while the attempt that made the call is running', () => {
    const isAttemptActive = vi.fn(() => true);
    expect(statusOfTool(call, undefined, { isAttemptActive })).toBe('waiting');
    expect(isAttemptActive).toHaveBeenCalledWith('job-1', 2);
    expect(statusOfTool(call, undefined, idle)).toBe('not_recorded');
    const unknown = stored(1, 'tool_use', { native_tool_status: 'running' });
    expect(statusOfTool(unknown, undefined, idle)).toBe('not_recorded');
  });
});

describe('blockOf', () => {
  it('reads the block a thinking or message record carries', () => {
    expect(blockOf(stored(1, 'thinking', { text: 'weighing' }))).toEqual({
      type: 'thinking',
      text: 'weighing',
    });
    expect(blockOf(stored(1, 'message', { text: 'done' }))).toEqual({ type: 'text', text: 'done' });
    expect(blockOf(stored(1, 'message', { text: 7 }))).toEqual({ type: 'text', text: '7' });
    expect(blockOf(stored(1, 'message', null))).toEqual({ type: 'text', text: '' });
  });

  it('reads no block from any other record', () => {
    expect(blockOf(stored(1, 'tool_use', { text: 'ls' }))).toBeNull();
    expect(blockOf(stored(1, 'usage', { text: 'counters' }))).toBeNull();
  });
});

describe('resultTextOf', () => {
  it('reads the first recorded text among content, output, aggregated output and text', () => {
    expect(resultTextOf({ text: 'd', aggregated_output: 'c', output: 'b', content: 'a' })).toBe(
      'a',
    );
    expect(resultTextOf({ text: 'd', aggregated_output: 'c', output: 'b' })).toBe('b');
    expect(resultTextOf({ text: 'd', aggregated_output: 'c', content: null })).toBe('c');
    expect(resultTextOf({ text: 'd', output: undefined })).toBe('d');
  });

  it('keeps an empty result, spells out other values and reads none as empty', () => {
    expect(resultTextOf({ content: '', output: 'later' })).toBe('');
    expect(resultTextOf({ content: [{ type: 'text', text: 'a' }] })).toBe(
      '[{"type":"text","text":"a"}]',
    );
    expect(resultTextOf({ content: 0 })).toBe('0');
    expect(resultTextOf({})).toBe('');
  });
});

describe('resultView', () => {
  it("reads the first result's text and exit code, and every result's id", () => {
    const results = [
      stored(4, 'tool_result', { content: 'first', exit_code: 0 }),
      stored(5, 'tool_result', { content: 'second', exit_code: 1 }),
    ];
    expect(resultView(results)).toEqual({
      text: 'first',
      isError: false,
      exitCode: 0,
      eventIds: [4, 5],
    });
  });

  it('is an error when any result says so or the first exits non-zero', () => {
    const ok = stored(4, 'tool_result', { content: 'ok' });
    const failed = stored(5, 'tool_result', { is_error: true });
    expect(resultView([ok, failed]).isError).toBe(true);
    expect(resultView([stored(4, 'tool_result', { exit_code: 127 })])).toMatchObject({
      isError: true,
      exitCode: 127,
    });
    expect(resultView([stored(4, 'tool_result', { exit_code: '1', is_error: 'yes' })])).toEqual({
      text: '',
      isError: false,
      exitCode: null,
      eventIds: [4],
    });
  });
});

describe('usageOf', () => {
  const NONE = {
    outputTokens: null,
    inputTokens: null,
    reasoningTokens: null,
    contentTokens: null,
    cacheReadTokens: null,
    cacheWriteTokens: null,
  };

  it('reads nothing as unrecorded rather than zero', () => {
    expect(usageOf([])).toEqual(NONE);
    expect(usageOf([stored(1, 'message', { text: 'no usage' })])).toEqual(NONE);
  });

  it("reads each count from the latest record that states it, in a runtime's spellings", () => {
    const events = [
      stored(3, 'message', {
        usage: { output_tokens: 9, prompt_tokens: 100, cached_tokens: 40, reasoning: 2 },
      }),
      stored(1, 'message', {
        usage: { completion_tokens: 1, text_tokens: 6, cache_creation_input_tokens: 5 },
      }),
      stored(2, 'thinking', { usage: { output_token_count: 4, cache_write_tokens: 7 } }),
    ];
    expect(usageOf(events)).toEqual({
      outputTokens: 9,
      inputTokens: 100,
      reasoningTokens: 2,
      contentTokens: 6,
      cacheReadTokens: 40,
      cacheWriteTokens: 7,
    });
    // The records keep their order; only the reading sorts them.
    expect(events.map((event) => event.id)).toEqual([3, 1, 2]);
  });

  it('takes the first spelling a record states, and only finite non-negative counts', () => {
    const usage = {
      input_tokens: -1,
      input_token_count: Number.NaN,
      prompt_tokens: 12,
      output_tokens: '5',
      reasoning_tokens: 3,
      reasoning_output_tokens: 8,
      cache_read_input_tokens: Number.POSITIVE_INFINITY,
      content_tokens: 0,
    };
    expect(usageOf([stored(1, 'message', { usage })])).toEqual({
      ...NONE,
      inputTokens: 12,
      reasoningTokens: 3,
      contentTokens: 0,
    });
  });

  it("reads a pi usage record's payload as its counters, and skips attempt totals", () => {
    const pi = stored(2, 'usage', { usage_id: 'm', input_tokens: 10, output_tokens: 5 });
    const nested = stored(3, 'usage', { usage: { output_tokens: 6 } });
    const total = stored(4, 'usage', { usage_scope: 'attempt', output_tokens: 500 });
    expect(usageOf([pi, total])).toEqual({ ...NONE, inputTokens: 10, outputTokens: 5 });
    expect(usageOf([pi, nested])).toEqual({ ...NONE, inputTokens: 10, outputTokens: 6 });
  });
});
