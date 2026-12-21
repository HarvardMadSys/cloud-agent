import { describe, expect, it } from 'vitest';

import type { AgentJobEventApi } from '@/lib/api/agents';
import { boundedLine, preview, toSessionLog, toTrajectory } from './trajectory';

function event(over: Partial<AgentJobEventApi> & { id: number }): AgentJobEventApi {
  return {
    attempt_id: 1,
    seq: over.id,
    event_type: 'message',
    payload: {},
    created_at: '2026-08-19T10:00:00.000Z',
    ...over,
  } as AgentJobEventApi;
}

describe('toTrajectory', () => {
  it('keeps the turn label supplied by a whole-thread read', () => {
    const [row] = toTrajectory([{ ...event({ id: 1 }), job_id: 'ajob_2', turn_no: 2 }]);

    expect(row.turnNo).toBe(2);
  });

  it('renders a raw row rather than dropping what nobody parsed', () => {
    // A Tier-2 runtime's whole output arrives this way. The chat view has no
    // row for it; here it is the point.
    const [row] = toTrajectory([
      event({ id: 1, event_type: 'raw', payload: { text: '{"weird":true}' } }),
    ]);

    expect(row.eventType).toBe('raw');
    expect(row.detail).toContain('weird');
  });

  it('times a call against its own attempt, not another retry of it', () => {
    const rows = toTrajectory([
      event({
        id: 1,
        attempt_id: 1,
        event_type: 'tool_use',
        payload: { id: 'dup', name: 'Bash' },
        created_at: '2026-08-19T10:00:00.000Z',
      }),
      event({
        id: 2,
        attempt_id: 2,
        event_type: 'tool_use',
        payload: { id: 'dup', name: 'Bash' },
        created_at: '2026-08-19T10:00:10.000Z',
      }),
      event({
        id: 3,
        attempt_id: 2,
        event_type: 'tool_result',
        payload: { tool_use_id: 'dup' },
        created_at: '2026-08-19T10:00:12.000Z',
      }),
    ]);

    expect(rows[0].durationMs).toBeUndefined();
    expect(rows[1].durationMs).toBe(2000);
  });

  it('sorts events into lanes so a long turn has a shape', () => {
    const rows = toTrajectory([
      event({ id: 1, event_type: 'message' }),
      event({ id: 2, event_type: 'tool_use', payload: { id: 't', name: 'Bash' } }),
      event({ id: 3, event_type: 'lifecycle', payload: { phase: 'succeeded' } }),
    ]);

    expect(rows.map((row) => row.lane)).toEqual(['model', 'tools', 'other']);
    // A phase on no list reads as the system's, never as the model's or the runtime's.
    expect(rows.map((row) => row.actor)).toEqual(['assistant', 'assistant', 'system']);
  });

  it('names a lifecycle row by its phase: the workspace, the agent session, or the system', () => {
    const rows = toTrajectory(
      ['workspace_preparing', 'checked_out', 'workspace_ready', 'init', 'result', 'new_phase'].map(
        (phase, index) => event({ id: index + 1, event_type: 'lifecycle', payload: { phase } }),
      ),
    );

    expect(rows.map((row) => row.actor)).toEqual([
      'workspace',
      'workspace',
      'workspace',
      'runtime',
      'runtime',
      'system',
    ]);
    expect(rows.every((row) => row.lane === 'other')).toBe(true);
  });

  it('previews a lifecycle row by its facts, not its JSON, and never repeats the answer', () => {
    const [ready, result, init] = toTrajectory([
      event({ id: 1, event_type: 'lifecycle', payload: { phase: 'workspace_ready' } }),
      event({
        id: 2,
        event_type: 'lifecycle',
        payload: { phase: 'result', text: 'Hey! How can I help you today?', num_turns: 1 },
      }),
      event({
        id: 3,
        event_type: 'lifecycle',
        payload: { phase: 'init', model: 'claude-test', harness: { tools: ['Bash'] } },
      }),
    ]);

    expect(ready.detail).toBe('');
    // The answer is the assistant's row; the platform's row does not say it again.
    expect(result.detail).toBe('num_turns: 1');
    // The harness report has its own tabs, so only the scalar facts preview here.
    expect(init.detail).toBe('model: claude-test');
  });

  it("leads a lifecycle row with its phase's own text, except a result's answer", () => {
    const [summary, injection, archive] = toTrajectory([
      event({
        id: 1,
        event_type: 'lifecycle',
        payload: { phase: 'compaction_summary', text: 'Fixed the parser', chars: 16 },
      }),
      event({
        id: 2,
        event_type: 'lifecycle',
        payload: { phase: 'context_injection', text: 'Skill body', source: 'skill' },
      }),
      event({ id: 3, event_type: 'lifecycle', payload: { phase: 'initial_archive' } }),
    ]);

    expect(summary.detail).toBe('Fixed the parser · chars: 16');
    expect(injection.detail).toBe('Skill body · source: skill');
    // Capturing a new chat's prepared workspace is the platform's work.
    expect(archive.actor).toBe('workspace');
  });

  it('marks a failed call from either the result flag or a non-zero exit', () => {
    const rows = toTrajectory([
      event({ id: 1, event_type: 'tool_result', payload: { is_error: true } }),
      event({ id: 2, event_type: 'tool_use', payload: { id: 'x', exit_code: 2 } }),
      event({ id: 3, event_type: 'tool_use', payload: { id: 'y', exit_code: 0 } }),
    ]);

    expect(rows.map((row) => row.isError)).toEqual([true, true, false]);
  });
});

describe('preview', () => {
  it('collapses whitespace so a row stays one line', () => {
    expect(preview('a\n\n  b')).toBe('a b');
  });

  it('truncates rather than letting one row push the others off', () => {
    expect(preview('x'.repeat(300))).toHaveLength(160);
  });

  it('renders a structured payload rather than [object Object]', () => {
    expect(preview({ a: 1 })).toBe('{"a":1}');
  });
});

describe('toSessionLog', () => {
  it('exports the stored rows verbatim, one JSON object per line', () => {
    const events = [event({ id: 1 }), event({ id: 2, event_type: 'raw' })];

    const lines = toSessionLog(events).split('\n');

    expect(lines).toHaveLength(2);
    expect(JSON.parse(lines[1]).event_type).toBe('raw');
  });
});

describe('boundedLine', () => {
  it('says when the line was cut, after which appended text cannot change it', () => {
    expect(boundedLine('  a   b  ', 160)).toEqual({ text: 'a b', full: false });
    const long = 'x'.repeat(170);
    expect(boundedLine(long, 160)).toEqual({ text: `${'x'.repeat(159)}…`, full: true });
    expect(boundedLine(`${long}   more`, 160).text).toBe(boundedLine(long, 160).text);
    expect(preview(long, 160)).toBe(boundedLine(long, 160).text);
  });
});
