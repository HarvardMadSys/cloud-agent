import { describe, expect, it } from 'vitest';

import type { AttemptLog, ToldSpan } from '@/lib/api/agents/spans';
import { jobRow } from '@/test/agentJobs';
import {
  answer,
  attemptLog,
  call,
  happened,
  ownerMessage,
  text,
  thinking,
  told,
} from '@/test/trajectories';
import type { StepTurn, TrajectoryStep } from './trajectorySteps';
import { stepsOfTurn } from './turnSteps';

type Spans = NonNullable<Parameters<typeof attemptLog>[0]>;

const at = (second: number) => new Date(Date.UTC(2026, 7, 19, 10) + second * 1000).toISOString();

const row = (fields: Partial<StepTurn> = {}): StepTurn =>
  jobRow({
    id: 'ajob_1',
    turn_no: 1,
    state: 'running',
    current_attempt_id: 1,
    task_prompt: 'Fix it',
    created_at: at(0),
    ...fields,
  });

const ofTurn = (attempts: AttemptLog[], turn?: StepTurn) =>
  stepsOfTurn({ jobId: 'ajob_1', turnNo: 1, attempts, row: turn });

const stepsOf = (spans: Spans, status: AttemptLog['status'] = 'finished') =>
  ofTurn([attemptLog(spans, { status })]);

const kinds = (steps: TrajectoryStep[]) => steps.map(({ kind }) => kind);
const numbers = (steps: TrajectoryStep[]) => steps.map(({ stepNo }) => stepNo);
const has = (step: TrajectoryStep, fields: Partial<TrajectoryStep>) =>
  expect(step).toMatchObject(fields);

const BASH = call('Bash', { command: 'make' }, 'made');
const OPEN = { state: 'open' } as const;

describe('an answer', () => {
  it('is one step of all that it wrote, beside the calls it made', () => {
    const spans = answer(
      1,
      [
        thinking('Where is it?', { started_at: at(1), duration_ms: 1000 }),
        text('I will look.', { facts: { block_id: 'block_1' } }),
        BASH,
        call('Read', { file_path: 'a.ts' }, 'one'),
      ],
      { output_tokens: 40, reasoning_tokens: 0 },
    );
    const log = attemptLog(spans);
    const [said, bash, read, ...others] = ofTurn([log]);

    expect(others).toEqual([]);
    has(said, {
      key: '1:1',
      kind: 'assistant',
      lane: 'model',
      labelKey: 'assistant',
      detail: 'I will look.',
      status: 'completed',
      messageId: 'msg_1',
      blocks: [
        { type: 'thinking', text: 'Where is it?' },
        { type: 'text', text: 'I will look.' },
      ],
      usage: { outputTokens: 40, reasoningTokens: 0 },
      toolKeys: ['1:4', '1:5'],
    });
    expect(said.spans).toEqual(log.spans.slice(0, 3));
    has(bash, { key: '1:4', kind: 'tool', parentKey: '1:1' });
    has(read, { key: '1:5', kind: 'tool', parentKey: '1:1' });
  });

  it.each([
    ['its words, after thinking', [thinking('Hm.'), text('Yes.')], 'assistant', 'Yes.'],
    ['its thinking, if it says nothing', [thinking('Hm.')], 'thinking', 'Hm.'],
    ['its thinking before a call', [thinking('Hm.'), BASH], 'thinking', 'Hm.'],
    ['its thinking beside an empty text', [thinking('Hm.'), text(' ')], 'thinking', 'Hm.'],
    ['all of its texts', [text('One.'), thinking('Hm.'), text('Two.')], 'assistant', 'One. Two.'],
    ['nothing, if it only made a call', [BASH], 'assistant', ''],
    ['nothing, if its thinking was kept back', [thinking(''), BASH], 'assistant', ''],
  ])('is named by %s', (_, parts, labelKey, detail) => {
    const [step] = stepsOf(answer(1, parts));
    has(step, { labelKey: labelKey as TrajectoryStep['labelKey'], detail, stepNo: 1 });
    expect(step.diagnostic).toBeUndefined();
  });

  it.each([
    ['without anything in it', []],
    ['with blocks that hold no words', [thinking(' '), text('\n')]],
  ])('%s takes no number', (_, parts) => {
    const steps = stepsOf([...answer(1, parts), text('Done.')]);
    has(steps[0], { labelKey: 'emptyAssistant', diagnostic: true, stepNo: 0 });
    has(steps[1], { stepNo: 1 });
  });

  it('leaves out the blocks that hold no words, whose spans it keeps', () => {
    const [step] = stepsOf(answer(1, [text(' '), thinking(''), text('Yes.'), BASH]));
    expect(step.blocks).toEqual([{ type: 'text', text: 'Yes.' }]);
    expect(step.spans).toHaveLength(4);
  });

  it('says that some of it was cut before it was stored', () => {
    const [cut, whole] = stepsOf([
      ...answer(1, [thinking('Hm.', { facts: { output_truncated: true } }), text('Yes.')]),
      text('No.'),
    ]);
    expect([cut.truncated, whole.truncated]).toEqual([true, false]);
  });

  it('leaves out the counts that the runtime did not state', () => {
    const [step] = stepsOf(answer(1, [text('Yes.')], { output_tokens: 0 }));
    expect(step.usage).toEqual({ outputTokens: 0, reasoningTokens: null });
  });

  it('is named by its block where the runtime gives the answer no name', () => {
    const [step] = stepsOf([
      told('answer'),
      thinking('Hm.', { parent: 1 }),
      text('Yes.', { parent: 1, facts: { block_id: 'block_1' } }),
    ]);
    expect(step.messageId).toBe('block_1');
  });

  it('keeps a text and its line exact as it grows past what the line shows', () => {
    const words = 'word '.repeat(2000);
    const [short] = stepsOf([text(words)]);
    const [long] = stepsOf([text(`${words}more`)]);
    expect(short.detail).toHaveLength(160);
    expect(long.detail).toBe(short.detail);
    expect(long.blocks).toEqual([{ type: 'text', text: `${words}more` }]);
    expect(stepsOf([text(`Other ${words}`)])[0].detail).toMatch(/^Other word/);
  });
});

