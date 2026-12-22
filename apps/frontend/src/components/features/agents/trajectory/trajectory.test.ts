import { describe, expect, it } from 'vitest';

import type { AgentJobEventApi } from '@/lib/api/agents';
import { event } from '@/test/storedEvents';
import { boundedLine, preview, toSessionLog, toTrajectoryRow } from './trajectory';

const toRows = (events: AgentJobEventApi[]) => events.map(toTrajectoryRow);

describe('toTrajectoryRow', () => {
  it('renders a raw row rather than dropping what nobody parsed', () => {
    const [row] = toRows([
      event({ id: 1, event_type: 'raw', payload: { text: '{"weird":true}' } }),
    ]);

    expect(row.detail).toContain('weird');
  });

  it('sorts events into lanes so a long turn has a shape', () => {
    const rows = toRows([
      event({ id: 1, event_type: 'message' }),
      event({ id: 2, event_type: 'tool_use', payload: { id: 't', name: 'Bash' } }),
      event({ id: 3, event_type: 'lifecycle', payload: { phase: 'succeeded' } }),
    ]);

    expect(rows.map((row) => row.lane)).toEqual(['model', 'tools', 'other']);
    expect(rows.map((row) => row.actor)).toEqual(['assistant', 'assistant', 'system']);
  });

  it('names a lifecycle row by its phase: the workspace, the agent session, or the system', () => {
    const rows = toRows(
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
    const [ready, result, init] = toRows([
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
    expect(result.detail).toBe('num_turns: 1');
    expect(init.detail).toBe('model: claude-test');
  });

  it("leads a lifecycle row with its phase's own text, except a result's answer", () => {
    const [summary, injection, archive] = toRows([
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
    expect(archive.actor).toBe('workspace');
  });

  it('marks a failed call from either the result flag or a non-zero exit', () => {
    const rows = toRows([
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
