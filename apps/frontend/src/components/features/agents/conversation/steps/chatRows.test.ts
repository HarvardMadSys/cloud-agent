import { describe, expect, it } from 'vitest';

import { translate, type Translator } from '@/lib/i18n/translate';
import type { AgentJobApi, AgentJobEventApi } from '@/lib/api/agents';
import { RUNNING_JOB } from '@/test/agentJobs';
import { displayEvents } from '../../adapt/transcriptFold';
import type { AgentEvent, ToolUseEvent } from '../../types';
import { eventBlockKey } from '../conversationTurnNavigation';
import { chatBlocks, chatRows, standardRows, type ChatRowOptions } from './chatRows';
import { failedSteps } from './rowOutcome';
import { readStep } from './stepReading';
import type { ChatBlock, ChatRow, StepGroupBlock, WorkStretchBlock } from './types';

const jobId = 'ajob_1';
const t: Translator = (key, vars) => translate('en', key, vars);
const DONE_JOB: AgentJobApi = { ...RUNNING_JOB, state: 'succeeded' };

type Recorded = [event_type: string, payload: Record<string, unknown>, attempt?: number];

/** The events Chat is given for a log whose ids count from 1. */
function shown(log: Recorded[], job: AgentJobApi = DONE_JOB): AgentEvent[] {
  return displayEvents(
    log.map(
      ([event_type, payload, attempt_id = 1], index) =>
        ({
          id: index + 1,
          attempt_id,
          seq: index + 1,
          event_type,
          payload,
          created_at: null,
        }) as AgentJobEventApi,
    ),
    job,
  );
}

const phase = (name: string, attempt?: number): Recorded => ['lifecycle', { phase: name }, attempt];
const say = (text: string, attempt?: number): Recorded => ['message', { text }, attempt];
const think = (text: string): Recorded => ['thinking', { text }];
const steer = (text: string): Recorded => ['user_message', { text }];
const fails = (text: string, attempt?: number): Recorded => ['error', { text }, attempt];

let calls = 0;
/** A call and its result, or a call still waiting for one. */
function call(
  name: string,
  input: Record<string, unknown>,
  { failed = false, waiting = false, parent = '', id = `call_${++calls}`, attempt = 1 } = {},
): Recorded[] {
  const owner = parent ? { parent_tool_use_id: parent } : {};
  const start: Recorded = ['tool_use', { id, name, input, ...owner }, attempt];
  if (waiting) return [start];
  const result = { tool_use_id: id, content: failed ? 'Exit code 1' : 'ok', is_error: failed };
  return [start, ['tool_result', { ...result, ...owner }, attempt]];
}
type CallOptions = Parameters<typeof call>[2];
const run = (command: string, options?: CallOptions) => call('Bash', { command }, options);
const edit = (file_path: string, options?: CallOptions) =>
  call('Edit', { file_path, old_string: 'a', new_string: 'b' }, options);
const write = (file_path: string) => call('Write', { file_path, content: 'x' });
const todo = (options?: CallOptions) =>
  call('TodoWrite', { todos: [{ content: 'Test', status: 'in_progress' }] }, options);
const delegate = (id: string) =>
  call('Agent', { description: 'Look around', prompt: 'Look', subagent_type: 'Explore' }, { id });

const SETUP = ['started', 'workspace_preparing', 'checked_out', 'workspace_ready', 'init'].map(
  (name) => phase(name),
);

function rowName(row: ChatRow): string {
  if (row.kind === 'step') return row.calls.length > 1 ? `edit x${row.calls.length}` : 'step';
  if (row.kind === 'subagent') return `subagent(${row.steps.map(rowName).join(', ')})`;
  if (row.kind !== 'event') return row.kind;
  return 'text' in row.event ? `${row.event.kind}: ${row.event.text}` : row.event.kind;
}

const names = (events: AgentEvent[], options: Partial<ChatRowOptions> = {}) =>
  chatRows(events, { jobId, ...options }).map(rowName);