describe('an answer that is being written', () => {
  const written = (parts: Spans, fields: Partial<ToldSpan> = OPEN) =>
    [
      { ...told('answer'), ...fields },
      ...parts.map((part) => ({ parent: 1, ...part })),
    ] satisfies Spans;

  it.each([
    ['before its first word', written([]), 'assistant'],
    ['as a text begins', written([text('', OPEN)]), 'assistant'],
    ['as it thinks', written([thinking('', OPEN)]), 'thinking'],
    ['between two blocks', written([thinking('Hm.')]), 'thinking'],
    ['as a text grows', written([thinking('Hm.'), text('Ye', OPEN)]), 'assistant'],
    ['as a text grows after a call', written([BASH, text('Ye', OPEN)]), 'assistant'],
    ['by a runtime without answers', [text('Ye', OPEN)], 'assistant'],
  ])('waits %s', (_, spans, labelKey) => {
    const step = stepsOf(spans, 'running').find(({ kind }) => kind === 'assistant')!;
    has(step, { status: 'waiting', streaming: true, stepNo: 1 });
    expect(step.labelKey).toBe(labelKey);
    expect(step.diagnostic).toBeUndefined();
  });

  it('is written once it waits for its call (OpenCode, Kilo)', () => {
    const [step] = stepsOf(
      written([text('I will look.', OPEN), call('Bash', {}, null, OPEN)]),
      'running',
    );
    expect(step.streaming).toBeUndefined();
    const [whole] = stepsOf(written([text('I will look.'), BASH]), 'running');
    has(whole, { status: 'completed' });
    expect(whole.streaming).toBeUndefined();
  });

  it('is whole once it is over, though its text ends with the turn (OpenCode, Kilo)', () => {
    const over = written([text('I will look.', OPEN)], { state: 'done' });
    for (const status of ['running', 'finished'] as const) {
      const [step] = stepsOf(over, status);
      has(step, { status: 'completed' });
      expect(step.streaming).toBeUndefined();
    }
  });

  it('is cut where a retry stopped it, and the next one is written', () => {
    const steps = stepsOf(
      [
        ...written([text('Half an', { ...OPEN, facts: { status: 'stopped' } })], {
          state: 'stopped',
        }),
        told('answer', OPEN),
        text('Half an answer', { ...OPEN, parent: 3 }),
      ],
      'running',
    );
    expect(steps.map(({ status, streaming }) => [status, streaming ?? false])).toEqual([
      ['recorded', false],
      ['waiting', true],
    ]);
  });

  it('is not written on once a runtime without answers cut its text', () => {
    const cut = text('Half', { ...OPEN, facts: { status: 'stopped' } });
    has(stepsOf([cut], 'running')[0], { status: 'recorded' });
  });

  it.each([
    [
      'its attempt was replaced',
      [attemptLog(written([text('Ha', OPEN)]), { status: 'superseded' })],
      undefined,
    ],
    [
      'the turn ended first',
      [attemptLog(written([text('Ha', OPEN)]), { status: 'running' })],
      row({ state: 'failed' }),
    ],
  ])('is only recorded when %s', (_, attempts, turn) => {
    const step = ofTurn(attempts, turn).at(-1)!;
    has(step, { status: 'recorded', detail: 'Ha', stepNo: turn ? 2 : 1 });
    expect(step.streaming).toBeUndefined();
  });

  it('takes no number once it ended without a word', () => {
    has(stepsOf(written([text('', OPEN)]), 'aborted')[0], { labelKey: 'emptyAssistant' });
  });
});

