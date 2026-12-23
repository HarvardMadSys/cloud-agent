import { describe, expect, it } from 'vitest';

import type { AgentEvent, ToolUseEvent } from '../types';
import { toolTimings } from './toolTimings';

describe('toolTimings', () => {
  const events: AgentEvent[] = [
    {
      kind: 'tool_use',
      tool: 'Bash',
      detail: 'cargo build',
      id: 't1',
      at: '2026-08-19T10:00:00.000Z',
    },
    {
      kind: 'tool_result',
      text: 'ok',
      toolUseId: 't1',
      isError: false,
      at: '2026-08-19T10:00:15.000Z',
    },
    {
      kind: 'tool_use',
      tool: 'Read',
      detail: 'src/main.rs',
      id: 't2',
      at: '2026-08-19T10:00:16.000Z',
    },
  ];

  it('pairs each call with its result and keeps a call that never returned', () => {
    const timings = toolTimings(events);
    expect(timings[0].tool).toBe('Bash');
    expect(timings[0].ms).toBe(15_000);
    expect(timings).toHaveLength(2);
    expect(timings[1].ms).toBeNull();
  });

  it('keeps every record of a call id recorded twice in one attempt', () => {
    const twice: AgentEvent[] = [
      { kind: 'tool_use', tool: 'Bash', detail: 'ls', id: 'd1', attemptNo: 1 },
      { kind: 'tool_use', tool: 'Bash', detail: 'ls', id: 'd1', attemptNo: 1 },
      { kind: 'tool_use', tool: 'Bash', detail: 'ls', id: 'd1', attemptNo: 2 },
      { kind: 'tool_use', tool: 'Bash', detail: 'pwd', attemptNo: 1 },
      { kind: 'tool_use', tool: 'Bash', detail: 'pwd', attemptNo: 1 },
    ];
    expect(toolTimings(twice, 1)).toHaveLength(4);
    expect(toolTimings(twice)).toHaveLength(5);
  });

  it('pairs no result with a call id recorded twice, or answered twice, in one attempt', () => {
    const at = (second: number) => `2026-08-19T10:00:${String(second).padStart(2, '0')}.000Z`;
    const call = (id: string, second: number): ToolUseEvent => ({
      kind: 'tool_use',
      tool: 'Bash',
      detail: 'make',
      id,
      attemptNo: 1,
      at: at(second),
    });
    const result = (id: string, second: number, isError: boolean): AgentEvent => ({
      kind: 'tool_result',
      text: isError ? 'boom' : 'ok',
      toolUseId: id,
      isError,
      attemptNo: 1,
      at: at(second),
    });
    const unverified = (timings: ReturnType<typeof toolTimings>) =>
      timings.map(({ ms, isError }) => ({ ms, isError }));

    expect(unverified(toolTimings([call('c1', 0), call('c1', 1), result('c1', 9, true)]))).toEqual([
      { ms: null, isError: false },
      { ms: null, isError: false },
    ]);
    expect(
      unverified(toolTimings([call('c2', 0), result('c2', 3, false), result('c2', 9, true)])),
    ).toEqual([{ ms: null, isError: false }]);
    // The adapter's own verdict holds when the other record is not in view.
    expect(
      unverified(
        toolTimings([{ ...call('c3', 0), resultState: 'unknown' }, result('c3', 4, true)]),
      ),
    ).toEqual([{ ms: null, isError: false }]);
    // The same id once in each of two attempts is two calls, each answered once.
    expect(
      toolTimings([
        call('c4', 0),
        result('c4', 2, false),
        { ...call('c4', 5), attemptNo: 2 },
        { ...result('c4', 8, false), attemptNo: 2 },
      ]).map(({ ms }) => ms),
    ).toEqual([2_000, 3_000]);
  });

  it('marks a failed call from either the result or the tool row', () => {
    const failed: AgentEvent[] = [
      {
        kind: 'tool_use',
        tool: 'Bash',
        detail: 'exit 1',
        id: 't9',
        at: '2026-08-19T10:00:00.000Z',
      },
      {
        kind: 'tool_result',
        text: 'boom',
        toolUseId: 't9',
        isError: true,
        at: '2026-08-19T10:00:01.000Z',
      },
    ];
    expect(toolTimings(failed)[0].isError).toBe(true);
  });

  it('does not mark a call the owner stopped, or one cancelled, as failed', () => {
    const call = (resultState: 'cancelled' | 'failed', stoppedByOwner?: boolean): AgentEvent[] => [
      {
        kind: 'tool_use',
        tool: 'Bash',
        detail: 'sleep 600',
        id: 'ts',
        at: '2026-08-19T10:00:00.000Z',
        output: ["The user doesn't want to proceed with this tool use."],
        outputIsError: true,
        resultState,
        ...(stoppedByOwner ? { stoppedByOwner } : {}),
      },
    ];
    expect(toolTimings(call('cancelled', true))[0].isError).toBe(false);
    expect(toolTimings(call('cancelled'))[0].isError).toBe(false);
    expect(toolTimings(call('failed'))[0].isError).toBe(true);
  });

  it('does not mark an unfolded cancelled result as failed', () => {
    const unfolded: AgentEvent[] = [
      { kind: 'tool_use', tool: 'Bash', detail: 'sleep', id: 'tc', at: '2026-08-19T10:00:00.000Z' },
      {
        kind: 'tool_result',
        text: '[Request interrupted by user for tool use]',
        toolUseId: 'tc',
        isError: true,
        cancelled: true,
        at: '2026-08-19T10:00:01.000Z',
      },
    ];
    expect(toolTimings(unfolded)[0].isError).toBe(false);
  });

  it('times only the attempt it is asked for', () => {
    const events: AgentEvent[] = [
      {
        kind: 'tool_use',
        tool: 'Bash',
        detail: 'first try',
        id: 'dup',
        attemptNo: 1,
        durationMs: 1_000,
      },
      {
        kind: 'tool_use',
        tool: 'Bash',
        detail: 'second try',
        id: 'dup',
        attemptNo: 2,
        durationMs: 9_000,
      },
    ];

    expect(toolTimings(events, 2).map((t) => t.detail)).toEqual(['second try']);
    expect(toolTimings(events, 1).map((t) => t.ms)).toEqual([1_000]);
  });
});