/** Compact's blocks: a row by its name, a stretch by its counts. */
function compact(events: AgentEvent[], options: Partial<ChatRowOptions> = {}): string[] {
  return chatBlocks(chatRows(events, { jobId, ...options }), 'compact', options).map((block) => {
    if (block.kind === 'row') return rowName(block.row);
    if (block.kind === 'group') throw new Error('Compact draws no group of its own');
    return `[${block.steps} steps, ${block.failed} failed${block.notes ? ', notes' : ''}]`;
  });
}

const rowsOf = (blocks: ChatBlock[]) =>
  blocks.flatMap((block) => (block.kind === 'row' ? [block.row] : block.rows));
const keysOf = (rows: readonly ChatRow[]) => rows.map((row) => row.key);
/** Every key and anchor of the rows, a subagent's own rows included. */
const nested = (rows: readonly ChatRow[]): ChatRow[] =>
  rows.flatMap((row): ChatRow[] => (row.kind === 'subagent' ? [row, ...row.steps] : [row]));
const anchorsOf = (rows: readonly ChatRow[]) => nested(rows).flatMap((row) => row.anchors);

/** Whether a row is drawn as failed: a step as its row reads it. */
function isRed(row: ChatRow): boolean {
  if (row.kind !== 'step') return failedSteps(row) > 0;
  return readStep(
    row.calls.map(({ event }) => event),
    t,
  ).failed;
}

/** One per row but for merged edits, whose row says how many of them failed. */
function failedCalls(row: ChatRow): number {
  if (row.kind !== 'step' || row.calls.length === 1) return isRed(row) ? 1 : 0;
  return row.calls.filter(({ event }) => event.resultState === 'failed').length;
}

function isInOrder(part: string[], whole: string[]): boolean {
  let from = 0;
  return part.every((key) => {
    from = whole.indexOf(key, from) + 1;
    return from > 0;
  });
}

/** What holds between the three levels for any list of events. */
function expectLevelsAdd(events: AgentEvent[], options: Partial<ChatRowOptions>) {
  const before = JSON.stringify(events);
  const rows = chatRows(events, { jobId, ...options });
  const blocks = (level: 'compact' | 'standard' | 'detailed') => chatBlocks(rows, level, options);
  const [small, standard, detailed] = [blocks('compact'), blocks('standard'), blocks('detailed')];

  expect(rowsOf(detailed)).toEqual(rows);
  expect(keysOf(rowsOf(standard))).toEqual(keysOf(rows.filter((row) => row.kind !== 'reasoning')));
  // Compact loses no row and moves none; the rows it draws, or shows in an open stretch, are
  // Standard's.
  expect(keysOf(rowsOf(small))).toEqual(keysOf(rows));
  const readable = small.flatMap((block) =>
    block.kind === 'row' ? [block.row] : standardRows(block.rows),
  );
  expect(keysOf(readable)).toEqual(keysOf(rowsOf(standard)));

  if (rows.length > 0) {
    const anchors = events.map((event, index) => eventBlockKey(jobId, event, index)).sort();
    expect(anchorsOf(rowsOf(detailed)).sort()).toEqual(anchors);
    expect(anchorsOf(rowsOf(small)).sort()).toEqual(anchors);
    if (rowsOf(standard).length > 0) expect(anchorsOf(rowsOf(standard)).sort()).toEqual(anchors);
  }
  for (const row of nested(rows)) expect(row.anchors[0]).toBe(row.key);
  // Work stands in groups, never two where one would do, and nothing said is in one.
  for (const drawn of [standard, detailed]) {
    drawn.forEach((block, index) => {
      if (block.kind === 'row') expect(['event', 'setup']).toContain(block.row.kind);
      else expect(drawn[index + 1]?.kind).not.toBe('group');
    });
  }
  const drawnKeys = [...small.map((b) => (b.kind === 'row' ? b.row.key : b.key)), ...keysOf(rows)];
  const stretches = small.filter((block): block is WorkStretchBlock => block.kind === 'stretch');
  // A stretch's key is never a row's, or opening one would open the other.
  for (const { key } of stretches)
    expect(drawnKeys.filter((other) => other === key)).toEqual([key]);
  // A line says what it opens to: the calls of its rows, and the failed ones of its red rows.
  for (const stretch of stretches) {
    const opened = standardRows(stretch.rows);
    const steps = opened.flatMap((row) => {
      if (row.kind === 'step') return row.calls;
      return row.kind === 'subagent' ? [row.call] : [];
    });
    expect(stretch.steps).toBe(steps.length);
    const red = opened.filter(isRed);
    expect(stretch.failed).toBe(red.reduce((sum, row) => sum + failedCalls(row), 0));
    expect(red.every((row) => failedCalls(row) > 0)).toBe(true);
  }
  // Two lines never stand where one would do.
  small.forEach((block, index) => {
    if (block.kind === 'stretch') expect(small[index + 1]?.kind).not.toBe('stretch');
  });
  expect(JSON.stringify(events)).toBe(before);
}