describe('a runtime that does not tell its answers apart', () => {
  it('has a step for each block, and calls that belong to none', () => {
    const steps = stepsOf([thinking('Hm.'), text('I will look.'), BASH, text('Made.')]);
    expect(steps.map(({ key, labelKey, label }) => [key, labelKey ?? label])).toEqual([
      ['1:1', 'thinking'],
      ['1:2', 'assistant'],
      ['1:3', 'Bash'],
      ['1:4', 'assistant'],
    ]);
    expect(steps[1].spans).toHaveLength(1);
    expect(steps[2].parentKey).toBeUndefined();
    expect(steps[1].toolKeys).toEqual([]);
  });
});

describe('a call', () => {
  const calls = (fields: Partial<ToldSpan>, status: AttemptLog['status'] = 'finished') =>
    stepsOf([call('Bash', { command: 'make' }, 'made', fields)], status)[0];

  it('has its arguments, its result and its times', () => {
    const step = calls({
      started_at: at(1),
      duration_ms: 1500,
      clock: 'exact',
      facts: { read_ms: 1700 },
    });
    has(step, {
      kind: 'tool',
      lane: 'tools',
      label: 'Bash',
      toolName: 'Bash',
      detail: '{"command":"make"}',
      status: 'completed',
      payloadValue: { command: 'make' },
      result: { text: 'made', isError: false, exitCode: null },
      timing: {
        clock: 'exact',
        startedAt: at(1),
        finishedAt: at(2.5),
        durationMs: 1500,
        readMs: 1700,
        background: null,
      },
    });
    expect(step.labelKey).toBeUndefined();
    expect(step.outputPreview).toBeUndefined();
  });

  it.each([
    ['came back', {}, 'completed', false],
    ['exited with zero', { facts: { exit_code: 0 } }, 'completed', false],
    ['exited with another code', { facts: { exit_code: 2 } }, 'failed', true],
    ['failed', { state: 'failed' }, 'failed', true],
    ['had nothing to do', { facts: { status: 'skipped' } }, 'skipped', false],
    ['was stopped after it printed', { state: 'stopped' }, 'cancelled', false],
    ['was refused', { state: 'stopped', data: { is_error: true } }, 'cancelled', true],
    ['goes on behind', { ...OPEN, facts: { task_id: 'b7', returned_ms: 9 } }, 'completed', false],
    [
      'goes on, returned at no known time',
      { ...OPEN, facts: { task_id: 'b7' } },
      'completed',
      false,
    ],
    [
      'failed behind',
      { state: 'failed', facts: { task_id: 'b7', returned_ms: 9 } },
      'failed',
      true,
    ],
  ] as const)('that %s says so', (_, fields, status, isError) => {
    for (const attempt of ['running', 'finished'] as const) {
      const step = calls(fields, attempt);
      has(step, { status });
      expect(step.result).toMatchObject({ text: 'made', isError });
    }
  });

  it('says when what it left running ended', () => {
    const started = { started_at: at(1), facts: { task_id: 'b7', returned_ms: 300 } };
    const { timing } = calls({ ...started, duration_ms: 28_000 });
    expect(timing).toMatchObject({ finishedAt: at(1.3), durationMs: 300 });
    expect(timing.background).toEqual({ status: 'ended', endedAt: at(29), durationMs: 28_000 });
    const unknown = { endedAt: null, durationMs: null };
    for (const [attempt, status] of [
      ['running', 'running'],
      ['finished', 'left'],
    ] as const) {
      const open = calls({ ...OPEN, ...started }, attempt).timing.background;
      expect(open).toEqual({ ...unknown, status });
    }
  });

  it('keeps the exit code it came back with', () => {
    const codes = [{ exit_code: 0 }, { exit_code: 2 }, {}].map((facts) => calls({ facts }));
    expect(codes.map(({ result }) => result?.exitCode)).toEqual([0, 2, null]);
  });

  it('has an empty result, or none when it was stopped before it printed', () => {
    expect(calls({ output: '' }).result?.text).toBe('');
    expect(calls({ output: null }).result?.text).toBe('');
    has(calls({ output: null, state: 'stopped' }), { status: 'cancelled' });
    expect(calls({ output: null, state: 'stopped' }).result).toBeUndefined();
  });

  it('waits only while its attempt runs, with what it printed so far', () => {
    const waiting = calls(OPEN, 'running');
    has(waiting, { status: 'waiting', outputPreview: 'made' });
    expect(waiting.result).toBeUndefined();
    for (const status of ['finished', 'superseded', 'aborted'] as const) {
      has(calls(OPEN, status), { status: 'not_recorded', outputPreview: 'made' });
    }
    expect(calls({ ...OPEN, output: null }, 'running').outputPreview).toBeUndefined();
  });

  it('does not wait in a turn that is over, whatever its attempt still says', () => {
    const attempts = [attemptLog([call('Bash', {}, null, OPEN)], { status: 'running' })];
    expect(ofTurn(attempts, row()).at(-1)!.status).toBe('waiting');
    for (const state of ['succeeded', 'failed', 'cancelled'] as const) {
      expect(ofTurn(attempts, row({ state })).at(-1)!.status).toBe('not_recorded');
    }
  });

  it.each([
    ['zero', { started_at: at(1), duration_ms: 0 }, at(1), at(1), 0, 'read'],
    [
      'the time to its return',
      { ...OPEN, started_at: at(1), facts: { returned_ms: 2000 } },
      at(1),
      at(3),
      2000,
      'read',
    ],
    [
      'the time to its return, which was measured',
      { ...OPEN, started_at: at(1), facts: { returned_ms: 150, returned_exact: true } },
      at(1),
      at(1.15),
      150,
      'exact',
    ],
    ['none yet', { ...OPEN, started_at: at(1) }, at(1), null, null, null],
    ['unknown, told of once it was over', { started_at: at(1) }, null, at(1), null, null],
    ['unknown', {}, null, null, null, null],
  ] as const)('took a time that is %s', (_, fields, startedAt, finishedAt, durationMs, clock) => {
    expect(calls(fields).timing).toEqual({
      startedAt,
      finishedAt,
      durationMs,
      clock,
      readMs: null,
      background: null,
    });
  });

  it.each([false, 0, '', {}, []])('keeps the argument %j', (input) => {
    expect(stepsOf([call('Ask', input, null)])[0].payloadValue).toEqual(input);
  });

  it('has no arguments where it was given none', () => {
    expect(stepsOf([call('Ask', null, null)])[0]).not.toHaveProperty('payloadValue');
  });

  it('is named as its runtime names it, or here where that is no name', () => {
    const names = ['commandExecution', null, 'search'].map(
      (name) => stepsOf([told('tool', { name, facts: { server: 'docs' } })])[0],
    );
    expect(names.map(({ labelKey, label, toolName }) => [labelKey ?? label, toolName])).toEqual([
      ['shell', 'commandExecution'],
      ['unnamedTool', undefined],
      ['search', 'search'],
    ]);
    expect(names[2].mcpServer).toBe('docs');
  });

  it('says that some of it was cut, and whether that was its arguments or its result', () => {
    const cut = [{ input_truncated: true }, { output_truncated: true }, {}].map((facts) =>
      calls({ facts }),
    );
    expect(cut.map(({ truncated }) => truncated)).toEqual([true, true, false]);
  });
});

