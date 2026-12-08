// @vitest-environment jsdom
import { renderHook } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { displayEvents } from '../adapt/transcriptFold';
import { turnActivityOverview } from '../conversation/activityOverview';
import type { AgentEvent } from '../types';
import { subagentTranscript, useSubagentTranscripts } from './subagentTranscripts';

function stored(
  id: number,
  eventType: string,
  payload: Record<string, unknown>,
  { jobId = 'job-a', attemptId = 1 } = {},
): AgentThreadEventApi {
  return {
    id,
    job_id: jobId,
    turn_no: 1,
    attempt_id: attemptId,
    seq: id,
    event_type: eventType,
    payload,
    created_at: null,
  };
}

function read(id: number, parent: string, file: string, scope?: Parameters<typeof stored>[3]) {
  return stored(
    id,
    'tool_use',
    { id: `read-${id}`, name: 'Read', input: { file_path: file }, parent_tool_use_id: parent },
    scope,
  );
}

const LAUNCHES = [
  stored(1, 'tool_use', { id: 'toolu_a', name: 'Agent', input: { description: 'First' } }),
  stored(2, 'tool_use', { id: 'toolu_b', name: 'Agent', input: { description: 'Second' } }),
  stored(3, 'tool_result', { tool_use_id: 'toolu_a', content: 'First done' }),
  stored(4, 'tool_result', { tool_use_id: 'toolu_b', content: 'Second done' }),
];
const [FIRST, SECOND] = turnActivityOverview(
  displayEvents(LAUNCHES).map((event) => ({ ...event, attemptNo: 1 })),
).subagents;

function files(rows: AgentEvent[]): unknown[] {
  return rows.flatMap((row) =>
    row.kind === 'tool_use' ? [(row.input as { file_path?: string }).file_path] : [],
  );
}

describe('a subagent’s transcript', () => {
  it('reads the records it owns in the turn and attempt that started it', () => {
    const events = [
      ...LAUNCHES,
      read(10, 'toolu_a', 'src/first.py'),
      read(11, 'toolu_b', 'src/second.py'),
      // Another attempt and another turn may reuse the call's id.
      read(12, 'toolu_a', 'src/retried.py', { attemptId: 2 }),
      read(13, 'toolu_a', 'src/elsewhere.py', { jobId: 'job-b' }),
    ];

    expect(files(subagentTranscript(events, 'job-a', FIRST, []))).toEqual(['src/first.py']);
    expect(files(subagentTranscript(events, 'job-a', SECOND, []))).toEqual(['src/second.py']);
  });
});

describe('every box’s transcript', () => {
  const props = (events: AgentThreadEventApi[], enabled = true) => ({
    enabled,
    events,
    jobId: 'job-a',
    subagents: [FIRST, SECOND],
    threadJobs: [],
  });

  it('keeps a box’s rows while only another subagent records', () => {
    const before = [...LAUNCHES, read(10, 'toolu_a', 'src/first.py')];
    const { result, rerender } = renderHook((input) => useSubagentTranscripts(input), {
      initialProps: props(before),
    });
    const [first, second] = result.current;
    expect(first.agent).toBe(FIRST);
    expect(files(first.events)).toEqual(['src/first.py']);
    expect(second.events).toEqual([]);

    // The stream appends, so the records already read keep their identity.
    const arrived = [...before, read(11, 'toolu_b', 'src/second.py')];
    rerender(props(arrived));
    expect(result.current[0].events).toBe(first.events);
    expect(files(result.current[1].events)).toEqual(['src/second.py']);

    // A record that is neither's leaves both as they were.
    const unchanged = result.current;
    rerender(props([...arrived, stored(20, 'message', { text: 'The main agent’s own' })]));
    expect(result.current[0].events).toBe(unchanged[0].events);
    expect(result.current[1].events).toBe(unchanged[1].events);
  });

  it('reads nothing while the pane is closed', () => {
    const { result } = renderHook(() =>
      useSubagentTranscripts(props([...LAUNCHES, read(10, 'toolu_a', 'src/first.py')], false)),
    );
    expect(result.current).toEqual([]);
  });
});
