import { describe, expect, it } from 'vitest';

import { translate, type Translator } from '@/lib/i18n/translate';
import type { AttemptLog, ToldSpan } from '@/lib/api/agents/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { jobRow } from '@/test/agentJobs';
import { attemptLog, call, happened, text, told } from '@/test/trajectories';
import { stageSpans, stageTimes } from './sandboxSetup';
import { nextError } from './trajectoryNavigation';
import { createStepsReader, type StepTurn } from './trajectorySteps';
import { executionSteps, filterSteps, listedSteps, stepDetail } from './trajectoryStepText';

const t: Translator = (key, vars) => translate('en', key, vars);

type Spans = NonNullable<Parameters<typeof attemptLog>[0]>;

const at = (second: number) => new Date(Date.UTC(2026, 7, 19, 10, 0, second)).toISOString();

const stage = (name: string, second: number, fields: Partial<ToldSpan> = {}) =>
  happened(name, fields.data, { started_at: at(second), ...fields });

const STARTED = stage('started', 1);
/** It is over as the workspace is ready. */
const PREPARING = stage('workspace_preparing', 2, { duration_ms: 6000 });
const CHECKED_OUT = stage('checked_out', 5);
const SCRIPTS = stage('environment_prepared', 7, {
  data: {
    steps: [
      { phase: 'setup', state: 'succeeded', duration_seconds: 0, ran: false, detail: 'Installed' },
      { phase: 'start', state: 'succeeded', duration_seconds: 1.5 },
    ],
  },
});
const SETUP = [STARTED, PREPARING, CHECKED_OUT, SCRIPTS, stage('init', 9)];
/** The same setup, cut off after the checkout. */
const CUT = [STARTED, stage('workspace_preparing', 2, { state: 'open' }), CHECKED_OUT];
const ANSWER = text('Done.');

const row = (fields: Partial<StepTurn> = {}): StepTurn =>
  jobRow({
    id: 'ajob_1',
    turn_no: 1,
    state: 'succeeded',
    current_attempt_id: 1,
    task_prompt: 'Fix it',
    created_at: null,
    ...fields,
  });

const ofAttempts = (attempts: AttemptLog[], turn?: StepTurn) =>
  createStepsReader()(withRead(NO_TRAJECTORY, attempts), turn ? [turn] : []).filter(
    ({ key }) => !key.startsWith('user:'),
  );

const build = (spans: Spans, fields: Partial<AttemptLog> = {}, turn?: StepTurn) =>
  ofAttempts([attemptLog(spans, fields)], turn);

const listed = (spans: Spans) =>
  listedSteps(build(spans)).map(({ label, stepNo, diagnostic }) =>
    diagnostic ? label : `${stepNo} ${label}`,
  );

const stagesOf = (spans: Spans) => build(spans)[0].setup!.stages.map(({ label }) => t(label));