describe('an event', () => {
  it('has the time it came at, and only a result without its call ends at one', () => {
    const [error, result] = stepsOf([
      happened('error', {}, { output: 'It broke', started_at: at(3), duration_ms: 0 }),
      happened('tool_result', {}, { output: 'made', started_at: at(4) }),
    ]);
    has(error, { key: '1:1', at: at(3), detail: 'It broke' });
    expect(error.timing).toMatchObject({ startedAt: null, finishedAt: null, durationMs: null });
    has(result, { kind: 'tool', at: at(4) });
    expect(result.timing).toMatchObject({ startedAt: null, finishedAt: at(4), durationMs: null });
  });
});

describe('the steps of a subagent', () => {
  const byKey = (steps: TrajectoryStep[]) =>
    Object.fromEntries(steps.map((step) => [step.key, step]));

  it('belong to the call that started it, at every depth', () => {
    const steps = byKey(
      stepsOf([
        ...answer(1, [call('Task', { prompt: 'Look' }, 'Found')]),
        told('answer', { agent: 2 }),
        text('Looking.', { agent: 2, parent: 3 }),
        call('Task', { prompt: 'Look deeper' }, 'Found', { agent: 2, parent: 3 }),
        // A runtime can tell of a nested subagent's work without an answer of its own.
        call('Bash', {}, 'found', { agent: 5, parent: 5 }),
        ...answer(7, [text('It is there.')]),
      ]),
    );
    expect(steps['1:2'].delegatedKeys).toEqual(['1:3', '1:5']);
    expect(steps['1:5'].delegatedKeys).toEqual(['1:6']);
    has(steps['1:3'], { labelKey: 'subagent', delegationParentKey: '1:2', toolKeys: ['1:5'] });
    has(steps['1:5'], { parentKey: '1:3', delegationParentKey: '1:2' });
    has(steps['1:6'], { delegationParentKey: '1:5' });
    // The call that started it did not make its calls.
    expect(steps['1:6'].parentKey).toBeUndefined();
    expect(steps['1:7'].delegationParentKey).toBeUndefined();
  });

  it('leave out its bookkeeping and its empty answers', () => {
    const [task, ...others] = stepsOf([
      call('spawn_agent', {}, 'ok'),
      told('answer', { agent: 1 }),
      happened('api_retry', {}, { agent: 1 }),
      happened('error', {}, { agent: 1, output: 'It broke' }),
    ]);
    expect(others.map(({ diagnostic = false }) => diagnostic)).toEqual([true, true, false]);
    expect(task.delegatedKeys).toEqual(['1:4']);
    expect(others.map(({ delegationParentKey }) => delegationParentKey)).toEqual([
      undefined,
      undefined,
      '1:1',
    ]);
  });

  it('stand on their own when the call that started it is not known', () => {
    const steps = stepsOf([
      happened('agent', { agent_thread_id: 'thread_2' }, OPEN),
      text('Looking.', { agent: 1 }),
      text('Looking on.', { agent: 90 }),
    ]);
    has(steps[1], { labelKey: 'subagent', stepNo: 1 });
    expect(steps.every((step) => !step.delegationParentKey && !step.delegatedKeys)).toBe(true);
  });
});