/** No key a shorter list had is lost or moved as events are appended. */
function expectStableKeys(events: AgentEvent[]) {
  let previous: string[] = [];
  for (let length = 1; length <= events.length; length += 1) {
    const rows = chatRows(events.slice(0, length), { jobId, live: true });
    const keys = nested(rows).map((row) => row.key);
    expect(new Set(keys).size).toBe(keys.length);
    expect(isInOrder(previous, keys)).toBe(true);
    previous = keys;
  }
}

/** A group keeps its name as events are appended, and only grows. */
function expectStableGroups(events: AgentEvent[], level: 'standard' | 'detailed') {
  let groups: StepGroupBlock[] = [];
  for (let length = 1; length <= events.length; length += 1) {
    const rows = chatRows(events.slice(0, length), { jobId, live: true });
    const blocks = chatBlocks(rows, level, { live: true });
    const next = blocks.filter((block): block is StepGroupBlock => block.kind === 'group');
    for (const { key, rows: before } of groups) {
      const grown = next.find((group) => group.key === key);
      expect(isInOrder(keysOf(before), keysOf(grown?.rows ?? []))).toBe(true);
    }
    groups = next;
  }
}

/** A line with steps in it keeps its name as events are appended, and only grows. */
function expectStableLines(events: AgentEvent[]) {
  let lines: WorkStretchBlock[] = [];
  for (let length = 1; length <= events.length; length += 1) {
    const live = { live: true };
    const blocks = chatBlocks(
      chatRows(events.slice(0, length), { jobId, ...live }),
      'compact',
      live,
    );
    const next = blocks.filter((block): block is WorkStretchBlock => block.kind === 'stretch');
    for (const { key, rows } of lines) {
      const grown = next.find((line) => line.key === key);
      expect(isInOrder(keysOf(rows), keysOf(grown?.rows ?? []))).toBe(true);
    }
    lines = next.filter(({ steps }) => steps > 0);
  }
}

const WORK: Recorded[] = [
  ...SETUP,
  say('I will look first.'),
  think('Where is it?'),
  ...run('ls'),
  ...todo(),
  ...write('a.py'),
  ...edit('a.py'),
  think('One more.'),
  ...todo(),
  ...edit('a.py', { failed: true }),
  say('Now the tests.'),
  ...run('pytest', { failed: true }),
];
const ANSWER: Recorded[] = [say('Done.'), ...todo(), phase('result')];

const REALISTIC: Record<string, [Recorded[], Partial<ChatRowOptions>?]> = {
  empty: [[]],
  finished: [[...WORK, ...run('pytest'), ...ANSWER], { completed: true }],
  'finished without an answer after its work': [[...WORK, ...run('pytest')], { completed: true }],
  failed: [[...WORK, fails('The model provider refused the request')]],
  stopped: [[...WORK, phase('cancelled_by_owner')]],
  live: [[...WORK, ...run('pytest', { waiting: true })], { live: true }],
  'live setup': [SETUP.slice(0, 2), { live: true }],
  'failed setup': [[...SETUP.slice(0, 2), fails('setup failed (1)')]],
  'only bookkeeping': [[...todo(), phase('result')]],
  'only reasoning': [[think('Hm.'), think('Yes.')]],
  'reasoning without text': [[think(''), ...WORK, think(' '), ...ANSWER], { completed: true }],
  steered: [[...WORK, steer('Also add a flag.'), say('Got it.'), ...edit('a.py'), ...ANSWER]],
  subagents: [
    [
      ...SETUP,
      ...delegate('agent_a'),
      ...todo({ parent: 'agent_a' }),
      ...run('grep x', { parent: 'agent_a' }),
      ...edit('b.py', { parent: 'agent_a' }),
      ...edit('b.py', { parent: 'agent_a', failed: true }),
      ...delegate('agent_b'),
      ...todo({ parent: 'agent_b' }),
      ...run('ls', { parent: 'gone' }),
      ...ANSWER,
    ],
    { completed: true },
  ],
  retried: [
    [...SETUP, phase('api_retry'), phase('api_retry'), phase('shared_tool_errors_observed')],
    { live: true },
  ],
  'several attempts': [
    [
      ...SETUP,
      ...edit('a.py'),
      ['attempt_superseded', {}],
      ...['started', 'workspace_ready', 'init'].map((name) => phase(name, 2)),
      ...edit('a.py', { attempt: 2 }),
      say('Done.', 2),
      fails('1 tool call(s) failed', 2),
    ],
    { completed: true },
  ],
};