describe('the sandbox setup', () => {
  it('is one row before the first step, without a number', () => {
    expect(listed([...SETUP, ANSWER])).toEqual(['Sandbox setup', '1 Assistant message']);
  });

  it('adds nothing to the steps that are counted', () => {
    const counted = executionSteps(build([...SETUP, ANSWER]));
    expect(counted.map(({ label, stepNo }) => [label, stepNo])).toEqual([['Assistant message', 1]]);
  });

  it('holds every stage in order, and the spans they came from', () => {
    const log = attemptLog([...SETUP, ANSWER]);
    const [setup] = ofAttempts([log]);
    expect(setup.setup?.stages.map(({ label, at: time }) => [t(label), time])).toEqual([
      ['Container started', at(1)],
      ['Preparing workspace', at(2)],
      ['Repository ready', at(5)],
      ['Environment scripts', at(7)],
      ['Workspace ready', at(8)],
      ['Agent ready', at(9)],
    ]);
    expect(setup.spans).toEqual(log.spans.slice(0, 5));
    expect(setup).toMatchObject({
      key: 'setup:1',
      status: 'completed',
      detail: '6 stages',
      at: at(1),
    });
  });

  it('keeps the order of its spans where their times are equal or not known', () => {
    const names = ['workspace_preparing', 'base_imported', 'checked_out', 'init'];
    const order = [
      'Preparing workspace',
      'Base commit imported',
      'Repository ready',
      'Workspace ready',
      'Agent ready',
    ];
    expect(stagesOf(names.map((name) => stage(name, 1, { duration_ms: 0 })))).toEqual(order);
    expect(stagesOf(names.map((name) => happened(name)))).toEqual(order);
  });

  it('has the ready workspace before the stages that came after it', () => {
    const prepared = stage('workspace_preparing', 2, { duration_ms: 1000 });
    expect(stagesOf([STARTED, prepared, CHECKED_OUT, SCRIPTS])).toEqual([
      'Container started',
      'Preparing workspace',
      'Workspace ready',
      'Repository ready',
      'Environment scripts',
    ]);
  });

  it('is not ready while its workspace is being prepared', () => {
    expect(stagesOf(CUT)).toEqual(['Container started', 'Preparing workspace', 'Repository ready']);
    const failed = [STARTED, stage('workspace_preparing', 2, { state: 'failed', duration_ms: 9 })];
    expect(stagesOf(failed)).toEqual(['Container started', 'Preparing workspace']);
  });

  it.each([
    [{}, 'Repository ready'],
    [{ reused: true }, 'Reusing this task’s workspace'],
    [{ temporary: true }, 'Empty workspace ready'],
  ])('says how the workspace came to be: %j', (data, label) => {
    expect(stagesOf([stage('checked_out', 5, { data })])).toEqual([label]);
  });

  describe('with the stages of the startup', () => {
    const STARTUP = [
      told('stage', { name: 'startup', started_at: at(0), duration_ms: 9_500 }),
      told('stage', { name: 'reserve', parent: 1, started_at: at(0), duration_ms: 400 }),
    ];
    const DISPATCH = told('stage', { name: 'prompt_dispatch', parent: 1, started_at: at(9) });
    // The first of them open before the attempt's first milestone, the last after it.
    const log = attemptLog([...STARTUP, ...SETUP, DISPATCH, ANSWER]);

    it('is the same row, in the same place, with the same time', () => {
      const [read, plain] = [
        [...STARTUP, ...SETUP, DISPATCH, ANSWER],
        [...SETUP, ANSWER],
      ].map((spans) =>
        listedSteps(build(spans)).map(({ stepNo, label, at: time }) => [stepNo, label, time]),
      );
      expect(read).toEqual(plain);
    });

    it('holds their spans with its own, in the order of the log', () => {
      const [setup] = listedSteps(ofAttempts([log]));
      expect(setup.spans).toEqual(log.spans.slice(0, 8));
      expect(setup.setup?.stages).toHaveLength(6);
    });

    it('is no row of an attempt that got no further than them', () => {
      expect(build(STARTUP)).toEqual([]);
    });
  });

  it('gives a script no time when it did not run in this run', () => {
    const [{ setup }] = build(SETUP);
    expect(setup?.stages[3].scripts).toEqual([
      { phase: 'setup', state: 'succeeded', durationMs: null, detail: 'Installed' },
      { phase: 'start', state: 'succeeded', durationMs: 1500, detail: '' },
    ]);
  });

  it('counts each stage from the claim, or from the first stage without one', () => {
    const claimed = build(SETUP, { started_at: '2026-08-19T09:59:58.000Z' })[0].setup!;
    expect(stageTimes(claimed).slice(0, 3)).toEqual([
      { offsetMs: 3000, tookMs: 3000 },
      { offsetMs: 4000, tookMs: 1000 },
      { offsetMs: 7000, tookMs: 3000 },
    ]);
    expect(stageSpans(claimed)).toEqual({ whole: 10_000, container: 3000, workspace: 7000 });
    expect(stageTimes(build(SETUP)[0].setup!).slice(0, 2)).toEqual([
      { offsetMs: 0, tookMs: null },
      { offsetMs: 1000, tookMs: 1000 },
    ]);
  });

  it('says no time for a stage whose time is not known', () => {
    const [{ setup }] = build([happened('started')]);
    expect(stageTimes(setup!)).toEqual([{ offsetMs: null, tookMs: null }]);
  });

  it.each([
    [row({ state: 'failed' }), 'finished', 'failed', 'Failed after: Repository ready'],
    [
      row({ state: 'cancelled', cancel_requested: true }),
      'finished',
      'cancelled',
      'Stopped after: Repository ready',
    ],
    [row({ state: 'cancelled' }), 'finished', 'cancelled', 'Stopped after: Repository ready'],
    [undefined, 'finished', 'unknown', 'Last recorded stage: Repository ready'],
    [undefined, 'aborted', 'unknown', 'Did not finish. Last stage: Repository ready'],
    [undefined, 'superseded', 'unknown', 'Did not finish. Last stage: Repository ready'],
    [row({ state: 'running' }), 'running', 'waiting', 'Repository ready'],
    // The turn ended first, and the attempt does not say so yet.
    [row({ state: 'failed' }), 'running', 'failed', 'Failed after: Repository ready'],
  ] as const)('of a turn %j, whose attempt is %s, reads as %s', (turn, attempt, status, detail) => {
    const [setup] = build(CUT, { status: attempt }, turn);
    expect(setup.status).toBe(status);
    expect(stepDetail(t, setup)).toBe(detail);
  });

  it.each([
    ['the agent took a step', [...CUT, ANSWER]],
    ['the agent made a call', [...CUT, call('Bash', {}, null)]],
    ['its workspace was ready', SETUP],
  ])('is ready once %s, however the turn ended', (_, spans) => {
    const [setup] = build(spans, { status: 'superseded' }, row({ state: 'failed' }));
    expect(setup).toMatchObject({ status: 'completed', setup: { state: 'ready' } });
  });

  describe('of an attempt that a later one replaced', () => {
    const turn = row({ state: 'running', current_attempt_id: 2 });
    const next = attemptLog([STARTED], { attempt_id: 2, attempt_no: 2, status: 'running' });
    const read = (...ending: Spans) =>
      listedSteps(
        ofAttempts([attemptLog([...CUT, ...ending], { status: 'superseded' }), next], turn),
      );

    it('failed when its own error says so', () => {
      const reason = 'Environment preparation failed: HTTP 502 Bad Gateway';
      const rows = read(happened('error', {}, { state: 'failed', output: reason }));
      expect(rows[0]).toMatchObject({ status: 'failed', setup: { state: 'failed', reason } });
      expect(stepDetail(t, rows[0])).toBe('Failed after: Repository ready');
      expect(nextError(rows, rows, null)?.key).toBe('setup:1');
    });

    it('did not finish when the platform ended it', () => {
      const [setup] = read(happened('attempt_superseded', { reason: 'lease_expired' }));
      expect(setup).toMatchObject({ setup: { state: 'unfinished', leaseExpired: true } });
      expect(read(happened('attempt_superseded', { reason: 'other' }))[0].setup).not.toHaveProperty(
        'leaseExpired',
      );
    });

    it('is followed by the setup of the later one', () => {
      const setups = read().filter(({ setup }) => setup);
      expect(setups.map(({ key, setup }) => [key, setup?.state])).toEqual([
        ['setup:1', 'unfinished'],
        ['setup:2', 'running'],
      ]);
    });
  });

  it('takes no error of the agent’s for its own', () => {
    const error = happened('error', {}, { state: 'failed', output: 'overloaded' });
    const [{ setup }] = build([...SETUP, ANSWER, error]);
    expect(setup).toMatchObject({ state: 'ready' });
    expect(setup).not.toHaveProperty('reason');
  });

  it('takes no count of failed calls for its reason', () => {
    const count = happened('error', {}, { state: 'failed', output: '1 tool call failed' });
    expect(build([...CUT, count], {}, row({ state: 'failed' }))[0].setup).not.toHaveProperty(
      'reason',
    );
  });

  it('is found by the name of a stage', () => {
    const rows = listedSteps(build([...SETUP, ANSWER]));
    expect(filterSteps(rows, 'repository ready', t).map(({ label }) => label)).toEqual([
      'Sandbox setup',
    ]);
  });

  it('leaves what the agent reported of itself with the agent’s own step', () => {
    const init = stage('init', 9, { data: { harness: { tools: ['Bash'] } } });
    const steps = build([init, STARTED, ANSWER]);
    expect(steps[0].setup).toBeDefined();
    expect(steps[0].harness).toBeUndefined();
    expect(steps.find(({ label }) => label === 'init')?.harness?.tools).toEqual(['Bash']);
  });
});