describe('the prompt and the numbers of a turn', () => {
  it('begin with the prompt, which waits for its first attempt alone', () => {
    const [prompt, ...others] = ofTurn([], row());
    expect(others).toEqual([]);
    expect(prompt).toMatchObject({
      key: 'user:ajob_1',
      kind: 'user',
      lane: 'input',
      labelKey: 'user',
      attemptId: 0,
      attemptNo: 0,
      stepNo: 1,
      spans: [],
      detail: 'Fix it',
      inputText: 'Fix it',
      at: at(0),
    });
  });

  it('go on through the attempts, each with keys of its own', () => {
    const attempts = [
      attemptLog([text('First.')], { attempt_id: 7, status: 'superseded' }),
      attemptLog([text('Second.')], { attempt_id: 9, attempt_no: 2, status: 'running' }),
    ];
    const steps = ofTurn(attempts, row({ current_attempt_id: 9 }));
    expect(steps.map(({ key, stepNo, attemptNo }) => [key, stepNo, attemptNo])).toEqual([
      ['user:ajob_1', 1, 0],
      ['7:1', 2, 1],
      ['9:1', 3, 2],
    ]);
    expect(steps.map(({ turnNo, jobId }) => `${jobId} ${turnNo}`)).toEqual(
      Array(3).fill('ajob_1 1'),
    );
  });

  it('give a message sent into the turn the step it came during', () => {
    const steps = ofTurn(
      [
        attemptLog([
          ownerMessage('Wait', { started_at: at(4) }),
          BASH,
          happened('usage'),
          ownerMessage('Use yarn'),
          ownerMessage('And lint'),
        ]),
      ],
      row(),
    );
    expect(kinds(steps)).toEqual(['user', 'user', 'tool', 'event', 'user', 'user']);
    expect(numbers(steps)).toEqual([1, 2, 3, 0, 4, 5]);
    expect(steps.map(({ steer }) => steer?.duringStep)).toEqual([
      undefined,
      null,
      undefined,
      undefined,
      3,
      3,
    ]);
    has(steps[1], { labelKey: 'steer', detail: 'Wait', inputText: 'Wait', at: at(4), key: '1:1' });
  });

  it('leave out the spans that have views of their own', () => {
    const elsewhere = [told('attempt'), told('stage'), told('process'), told('request')];
    expect(stepsOf([...elsewhere, happened('platform_memory', { items: 2 })])).toEqual([]);
  });
});

describe('a turn of 20,000 spans', () => {
  /** Each read of a span is counted, whatever reads it. */
  function readsOf(answers: number): number {
    let reads = 0;
    const spans = Array.from({ length: answers }, (_, index) => {
      const no = index * 5 + 3;
      return [
        told('answer', { agent: index % 2 ? 1 : null }),
        thinking('Hm.', { parent: no }),
        text('I will look.', { parent: no }),
        call('Bash', {}, 'ok', { parent: no, agent: index % 2 ? 1 : null }),
        happened('usage'),
      ];
    }).flat();
    // One call and one answer have a part in half of it.
    const all = [call('Task', {}, 'ok'), happened('init'), ...spans];
    const log = attemptLog([...all, ...spans.map(() => text('', { parent: 3 }))]);
    const counted = log.spans.map(
      (span) =>
        new Proxy(span, {
          get(target, name) {
            reads += 1;
            return Reflect.get(target, name);
          },
        }),
    );
    ofTurn([{ ...log, spans: counted }], row());
    return reads / log.spans.length;
  }

  it('is read as often as a short one, span for span', () => {
    expect(readsOf(2000)).toBeLessThan(readsOf(20) * 1.1);
  });
});