/** Numbers in [0, 1) that are the same on every run (mulberry32). */
function random(seed: number): () => number {
  let state = seed;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let value = Math.imul(state ^ (state >>> 15), 1 | state);
    value = (value + Math.imul(value ^ (value >>> 7), 61 | value)) ^ value;
    return ((value ^ (value >>> 14)) >>> 0) / 2 ** 32;
  };
}

function generated(seed: number): Recorded[] {
  const next = random(seed);
  const pick = <T>(items: readonly T[]) => items[Math.floor(next() * items.length)];
  const log: Recorded[] = [];
  const attempts = 1 + Math.floor(next() * 2);
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    const agents: string[] = ['gone'];
    const part: Recorded[] = SETUP.slice(0, Math.floor(next() * (SETUP.length + 1)));
    for (let count = Math.floor(next() * 25); count > 0; count -= 1) {
      const id = `s${seed}_${attempt}_${count}`;
      const options = {
        id,
        attempt,
        failed: next() < 0.3,
        waiting: next() < 0.1,
        parent: next() < 0.25 ? pick(agents) : '',
      };
      const kind = pick(['run', 'edit', 'edit', 'write', 'todo', 'agent', 'say', 'think', 'other']);
      if (kind === 'run') part.push(...run('ls', options));
      if (kind === 'edit') part.push(...edit(pick(['a.py', 'b.py']), options));
      if (kind === 'write') part.push(...write('a.py'));
      if (kind === 'todo') part.push(...todo(options));
      if (kind === 'say') part.push(say(pick(['Next.', ' '])));
      if (kind === 'think') part.push(think('Hm.'));
      if (kind === 'agent') {
        part.push(...delegate(id));
        agents.push(id);
      }
      if (kind === 'other')
        part.push(
          pick<Recorded>([
            steer('Wait.'),
            phase('api_retry'),
            phase('init'),
            phase('compact_boundary'),
            phase('result'),
            fails('1 tool call(s) failed'),
            fails('The provider refused'),
            ['tool_result', { tool_use_id: 'nobody', content: 'late', is_error: true }],
          ]),
        );
    }
    log.push(...part.map(([type, payload]): Recorded => [type, payload, attempt]));
    if (attempt < attempts) log.push(['attempt_superseded', {}, attempt]);
  }
  return log;
}

