import { describe, expect, it } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { event } from '@/test/storedEvents';
import { buildTrajectorySteps } from './trajectorySteps';
import { executionSteps } from './trajectoryStepText';
import { deriveTimeline, focusKeys, hasRecordedTiming, nearestSpan } from './trajectoryTimeline';

/** Distinct assistant messages: one step each, because each carries its own id. */
function messages(count: number): AgentThreadEventApi[] {
  return Array.from({ length: count }, (_, index) =>
    event({ id: index + 1, payload: { text: `step ${index + 1}` } }),
  );
}

const TIMED = [
  event({
    id: 1,
    event_type: 'tool_use',
    payload: { id: 't1', name: 'Bash', input: { command: 'cargo build' } },
    created_at: '2026-08-19T10:00:00.000Z',
  }),
  event({
    id: 2,
    event_type: 'tool_result',
    payload: { tool_use_id: 't1', content: 'Compiling' },
    created_at: '2026-08-19T10:00:15.000Z',
  }),
  event({
    id: 3,
    payload: { text: 'the build passes' },
    created_at: '2026-08-19T10:01:00.000Z',
  }),
];

describe('deriveTimeline in steps mode', () => {
  const steps = buildTrajectorySteps(messages(8));
  const model = deriveTimeline(steps, 'steps');

  it('gives every step one operation of the domain', () => {
    expect(steps).toHaveLength(8);
    expect(model.mode).toBe('steps');
    expect(model.start).toBe(0);
    expect(model.spans.map((span) => span.start)).toEqual([0, 1, 2, 3, 4, 5, 6, 7]);
    expect(model.spans.map((span) => span.end)).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
  });

  it('keeps a short run from stretching across the card', () => {
    // Fewer than ten steps take their share from the left.
    expect(model.end).toBe(10);
    expect(deriveTimeline(buildTrajectorySteps(messages(1)), 'steps').end).toBe(10);
    expect(deriveTimeline(buildTrajectorySteps(messages(12)), 'steps').end).toBe(12);
  });

  it('lets the reader zoom to four operations, and no further', () => {
    expect(model.minimumWindow).toBe(4);
  });

  it('starts a turn boundary at the first step of the turn', () => {
    expect(model.turns).toEqual([{ turnNo: 1, at: 0 }]);
  });

  it('keeps the step number the list shows, and the recorded duration', () => {
    expect(model.spans.map((span) => span.stepNo)).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
    expect(model.spans.every((span) => span.durationMs === null)).toBe(true);
  });
});

describe('deriveTimeline in time mode', () => {
  const steps = buildTrajectorySteps(TIMED);
  const model = deriveTimeline(steps, 'time');

  it('projects the run on the recorded clock, the model request drawn between records', () => {
    const base = Date.parse('2026-08-19T10:00:00.000Z');

    expect(model.mode).toBe('time');
    expect(model.breaks).toEqual([]);
    expect(model.start).toBe(base);
    // The forty-five seconds the model took to answer are its bar, not idle time.
    expect(model.spans.map((span) => [span.start - base, span.end - base])).toEqual([
      [0, 15_000],
      [15_000, 60_000],
    ]);
    expect(model.end - base).toBe(60_000);
  });

  it("keeps each span's own duration, and says the model's is read from receipt times", () => {
    expect(model.spans.map((span) => span.durationMs)).toEqual([15_000, 45_000]);
    expect(model.spans.map((span) => [span.approximate ?? false, span.floor ?? false])).toEqual([
      [false, false],
      [true, false],
    ]);
  });

  it('falls back to the order when the platform recorded no timing', () => {
    const untimed = buildTrajectorySteps(
      messages(3).map((item) => ({ ...item, created_at: '' }) as AgentThreadEventApi),
    );

    expect(hasRecordedTiming(untimed)).toBe(false);
    const fallback = deriveTimeline(untimed, 'time');
    expect(fallback.mode).toBe('steps');
    expect(fallback.spans.map((span) => span.end)).toEqual([1, 2, 3]);
  });
});

