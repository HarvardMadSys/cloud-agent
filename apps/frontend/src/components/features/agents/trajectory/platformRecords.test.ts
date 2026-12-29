import { describe, expect, it } from 'vitest';

import { translate } from '@/lib/i18n/translate';
import { stored, storedOnClock as record } from '@/test/storedEvents';
import { turnContextFromJobs } from './conversationSteps';
import type { RunOutcome } from './runOutcome';
import { stageTimes } from './sandboxSetup';
import { buildTrajectorySteps, type StoredEvent, type TurnContext } from './trajectorySteps';
import { nextError } from './trajectoryNavigation';
import { executionSteps, filterSteps, listedSteps, stepDetail } from './trajectoryStepText';

const t = (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
  translate('en', key, vars);

const phase = (id: number, name: string, facts: Record<string, unknown> = {}, over = {}) =>
  record(id, 'lifecycle', { phase: name, ...facts }, over);

const SETUP = [
  phase(1, 'started'),
  phase(2, 'workspace_preparing'),
  phase(5, 'checked_out'),
  phase(7, 'environment_prepared', {
    steps: [
      { phase: 'setup', state: 'succeeded', duration_seconds: 0, ran: false, detail: 'Installed' },
      { phase: 'start', state: 'succeeded', duration_seconds: 1.5 },
    ],
  }),
  phase(8, 'workspace_ready'),
  phase(9, 'init'),
];
const ANSWER = record(10, 'message', { text: 'Done.' });

function context(outcome: RunOutcome | null, active = false): TurnContext {
  return { isAttemptActive: () => active, attemptOutcome: () => outcome };
}

const build = (events: StoredEvent[], outcome: RunOutcome | null = 'completed', active = false) =>
  buildTrajectorySteps(events, context(outcome, active));

const rows = (events: StoredEvent[], outcome?: RunOutcome | null, active?: boolean) =>
  listedSteps(build(events, outcome, active)).map(({ label, stepNo, diagnostic }) =>
    diagnostic ? label : `${stepNo} ${label}`,
  );

describe('the sandbox setup', () => {
  it('is one row before the first step, without a number', () => {
    expect(rows([...SETUP, ANSWER])).toEqual(['Sandbox setup', '1 Assistant message']);
  });

  it('adds nothing to the steps that are counted', () => {
    const counted = executionSteps(build([...SETUP, ANSWER]));
    expect(counted.map((step) => step.key)).toEqual(
      executionSteps(build([ANSWER])).map((step) => step.key),
    );
  });

  it('holds every stage in order, and the records they came from', () => {
    const [setup] = build([...SETUP, ANSWER]);
    expect(setup.setup?.stages.map((stage) => t(stage.label))).toEqual([
      'Container started',
      'Preparing workspace',
      'Repository ready',
      'Environment scripts',
      'Workspace ready',
      'Agent ready',
    ]);
    expect(setup.sourceEvents.map((event) => event.id)).toEqual([1, 2, 5, 7, 8, 9]);
    expect(setup).toMatchObject({ status: 'completed', detail: '6 stages' });
  });

  describe('with the stages of the startup', () => {
    const stage = (id: number, payload: Record<string, unknown>) => record(id, 'stage', payload);
    const STARTUP = [
      stage(20, { began: 'startup' }),
      stage(21, { ended: 'reserve', began: 'supervisor_acquire' }),
    ];
    const LATER = stage(22, { ended: 'startup', facts: { startup_path: 'new_group' } });
    // Stored before the attempt's first milestone, and the last before its first answer.
    const events = [...STARTUP, ...SETUP, LATER, ANSWER].map((event, index) => ({
      ...event,
      id: index + 1,
      seq: index + 1,
    }));
    const without = events.filter((event) => event.event_type !== 'stage');

    it('is the same row, in the same place, with the same time', () => {
      const [read, plain] = [events, without].map((one) =>
        listedSteps(build(one)).map(({ sourceEvents: _records, ...step }) => step),
      );
      expect(read).toEqual(plain);
    });

    it('holds their records with its own, in the order of the log', () => {
      const [setup] = listedSteps(build(events));
      expect(setup.sourceEvents.map((event) => event.id)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9]);
      expect(setup.setup?.stages).toHaveLength(6);
    });

    it('is no row of an attempt that got no further than them', () => {
      expect(rows(STARTUP, 'failed')).toEqual([]);
      const error = record(23, 'error', { text: 'No room.' });
      expect(rows([...STARTUP, error], 'failed')).toEqual(rows([error], 'failed'));
    });
  });

  it('gives a script no time when it did not run in this run', () => {
    const [setup] = build(SETUP);
    expect(setup.setup?.stages[3].scripts).toEqual([
      { phase: 'setup', state: 'succeeded', durationMs: null, detail: 'Installed' },
      { phase: 'start', state: 'succeeded', durationMs: 1500, detail: '' },
    ]);
  });

  it('counts each stage from the claim, or from the first stage without one', () => {
    const [{ setup }] = build(SETUP);
    const claimedAt = Date.UTC(2026, 7, 19, 10, 0, 0) - 2000;
    expect(stageTimes(setup!, claimedAt).slice(0, 3)).toEqual([
      { offsetMs: 3000, tookMs: 3000 },
      { offsetMs: 4000, tookMs: 1000 },
      { offsetMs: 7000, tookMs: 3000 },
    ]);
    expect(stageTimes(setup!, undefined).slice(0, 2)).toEqual([
      { offsetMs: 0, tookMs: null },
      { offsetMs: 1000, tookMs: 1000 },
    ]);
  });

  it('says no time for a stage whose record has none', () => {
    const [{ setup }] = build([stored(1, 'lifecycle', { phase: 'started' })]);
    expect(stageTimes(setup!, undefined)).toEqual([{ offsetMs: null, tookMs: null }]);
  });

  it.each([
    ['failed', false, 'failed', 'Failed after: Repository ready'],
    ['stopped', false, 'cancelled', 'Stopped after: Repository ready'],
    [null, false, 'unknown', 'Last recorded stage: Repository ready'],
    [null, true, 'waiting', 'Repository ready'],
  ] as const)('that ended %s (active: %s) reads as %s', (outcome, active, status, detail) => {
    const [setup] = build(SETUP.slice(0, 3), outcome, active);
    expect(setup.status).toBe(status);
    expect(stepDetail(t, setup)).toBe(detail);
  });

  describe('of an attempt that a later one replaced', () => {
    const jobs = [{ id: 'job-1', state: 'running', turn_no: 1, current_attempt_id: 2 }];
    const died = SETUP.slice(0, 3);
    const next = phase(20, 'started', {}, { attempt_id: 2 });
    const read = (...ending: StoredEvent[]) =>
      listedSteps(buildTrajectorySteps([...died, ...ending, next], turnContextFromJobs(jobs)));

    it('failed when its own error record says so', () => {
      const reason = 'Environment preparation failed: HTTP 502 Bad Gateway';
      const listed = read(record(8, 'error', { text: reason }));
      expect(listed[0]).toMatchObject({ status: 'failed', isError: true, setup: { reason } });
      expect(stepDetail(t, listed[0])).toBe('Failed after: Repository ready');
      expect(nextError(listed, listed, null)?.key).toBe('setup:job-1:1');
    });

    it('did not finish when the platform ended it', () => {
      const [setup] = read(record(8, 'attempt_superseded', { reason: 'lease_expired' }));
      expect(setup).toMatchObject({ isError: false, setup: { leaseExpired: true } });
      expect(stepDetail(t, setup)).toBe('Did not finish. Last stage: Repository ready');
    });

    it('did not finish when nothing says why', () => {
      const [setup] = read();
      expect(setup).toMatchObject({ isError: false, setup: { state: 'unfinished' } });
      expect(stepDetail(t, setup)).toBe('Did not finish. Last stage: Repository ready');
    });

    it('is read again when the turn’s row names the later one', () => {
      const first = buildTrajectorySteps(
        died,
        turnContextFromJobs([{ ...jobs[0], current_attempt_id: 1 }]),
      );
      expect(first[0].setup?.state).toBe('running');
      expect(buildTrajectorySteps(died, turnContextFromJobs(jobs))[0].setup?.state).toBe(
        'unfinished',
      );
    });
  });

  it('did not finish while the turn waits for its next attempt', () => {
    // The row still names the attempt that ended.
    const jobs = [{ id: 'job-1', state: 'queued', turn_no: 1, current_attempt_id: 1 }];
    const ended = record(8, 'attempt_superseded', { reason: 'lease_expired' });
    const [setup] = buildTrajectorySteps([...SETUP.slice(0, 3), ended], turnContextFromJobs(jobs));
    expect(setup.setup?.state).toBe('unfinished');
  });

  it('takes no error of the agent’s for its own', () => {
    const [setup] = build([...SETUP, ANSWER, record(11, 'error', { text: 'overloaded' })], null);
    expect(setup.setup).toMatchObject({ state: 'ready' });
    expect(setup.setup).not.toHaveProperty('reason');
  });

  it('keeps one row for each attempt', () => {
    const second = { attempt_id: 2 };
    const retried = [phase(20, 'started', {}, second), phase(21, 'workspace_ready', {}, second)];
    const setups = build([...SETUP, ...retried]).filter((step) => step.setup);
    expect(setups.map((step) => step.key)).toEqual(['setup:job-1:1', 'setup:job-1:2']);
  });

  it('is found by the name of a stage', () => {
    const listed = listedSteps(build([...SETUP, ANSWER]));
    expect(filterSteps(listed, 'repository ready', t).map((step) => step.label)).toEqual([
      'Sandbox setup',
    ]);
  });
});