describe('a level only adds', () => {
  const states: Partial<ChatRowOptions>[] = [{}, { live: true }, { completed: true }];

  it.each(Object.entries(REALISTIC))('in a run that is %s', (_name, [log, options]) => {
    const events = shown(log, options?.live ? RUNNING_JOB : DONE_JOB);
    for (const state of options ? [options] : states) expectLevelsAdd(events, state);
    expectStableKeys(events);
    expectStableLines(events);
    for (const level of ['standard', 'detailed'] as const) expectStableGroups(events, level);
  });

  it('in generated runs of every kind', () => {
    const kinds = new Set<string>();
    for (let seed = 1; seed <= 400; seed += 1) {
      const events = shown(generated(seed), seed % 2 ? RUNNING_JOB : DONE_JOB);
      for (const state of states) expectLevelsAdd(events, state);
      expectStableKeys(events);
      expectStableLines(events);
      expectStableGroups(events, 'detailed');
      for (const row of nested(chatRows(events, { jobId }))) kinds.add(rowName(row).split(':')[0]);
    }
    // The runs are worth the test only if they hold what they are meant to.
    expect([...kinds]).toEqual(
      expect.arrayContaining(['edit x2', 'setup', 'reasoning', 'tool_result', 'model_retry']),
    );
    expect([...kinds].some((kind) => /^subagent\(.*edit x2/.test(kind))).toBe(true);
  });
});

describe('the rows of a transcript', () => {
  it('are one per step, with to-dos, diagnostics and the closing record left out', () => {
    const [log] = REALISTIC.finished;
    expect(names(shown([...log, fails('1 tool call(s) failed')]))).toEqual([
      'setup',
      'message: I will look first.',
      'reasoning',
      'step',
      // The write that created the file, then its edits.
      'step',
      'edit x2',
      'reasoning',
      'message: Now the tests.',
      'step',
      'step',
      'message: Done.',
    ]);
  });

  it('leave out reasoning without text, whose place is on the row before it', () => {
    const events = shown([say('Hi.'), think(''), think('Hm.'), think(' '), ...run('ls')]);
    expect(names(events)).toEqual(['message: Hi.', 'reasoning', 'step']);
    expect(chatRows(events, { jobId }).map(({ anchors }) => anchors.length)).toEqual([2, 2, 1]);
  });

  it('merge neighbouring edits of one file only', () => {
    expect(names(shown([...edit('a'), ...edit('a'), ...edit('b'), ...edit('a')]))).toEqual([
      'edit x2',
      'step',
      'step',
    ]);
    for (const between of [[say('Next.')], [steer('Wait.')], run('ls'), delegate('agent_x')]) {
      expect(names(shown([...edit('a'), ...between, ...edit('a')]))).toHaveLength(3);
    }
    expect(names(shown([...edit('a'), think('Hm.'), ...todo(), ...edit('a')]))).toEqual([
      'edit x2',
      'reasoning',
    ]);
    expect(names(shown([...edit('a'), ...edit('a', { attempt: 2 })]))).toEqual(['step', 'step']);
    expect(names(shown([...edit('a'), ...edit('a', { parent: 'gone' })]))).toEqual([
      'step',
      'step',
    ]);
    expect(names(shown([...write('a'), ...write('a')]))).toEqual(['step', 'step']);
  });

  it('put a subagent’s calls under the call that started it', () => {
    expect(names(shown(REALISTIC.subagents[0]))).toEqual([
      'setup',
      'subagent(step, edit x2)',
      'subagent()',
      // Its launch is not in the list, so it stays where it was recorded.
      'step',
      'message: Done.',
    ]);
  });

  it('keep the anchor of what draws nothing on the row before it, or else the one after', () => {
    const rows = chatRows(shown([...todo(), say('One.'), ...todo(), say('Two.')]), { jobId });
    expect(rows.map((row) => row.anchors)).toEqual([
      [`${jobId}:e3`, `${jobId}:e1`, `${jobId}:e4`],
      [`${jobId}:e6`],
    ]);
  });

  it('tell a setup that never got ready phase by phase, and a running one as one row', () => {
    const [log] = REALISTIC['failed setup'];
    const told = [
      'lifecycle: started',
      'lifecycle: workspace_preparing',
      'lifecycle: setup failed (1)',
    ];
    expect(names(shown(log))).toEqual(told);
    expect(compact(shown(log))).toEqual(told);
    expect(compact(shown(SETUP.slice(0, 2), RUNNING_JOB), { live: true })).toEqual(['setup']);
  });
});

describe('Compact', () => {
  it('folds the work of a finished turn into one line before its answer', () => {
    expect(compact(shown(REALISTIC.finished[0]), { completed: true })).toEqual([
      '[6 steps, 2 failed]',
      'message: Done.',
    ]);
  });

  it('folds a failed, stopped and running turn the same way', () => {
    expect(compact(shown(REALISTIC.failed[0]))).toEqual([
      '[5 steps, 2 failed]',
      'lifecycle: The model provider refused the request',
    ]);
    expect(compact(shown(REALISTIC.stopped[0]))).toEqual([
      '[5 steps, 2 failed]',
      'lifecycle: cancelled_by_owner',
    ]);
    expect(compact(shown(REALISTIC.live[0], RUNNING_JOB), { live: true })).toEqual([
      '[6 steps, 2 failed]',
    ]);
  });

  it('starts a new line after what the owner said', () => {
    expect(compact(shown(REALISTIC.steered[0]))).toEqual([
      '[5 steps, 2 failed]',
      'user_message: Also add a flag.',
      '[1 steps, 0 failed]',
      'message: Done.',
    ]);
  });

  it('leaves every message after the last step out, to-dos and reasoning not being steps', () => {
    const log = [...run('ls'), say('One.'), think('Hm.'), say('Two.'), ...todo()];
    const lines = ['[1 steps, 0 failed]', 'message: One.', '[0 steps, 0 failed]', 'message: Two.'];
    expect(compact(shown(log), { completed: true })).toEqual(lines);
    expect(compact(shown(log), { live: true })).toEqual(lines);
  });

  it('takes the last message as the answer of a completed turn that ended in work', () => {
    const events = shown([say('One.'), say('Two.'), ...run('ls')]);
    expect(compact(events, { completed: true })).toEqual([
      '[0 steps, 0 failed, notes]',
      'message: Two.',
      '[1 steps, 0 failed]',
    ]);
    expect(compact(events)).toEqual(['[1 steps, 0 failed]']);
  });

  describe('in a turn of several attempts', () => {
    const replaced: Recorded[] = [
      ...run('ls'),
      say('An answer that was cut off.'),
      ['attempt_superseded', {}],
      phase('started', 2),
      phase('workspace_ready', 2),
    ];
    const redone = run('ls', { attempt: 2 });

    it('takes no answer from an attempt that was replaced', () => {
      const lines = ['[1 steps, 0 failed]', 'lifecycle: attempt_superseded', '[1 steps, 0 failed]'];
      expect(compact(shown([...replaced, ...redone]), { completed: true })).toEqual(lines);
      const answered = [...replaced, say('Done.', 2)];
      const spoken = shown([...answered.slice(0, -1), ...redone, say('Done.', 2)]);
      expect(compact(spoken, { completed: true })).toEqual([...lines, 'message: Done.']);
      // The last attempt answered at once.
      expect(compact(shown(answered), { completed: true })).toEqual([
        '[1 steps, 0 failed]',
        'lifecycle: attempt_superseded',
        '[0 steps, 0 failed]',
        'message: Done.',
      ]);
    });

    it('keeps the only answer there is when no later attempt worked or spoke', () => {
      const lines = [
        '[1 steps, 0 failed]',
        'message: An answer that was cut off.',
        'lifecycle: attempt_superseded',
        '[0 steps, 0 failed]',
      ];
      expect(compact(shown(replaced), { completed: true })).toEqual(lines);
      expect(compact(shown(replaced, RUNNING_JOB), { live: true })).toEqual(lines);
    });
  });

  it('keeps what the agent said before a question in view while the question waits', () => {
    for (const tool of ['AskUserQuestion', 'ExitPlanMode']) {
      const before = [...run('ls'), say('Two ways: a flag or a file.')];
      const asked = (options?: CallOptions) =>
        shown([...before, ...call(tool, { questions: [] }, options)], RUNNING_JOB);
      expect(compact(asked({ waiting: true }), { live: true })).toEqual([
        '[1 steps, 0 failed]',
        'message: Two ways: a flag or a file.',
        '[1 steps, 0 failed]',
      ]);
      // Answered, it is work like any other.
      expect(compact(asked(), { live: true })).toEqual(['[2 steps, 0 failed]']);
    }
    // A call that only runs is no question.
    const running = shown([say('Next.'), ...run('ls', { waiting: true })], RUNNING_JOB);
    expect(compact(running, { live: true })).toEqual(['[1 steps, 0 failed]']);
  });

  it('keeps the name of the line under way when the agent goes on after a message', () => {
    const last = (log: Recorded[]) => {
      const live = { live: true };
      const rows = chatRows(shown(log, RUNNING_JOB), { jobId, ...live });
      return chatBlocks(rows, 'compact', live).filter((block) => block.kind === 'stretch');
    };
    const waiting = run('ls', { waiting: true });
    // The start of a turn: the line says "Thinking" after the first message, then a step comes.
    const start = [...SETUP, say('I will look.'), think('Where?')];
    const thinking = last(start).at(-1);
    expect(thinking?.rows.map(rowName)).toEqual(['reasoning']);
    expect(last([...start, ...waiting]).map(({ key }) => key)).toEqual([thinking?.key]);

    // Later in it, the line of the steps so far keeps its name throughout.
    const worked = [...start, ...run('ls')];
    const [line] = last(worked);
    for (const more of [[say('Next.')], [say('Next.'), think('Hm.')]]) {
      const before = last([...worked, ...more]);
      expect(before[0].key).toBe(line.key);
      expect(new Set(before.map(({ key }) => key)).size).toBe(before.length);
      expect(last([...worked, ...more, ...waiting]).map(({ key }) => key)).toEqual([line.key]);
    }
  });

  it('has nothing to say of a stretch that is only a ready setup or reasoning', () => {
    const [setup, answer] = chatBlocks(
      chatRows(shown([...SETUP, think('Hm.'), say('Hello.')]), { jobId }),
      'compact',
      { completed: true },
    );
    expect(setup).toMatchObject({ kind: 'stretch', steps: 0, failed: 0 });
    expect(setup).not.toHaveProperty('notes');
    expect(answer).toMatchObject({ kind: 'row' });
  });

  it('counts a delegated task as one step, and not the calls beneath its row', () => {
    const { subagents } = REALISTIC;
    // The third is a call whose launch is not in the list, so it is a row of its own.
    expect(compact(shown(subagents[0]), { completed: true })).toEqual([
      '[3 steps, 0 failed]',
      'message: Done.',
    ]);
    expect(compact(shown([say('One.'), ...run('ls', { parent: 'gone' }), say('Two.')]))).toEqual([
      '[1 steps, 0 failed]',
      'message: Two.',
    ]);
  });

  const launched = (change: Partial<ToolUseEvent>): AgentEvent[] =>
    shown(delegate('agent_s')).map((event) => ({ ...event, ...change }) as AgentEvent);
  const errored = JSON.stringify({ agents_states: { thread_1: { status: 'errored' } } });

  it.each([
    ['its call failed', launched({ resultState: 'failed' })],
    ['it failed in the background', launched({ output: undefined, backgroundEnd: 'failed' })],
    ['its state is an error', launched({ output: [errored] })],
  ])('counts a delegated task as failed when %s', (_how, events) => {
    expect(compact(events)).toEqual(['[1 steps, 1 failed]']);
  });

  it('does not count one that was stopped, whatever state was recorded', () => {
    const stopped = launched({ stoppedByOwner: true, backgroundEnd: 'failed' });
    expect(compact(stopped)).toEqual(['[1 steps, 0 failed]']);
  });

  it('counts each failed edit of a row, as the row does', () => {
    const edits = [...edit('a'), ...edit('a', { failed: true }), ...edit('a', { failed: true })];
    expect(compact(shown(edits))).toEqual(['[3 steps, 2 failed]']);
  });

  it('counts a stopped or skipped call as a step that did not fail', () => {
    const [start] = run('sleep 90', { waiting: true, id: 'stopped' });
    const cancelled: Recorded = [
      'tool_result',
      { tool_use_id: 'stopped', is_error: true, native_tool_status: 'cancelled' },
    ];
    expect(compact(shown([start, cancelled]))).toEqual(['[1 steps, 0 failed]']);
  });

  it('shows a retry only while the running turn waits for it', () => {
    const [log] = REALISTIC.retried;
    const events = shown(log, RUNNING_JOB);
    expect(compact(events, { live: true })).toEqual(['[0 steps, 0 failed]', 'model_retry']);
    expect(compact(events)).toEqual(['[0 steps, 0 failed]']);
    // A to-do call draws nothing, yet it says that the request went through.
    expect(compact(shown([...log, ...todo()], RUNNING_JOB), { live: true })).toEqual([
      '[0 steps, 0 failed]',
    ]);
  });
});