describe('a model request on the recorded clock', () => {
  it('is no step, and does not move the start of the answer stored after it', () => {
    const ended = event({
      id: 4,
      event_type: 'model_request',
      payload: { seq: 1, outcome: 'completed' },
      created_at: '2026-08-19T10:00:59.000Z',
    });
    const [call, result, answer] = TIMED;
    const drawn = (events: AgentThreadEventApi[]) => {
      const steps = buildTrajectorySteps(events);
      const shown = steps.filter((step) => !step.diagnostic);
      return {
        numbers: shown.map((step) => step.stepNo),
        spans: deriveTimeline(steps, 'time').spans.filter((span) =>
          shown.some((step) => step.key === span.key),
        ),
      };
    };
    const seqs = [call, result, ended, answer].map((one, index) => ({ ...one, seq: index + 1 }));
    expect(drawn(seqs).numbers).toEqual([1, 2]);
    expect(drawn(seqs).spans).toEqual(drawn([call, result, answer]).spans);
  });

  it('is as little moved by a stage of the startup, which no step waited for', () => {
    const stage = event({
      id: 4,
      event_type: 'stage',
      payload: { ended: 'startup' },
      created_at: '2026-08-19T10:00:00.000Z',
    });
    const spansOf = (events: AgentThreadEventApi[]) =>
      deriveTimeline(executionSteps(buildTrajectorySteps(events)), 'time').spans;
    const [, , answer] = TIMED;
    expect(
      spansOf([
        { ...stage, seq: 1 },
        { ...answer, seq: 2 },
      ]),
    ).toEqual(spansOf([{ ...answer, seq: 2 }]));
  });

  const at = (seconds: number) => new Date(Date.UTC(2026, 7, 19, 10, 0, seconds)).toISOString();
  const base = Date.parse(at(0));

  it('has no recorded start when nothing in its attempt came before it', () => {
    const [span] = deriveTimeline(
      buildTrajectorySteps([
        event({ id: 1, event_type: 'thinking', payload: { text: 'plan', usage_id: 'm' } }),
        event({
          id: 2,
          payload: { text: 'done', usage_id: 'm' },
          created_at: at(4),
        }),
      ]),
      'time',
    ).spans;

    expect([span.start - base, span.end - base]).toEqual([0, 4_000]);
    expect(span.floor).toBe(true);
    expect(span.durationMs).toBe(4_000);
  });

  it('ends at its last output, not at the usage the runtime reported after it', () => {
    const spans = deriveTimeline(
      buildTrajectorySteps([
        event({ id: 1, event_type: 'input', payload: { text: 'go' }, created_at: at(0) }),
        event({ id: 2, payload: { text: 'answer', usage_id: 'm' }, created_at: at(10) }),
        event({
          id: 3,
          event_type: 'usage',
          payload: { usage_id: 'm', output_tokens: 5 },
          created_at: at(30),
        }),
      ]),
      'time',
    ).spans;
    const reply = spans.find((span) => span.kind === 'assistant')!;

    expect([reply.start - base, reply.end - base]).toEqual([0, 10_000]);
    expect(reply.floor).toBeUndefined();
  });

  it('finds its start among records that carry no job id', () => {
    // A job's own read labels nothing; the build stamps the steps with the
    // one turn it was given, and the records keep their original shape.
    const unlabelled = TIMED.map(({ job_id: _job, turn_no: _turn, ...rest }) => rest);
    const steps = buildTrajectorySteps(unlabelled as AgentThreadEventApi[], {
      isAttemptActive: () => false,
      inputs: [{ jobId: 'ajob_1', turnNo: 1, text: 'build it', at: null }],
    });
    const reply = deriveTimeline(steps, 'time').spans.find((span) => span.kind === 'assistant')!;

    expect(steps.find((step) => step.kind === 'assistant')?.jobId).toBe('ajob_1');
    expect([reply.start - base, reply.end - base]).toEqual([15_000, 60_000]);
    expect(reply.floor).toBeUndefined();
  });

  it('is a floor while it is still being written', () => {
    const steps = buildTrajectorySteps(
      [
        event({ id: 1, event_type: 'input', payload: { text: 'go' }, created_at: at(0) }),
        event({
          id: 2,
          payload: { text: 'par', preview_id: 'p', stream_state: 'delta' },
          created_at: at(3),
        }),
      ],
      { isAttemptActive: () => true },
    );
    const reply = deriveTimeline(steps, 'time').spans.find((span) => span.kind === 'assistant')!;

    expect(reply.floor).toBe(true);
    expect(reply.durationMs).toBe(3_000);
  });
});