describe('what the agent reports of itself', () => {
  it('is listed without a number, and a later start is no setup', () => {
    const later = [happened('init'), happened('result', { num_turns: 3 })];
    expect(listed([...SETUP, ANSWER, ...later])).toEqual([
      'Sandbox setup',
      '1 Assistant message',
      'Agent ready',
      'Agent finished',
    ]);
    expect(build([ANSWER, ...later]).at(-1)?.detail).toBe('num_turns: 3');
  });

  it('is no setup when nothing else was recorded of one', () => {
    expect(listed([happened('init'), ANSWER])).toEqual(['Agent ready', '1 Assistant message']);
  });

  it('leaves a subagent’s own start and end out', () => {
    const spans = [
      call('Task', {}, 'ok'),
      ...['init', 'result'].map((name) => happened(name, {}, { agent: 1 })),
    ];
    expect(listed(spans)).toEqual(['1 Task']);
  });

  it('lists the notice that tools reported errors', () => {
    const [, notice] = listedSteps(
      build([ANSWER, happened('shared_tool_errors_observed', { count: 2 })]),
    );
    expect(notice).toMatchObject({ label: 'Some tools encountered errors', detail: 'count: 2' });
  });

  it('is a numbered step when it failed', () => {
    const failed = happened('result', {}, { state: 'failed', output: 'Too long' });
    expect(listed([ANSWER, failed])).toEqual(['1 Assistant message', '2 result']);
  });

  it('leaves other bookkeeping out of the list, except that the model was asked again', () => {
    const others = ['usage', 'shared_workspace_settled', 'api_retry'].map((name) => happened(name));
    expect(listed([ANSWER, ...others, ANSWER])).toEqual([
      '1 Assistant message',
      'api_retry',
      '2 Assistant message',
    ]);
  });
});