describe('what the agent reports of itself', () => {
  it('is listed without a number, and a later start is no setup', () => {
    const later = [phase(11, 'init'), phase(12, 'result', { num_turns: 3 })];
    expect(rows([...SETUP, ANSWER, ...later])).toEqual([
      'Sandbox setup',
      '1 Assistant message',
      'Agent ready',
      'Agent finished',
    ]);
    expect(build([ANSWER, ...later]).at(-1)?.detail).toBe('num_turns: 3');
  });

  it('is no setup when nothing else was recorded of one', () => {
    expect(rows([phase(1, 'init'), ANSWER])).toEqual(['Agent ready', '1 Assistant message']);
  });

  it('leaves a subagent’s own end out', () => {
    const end = phase(11, 'result', { parent_tool_use_id: 'call_1' });
    expect(rows([ANSWER, end])).toEqual(['1 Assistant message']);
  });

  it('lists the notice that tools reported errors', () => {
    const notice = phase(11, 'shared_tool_errors_observed', { count: 2 });
    const [, listed] = listedSteps(build([ANSWER, notice]));
    expect(listed).toMatchObject({ label: 'Some tools encountered errors', detail: 'count: 2' });
  });

  it('leaves other bookkeeping out of the list', () => {
    const usage = record(11, 'usage', { input_tokens: 3 });
    expect(rows([ANSWER, usage, phase(12, 'shared_workspace_settled')])).toEqual([
      '1 Assistant message',
    ]);
  });
});