describe('compressed gaps', () => {
  const turn = (id: number, jobId: string, turnNo: number, start: string, end: string) => [
    event({
      id,
      job_id: jobId,
      turn_no: turnNo,
      event_type: 'tool_use',
      payload: { id: `t${id}`, name: 'Bash', input: 'make' },
      created_at: start,
    }),
    event({
      id: id + 1,
      job_id: jobId,
      turn_no: turnNo,
      event_type: 'tool_result',
      payload: { tool_use_id: `t${id}`, content: 'ok' },
      created_at: end,
    }),
  ];
  // Two turns, twenty minutes apart while the person read the first answer.
  const steps = buildTrajectorySteps([
    ...turn(1, 'ajob_1', 1, '2026-08-19T10:00:00.000Z', '2026-08-19T10:00:10.000Z'),
    ...turn(3, 'ajob_2', 2, '2026-08-19T10:20:10.000Z', '2026-08-19T10:20:20.000Z'),
  ]);
  const base = Date.parse('2026-08-19T10:00:00.000Z');

  it('draws the time between turns as it passed by default', () => {
    const model = deriveTimeline(steps, 'time');

    expect(model.end - base).toBe(20 * 60_000 + 20_000);
    expect(model.breaks).toEqual([]);
  });

  it('takes idle time out on request, and leaves a break where it was', () => {
    const model = deriveTimeline(steps, 'time', true);

    expect(model.spans.map((span) => [span.start - base, span.end - base])).toEqual([
      [0, 10_000],
      [10_000, 20_000],
    ]);
    expect(model.breaks).toEqual([{ at: base + 10_000, removedMs: 20 * 60_000 }]);
  });

  it('changes nothing in the order of steps', () => {
    expect(deriveTimeline(steps, 'steps', true).breaks).toEqual([]);
  });
});

describe('focusKeys', () => {
  const model = deriveTimeline(buildTrajectorySteps(messages(8)), 'steps');

  it('names the steps an interval covers, boundaries included', () => {
    const keys = focusKeys(model, { start: 2, end: 3 });

    expect(keys.size).toBe(3);
    expect(keys.has(model.spans[1].key)).toBe(true);
    expect(keys.has(model.spans[2].key)).toBe(true);
    expect(keys.has(model.spans[3].key)).toBe(true);
    expect(keys.has(model.spans[5].key)).toBe(false);
  });

  it('counts a step that only touches an edge of the interval', () => {
    expect(focusKeys(model, { start: 3, end: 3.5 }).size).toBe(2);
  });
});

describe('nearestSpan', () => {
  const model = deriveTimeline(buildTrajectorySteps(messages(8)), 'steps');

  it('finds the step nearest a point between two marks', () => {
    expect(nearestSpan(model, 2.4)?.stepNo).toBe(3);
    expect(nearestSpan(model, 2.9)?.stepNo).toBe(3);
    expect(nearestSpan(model, -5)?.stepNo).toBe(1);
    expect(nearestSpan(model, 99)?.stepNo).toBe(8);
  });
});

describe('a span of a stopped call', () => {
  it('is not drawn as an error, while a failed call is', () => {
    const call = (id: number, callId: string, command: string) =>
      event({
        id,
        event_type: 'tool_use',
        payload: { id: callId, name: 'Bash', input: { command } },
      });
    const steps = buildTrajectorySteps([
      call(1, 'lint', 'npm run lint'),
      event({
        id: 2,
        event_type: 'tool_result',
        payload: { tool_use_id: 'lint', content: 'Exit code 1', is_error: true },
      }),
      call(3, 'test', 'npm test'),
      event({
        id: 4,
        event_type: 'tool_result',
        payload: {
          tool_use_id: 'test',
          content: '[Request interrupted by user for tool use]',
          is_error: true,
          native_tool_status: 'cancelled',
        },
      }),
    ]);
    const spans = deriveTimeline(steps, 'steps').spans;

    expect(steps.map((step) => step.status)).toEqual(['failed', 'cancelled']);
    expect(spans.map((span) => span.isError)).toEqual([true, false]);
  });
});

describe("a span of a run's outcome", () => {
  it('is drawn as an error only when the run failed', () => {
    const records = [
      event({ id: 1, payload: { text: 'done' } }),
      event({ id: 2, event_type: 'error', payload: { detail: '2 tool calls failed' } }),
    ];
    const outcomeSpan = (outcome: 'completed' | 'failed' | 'stopped' | null) => {
      const steps = buildTrajectorySteps(records, {
        isAttemptActive: () => false,
        attemptOutcome: () => outcome,
      });
      const span = deriveTimeline(steps, 'steps').spans.at(-1)!;
      return [span.lane, steps.at(-1)!.status, span.isError];
    };

    expect(outcomeSpan('completed')).toEqual(['other', 'completed', false]);
    expect(outcomeSpan('stopped')).toEqual(['other', 'cancelled', false]);
    expect(outcomeSpan(null)).toEqual(['other', 'recorded', false]);
    expect(outcomeSpan('failed')).toEqual(['other', 'failed', true]);
  });
});