describe('what the Trajectory says of a failure', () => {
  it.each([
    ['text', '[ede_diagnostic] result_type=user stop_reason=tool_use'],
    ['detail', 'agent reported an error: overloaded; [ede_diagnostic] result_type=user'],
  ])('is a numbered step with the diagnostic reason in its %s', (field, reason) => {
    const [, error] = listedSteps(build([ANSWER, record(11, 'error', { [field]: reason })]));
    expect(error).toMatchObject({ stepNo: 2, status: 'failed', detail: reason });
  });

  it('is a numbered step with the host’s count of failed calls', () => {
    const count = record(11, 'error', { text: '2 tool calls failed' });
    const [, outcome] = listedSteps(build([ANSWER, count], 'failed'));
    expect(outcome.stepNo).toBe(2);
    expect(stepDetail(t, outcome)).toBe('2 tool calls failed');
  });
});

describe('to-do updates', () => {
  it.each([
    ['TodoWrite', { todos: [{ content: 'Fix it', status: 'pending' }] }],
    ['TaskCreate', { subject: 'Fix it' }],
    ['TaskUpdate', { taskId: '1', status: 'completed' }],
    ['update_plan', { plan: [{ step: 'Fix it', status: 'pending' }] }],
  ])('by %s are numbered steps', (name, input) => {
    const steps = listedSteps(build([ANSWER, record(11, 'tool_use', { id: 'c1', name, input })]));
    expect(steps.at(-1)).toMatchObject({ kind: 'tool', stepNo: 2, toolName: name });
  });
});
