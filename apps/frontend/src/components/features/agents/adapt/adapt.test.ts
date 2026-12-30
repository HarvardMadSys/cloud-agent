import { describe, expect, it } from 'vitest';

import { attemptsOf, NO_TRAJECTORY, withRead, withRecords } from '@/lib/trajectory/trajectory';
import type { AttemptLog } from '@/lib/api/agents/spans';
import { createDisplayJobAdapter, toDisplayJob } from './jobAdapter';
import { ownerFailureMessage, siteMisconfiguredReason, toDisplayState } from './jobState';
import { goalView, RUNNING_JOB as JOB, threadFields } from '@/test/agentJobs';
import { attemptLog, call, happened, ownerMessage, text } from '@/test/trajectories';

const FIRST_TURN = { ...JOB, thread_id: 'thread_1', output_branch: 'agent/thread_1' };
const SECOND_TURN = { ...FIRST_TURN, id: 'ajob_2', parent_job_id: 'ajob_1', turn_no: 2 };

/** What a page holds once it has read `attempts`. */
const holding = (...attempts: AttemptLog[]) => withRead(NO_TRAJECTORY, attempts);
const failedWith = (output: string) =>
  attemptLog([happened('error', {}, { state: 'failed', output })]);

describe('owner failure wording', () => {
  it.each([
    'retained sandbox activation lease expired; context marked lost',
    'attempt dispatch failed (SandboxError)',
    'shared live chat failed unexpectedly: connection reset',
  ])('explains infrastructure failure without exposing internal terms: %s', (detail) => {
    const expected = 'The connection was interrupted before this response could be confirmed.';
    expect(ownerFailureMessage(detail)).toBe(expected);
    const job = toDisplayJob(
      { ...JOB, state: 'failed', detail },
      { trajectory: holding(failedWith(detail)) },
    );
    expect(job.stateNote).toBe(expected);
    expect(job.events).toMatchObject([{ kind: 'lifecycle', text: expected }]);
  });

  it('keeps actionable task errors and assistant content unchanged', () => {
    const detail = 'setup failed (1): missing package example';
    expect(ownerFailureMessage(detail)).toBe(detail);
    const said = 'Investigate why the lease expired.';
    expect(toDisplayJob(JOB, { trajectory: holding(attemptLog([text(said)])) }).events).toEqual([
      { kind: 'message', text: said, spanId: '1:1', attemptNo: 1 },
    ]);
  });

  it('treats a settled boundary as finished, not interrupted', () => {
    for (const detail of [
      'Agent CLI context settled, but job finalization expired; the prompt was not replayed',
    ]) {
      expect(ownerFailureMessage(detail)).toContain('The response finished');
    }
  });

  it('names a repository over the import limit as such, with its size when known', () => {
    const cases: [string, string][] = [
      [
        "source checkout (8.43 GiB including its Git objects) exceeds this host's 1.00 GiB retained import size limit",
        'This repository is larger than this server allows (8.43 GiB; the limit is 1.00 GiB).',
      ],
      [
        "source archive exceeds this host's 1.00 GiB retained import size limit",
        'This repository is larger than this server allows (the limit is 1.00 GiB).',
      ],
    ];
    for (const [detail, expected] of cases) {
      expect(ownerFailureMessage(detail)).toBe(expected);
      const job = toDisplayJob({ ...JOB, state: 'failed', detail }, {});
      expect(job.stateNote).toBe(expected);
      expect(job.failureCause).toBe('repository_too_large');
    }
    const other = toDisplayJob({ ...JOB, state: 'failed', detail: 'agent exited 1: boom' }, {});
    expect(other.failureCause).toBeUndefined();
  });

  it('shows what to repair in a damaged workspace as the host wrote it', () => {
    for (const detail of [
      'Your message did not reach the agent, because Git cannot use the repository o/n: it cannot read /workspace/.git/config. The files were left as they are. Repair that file in the terminal. Keep the line "sharedRepository = group" under [core]: without it, the next message prepares the workspace again and removes your files. Then send the message again, or start a new task.',
      "Your message did not reach the agent, because Git cannot use this task's workspace: it cannot open /workspace/.git, where the file HEAD may be missing or damaged. The files were left as they are. Repair it in the terminal. Then send the message again, or start a new task.",
      'Your message did not reach the agent, because Git cannot use the repository o/n: HEAD in /workspace names no commit. The files were left as they are. In the terminal, switch to a branch that has a commit, or make one. Then send the message again, or start a new task.',
    ]) {
      expect(ownerFailureMessage(detail)).toBe(detail);
    }
  });

  it("shows the agent's own reason for failing, not the end of its output", () => {
    const cases: [string, string][] = [
      [
        'agent reported an error: Failed to authenticate. API Error: 403 This account has no active API key, so its spending limit cannot be applied.',
        'Failed to authenticate. API Error: 403 This account has no active API key, so its spending limit cannot be applied.',
      ],
    ];
    for (const [detail, expected] of cases) {
      expect(ownerFailureMessage(detail)).toBe(expected);
      expect(toDisplayJob({ ...JOB, state: 'failed', detail }, {}).stateNote).toBe(expected);
    }
  });

  it('names a sandbox failure as one, without its internal paths', () => {
    const detail =
      "sandbox failed: shared member activation boundary failed: shared member permission normalization failed: chmod: cannot access '/agent-state/codex-members/abc/.tmp/plugins-clone-x': No such file or directory";
    expect(ownerFailureMessage(detail)).toBe('The sandbox failed while running this response.');
  });

  it('keeps a site misconfiguration in its own words and marks it for an admin', () => {
    // The runner's SITE_MISCONFIGURED_MCP, verbatim.
    const detail =
      'Site misconfigured: this chat uses connected tools, but the server that ran it ' +
      'has no MCP relay. Ask an admin to finish setting up the site.';
    expect(ownerFailureMessage(detail)).toBe(detail);
    const job = toDisplayJob({ ...JOB, state: 'failed', detail }, {});
    expect(job.stateNote).toBe(detail);
    expect(job.failureCause).toBe('site_misconfigured');
    expect(siteMisconfiguredReason(detail)).toBe(
      'This chat uses connected tools, but the server that ran it has no MCP relay. ' +
        'Ask an admin to finish setting up the site.',
    );
  });

  it('distinguishes execution timeout and cancellation from connection failure', () => {
    expect(ownerFailureMessage('shared Agent CLI turn exceeded its execution timeout')).toBe(
      'This response took too long and was stopped.',
    );
    expect(ownerFailureMessage('cancelled after an indeterminate retained Agent CLI turn')).toBe(
      'This response was stopped at your request.',
    );
  });
});

describe('toDisplayState', () => {
  it('separates published from merely finished', () => {
    // Both are idle conversations; each turn keeps whether it opened a pull request.
    expect(toDisplayState({ ...JOB, state: 'succeeded', published_pr_url: 'u' })).toBe('done');
    expect(toDisplayState({ ...JOB, state: 'succeeded', published_pr_url: null })).toBe(
      'needs_review',
    );
  });
});

describe('conversation display state', () => {
  it('preserves a cancelled turn while carrying the whole conversation activity', () => {
    const job = toDisplayJob({ ...JOB, state: 'cancelled', conversation_state: 'running' });
    expect(job.state).toBe('cancelled');
    expect(job.conversationState).toBe('running');
  });
});

describe('toDisplayJob', () => {
  it.each([null, 'ajob_previous'])(
    'does not infer a queue reason from the parent ID %s',
    (parent_job_id) => {
      const job = toDisplayJob({ ...JOB, state: 'queued', parent_job_id, detail: null });
      expect(job.state).toBe('queued');
      expect(job.stateNote).toBeUndefined();
    },
  );

  it("carries the conversation goal and this round's report", () => {
    const job = toDisplayJob({
      ...JOB,
      turn_source: 'goal',
      goal_round: 3,
      goal_report_parse: 'valid',
      goal_report_outcome: 'needs_input',
      goal_report_detail: 'which environment should this deploy to?',
      goal: goalView({
        objective: 'make `pytest` pass',
        state: 'paused',
        revision: 4,
        rounds_used: 3,
        pause_reason: 'needs_input',
        pause_detail: 'the agent stopped and asked for input',
      }),
    });
    expect(job.goal).toEqual({
      objective: 'make `pytest` pass',
      state: 'paused',
      revision: 4,
      roundsUsed: 3,
      maxRounds: 10,
      pauseReason: 'needs_input',
      pauseDetail: 'the agent stopped and asked for input',
    });
    expect(job.goalTurn).toEqual({
      round: 3,
      reportParse: 'valid',
      reportOutcome: 'needs_input',
      reportDetail: 'which environment should this deploy to?',
    });
  });

  it('says nothing about a goal on a conversation that has none', () => {
    const job = toDisplayJob(JOB);
    expect(job.goal).toBeUndefined();
    expect(job.goalTurn).toBeUndefined();
  });

  it("reads no completion report out of a person's own turn", () => {
    // A report-shaped row on a turn the owner sent is not a report the platform made.
    const job = toDisplayJob({
      ...JOB,
      turn_source: 'human',
      goal_report_parse: 'valid',
      goal_report_outcome: 'complete',
      goal_report_detail: 'all green',
    });
    expect(job.goalTurn).toBeUndefined();
  });

  it('uses server-authoritative base and output branch fields', () => {
    const job = toDisplayJob({ ...JOB, base_ref: 'dev', output_branch: 'agent/thread_7' });
    expect(job.baseRef).toBe('dev');
    expect(job.branch).toBe('agent/thread_7');
  });

  it('lists no changed files before the workspace is read', () => {
    expect(toDisplayJob(JOB).diffFiles).toEqual([]);
  });

  it('marks a superseded attempt rather than showing it live', () => {
    const job = toDisplayJob(
      { ...JOB, current_attempt_id: 11 },
      {
        trajectory: holding(
          attemptLog([happened('attempt_superseded')], { attempt_id: 10, status: 'superseded' }),
          attemptLog([text('Again')], { attempt_id: 11, attempt_no: 2, status: 'running' }),
        ),
      },
    );
    expect(job.attempts).toEqual([
      {
        id: 10,
        no: 1,
        status: 'superseded',
        note: 'This run was interrupted. Another run started.',
      },
      { id: 11, no: 2, status: 'live' },
    ]);
    expect(job.currentAttemptNo).toBe(2);
  });

  it('does not invent a replacement when lease loss terminates the only attempt', () => {
    const job = toDisplayJob(
      { ...JOB, state: 'failed', current_attempt_id: 10 },
      { trajectory: holding(attemptLog([], { attempt_id: 10, status: 'superseded' })) },
    );
    expect(job.attempts).toHaveLength(1);
    expect(job.attempts[0].note).toBe('This run was interrupted.');
  });

  it('knows no current attempt before the turn has one', () => {
    const job = toDisplayJob({ ...JOB, state: 'queued', current_attempt_id: null });
    expect(job.attempts).toEqual([]);
    expect(job.currentAttemptNo).toBeUndefined();
  });

  it('keeps a message sent into a running turn where it arrived, marked as such', () => {
    const said = 'also check the docs';
    const earlier = attemptLog([text('Looking.'), ownerMessage(said), text('Read them.')], {
      job_id: 'ajob_0',
    });
    const stored = (id: number, content: string, mid_turn?: boolean) => ({
      id,
      role: 'user' as const,
      content,
      job_id: 'ajob_0',
      created_at: null,
      ...(mid_turn ? { mid_turn } : {}),
    });
    const job = toDisplayJob(
      { ...FIRST_TURN, parent_job_id: 'ajob_0', turn_no: 2 },
      {
        trajectory: holding(earlier),
        thread: {
          ...threadFields('thread_1'),
          title: 'Stable conversation title',
          jobs: [{ ...FIRST_TURN, id: 'ajob_0', state: 'succeeded' }],
          messages: [stored(1, 'first question'), stored(2, said, true)],
        },
      },
    );
    expect(job.threadMessages?.map((message) => [message.content, message.midTurn])).toEqual([
      ['first question', undefined],
      [said, true],
    ]);
    expect(job.historyTurns?.[0].events.map(({ kind }) => kind)).toEqual([
      'message',
      'user_message',
      'message',
    ]);
  });

  it('renders earlier thread messages without duplicating the current turn', () => {
    const job = toDisplayJob(
      { ...FIRST_TURN, parent_job_id: 'ajob_0', turn_no: 2 },
      {
        thread: {
          ...threadFields('thread_1'),
          title: 'Stable conversation title',
          jobs: [{ ...FIRST_TURN, id: 'ajob_0' }],
          messages: [
            {
              id: 1,
              role: 'user',
              content: 'first question',
              job_id: 'ajob_0',
              created_at: null,
            },
            {
              id: 2,
              role: 'assistant',
              content: 'first answer',
              job_id: 'ajob_0',
              created_at: null,
            },
            {
              id: 3,
              role: 'user',
              content: JOB.task_prompt,
              job_id: JOB.id,
              created_at: null,
            },
          ],
        },
      },
    );

    expect(job.prompt).toBe(JOB.task_prompt);
    expect(job.title).toBe('Stable conversation title');
    expect(job.turnNo).toBe(2);
    expect(job.branch).toBe('agent/thread_1');
    expect(job.threadMessages?.map((message) => message.content)).toEqual([
      'first question',
      'first answer',
    ]);
  });

  it('reconstructs a previous turn with its tool activity in stream order', () => {
    const current = SECOND_TURN;
    const job = toDisplayJob(current, {
      thread: {
        ...threadFields('thread_1'),
        jobs: [{ ...FIRST_TURN, native_fork_available: true }, current],
        messages: [
          { id: 1, role: 'user', content: 'first question', job_id: 'ajob_1', created_at: null },
          { id: 2, role: 'assistant', content: 'first answer', job_id: 'ajob_1', created_at: null },
        ],
      },
      trajectory: holding(
        attemptLog([call('Bash', { command: 'pwd' }, '/workspace'), text('first answer')]),
      ),
    });

    expect(job.historyTurns).toHaveLength(1);
    expect(job.historyTurns?.[0].forkable).toBe(true);
    expect(job.historyTurns?.[0].messages[0].content).toBe('first question');
    expect(job.historyTurns?.[0].events).toEqual([
      expect.objectContaining({ kind: 'tool_use', detail: 'pwd', output: ['/workspace'] }),
      expect.objectContaining({ kind: 'message', text: 'first answer' }),
    ]);
  });

  it("carries a stored turn's outcome onto its rail entry", () => {
    // The rail reads a failed turn from the thread's job row, not from its trajectory.
    const current = { ...SECOND_TURN, state: 'succeeded' as const };
    const job = toDisplayJob(current, {
      thread: {
        ...threadFields('thread_1'),
        jobs: [{ ...FIRST_TURN, state: 'failed' }, current],
        messages: [],
      },
    });

    expect(job.state).toBe('needs_review');
    expect(job.historyTurns?.[0].state).toBe('failed');
  });

  it('renders a settled turn from stored messages when it has no trajectory', () => {
    // A fork's copied anchor never streamed: its thread messages are the only record, prompt
    // included.
    const job = toDisplayJob(
      { ...JOB, id: 'ajob_2', state: 'succeeded', thread_id: 'thread_1', turn_no: 2 },
      {
        thread: {
          ...threadFields('thread_1'),
          jobs: [{ ...FIRST_TURN, id: 'ajob_0' }],
          messages: [
            { id: 1, role: 'user', content: 'first question', job_id: 'ajob_0', created_at: null },
            {
              id: 2,
              role: 'assistant',
              content: 'first answer',
              job_id: 'ajob_0',
              created_at: null,
            },
            { id: 3, role: 'user', content: 'forked question', job_id: 'ajob_2', created_at: null },
            {
              id: 4,
              role: 'assistant',
              content: 'forked answer',
              job_id: 'ajob_2',
              created_at: null,
            },
          ],
        },
      },
    );

    expect(job.threadMessages?.map((message) => message.content)).toEqual([
      'first question',
      'first answer',
      'forked question',
      'forked answer',
    ]);
    expect(job.historyIncludesPrompt).toBe(true);
  });

  it('keeps a live turn rendering from its stream, not from thread copies', () => {
    const job = toDisplayJob(
      { ...JOB, id: 'ajob_2', state: 'running', thread_id: 'thread_1', turn_no: 2 },
      {
        thread: {
          ...threadFields('thread_1'),
          jobs: [],
          messages: [
            {
              id: 3,
              role: 'user',
              content: 'current question',
              job_id: 'ajob_2',
              created_at: null,
            },
          ],
        },
      },
    );

    expect(job.threadMessages).toEqual([]);
    expect(job.historyIncludesPrompt).toBe(false);
  });

  it('does not duplicate a settled turn that already streamed its answer', () => {
    const job = toDisplayJob(
      { ...JOB, id: 'ajob_2', state: 'succeeded', thread_id: 'thread_1', turn_no: 2 },
      {
        trajectory: holding(attemptLog([text('streamed answer')], { job_id: 'ajob_2' })),
        thread: {
          ...threadFields('thread_1'),
          jobs: [],
          messages: [
            { id: 3, role: 'user', content: 'q', job_id: 'ajob_2', created_at: null },
            {
              id: 4,
              role: 'assistant',
              content: 'streamed answer',
              job_id: 'ajob_2',
              created_at: null,
            },
          ],
        },
      },
    );

    expect(job.threadMessages).toEqual([]);
    expect(job.historyIncludesPrompt).toBe(false);
  });

  it('does not render turns queued after the job being viewed as history', () => {
    const current = { ...JOB, thread_id: 'thread_1', turn_no: 2 };
    const future = { ...JOB, id: 'ajob_3', thread_id: 'thread_1', turn_no: 3 };
    const job = toDisplayJob(current, {
      thread: {
        ...threadFields('thread_1'),
        jobs: [{ ...JOB, id: 'ajob_1', thread_id: 'thread_1', turn_no: 1 }, current, future],
        messages: [
          { id: 1, role: 'user', content: 'first', job_id: 'ajob_1', created_at: null },
          { id: 2, role: 'user', content: 'future', job_id: 'ajob_3', created_at: null },
        ],
      },
    });

    expect(job.threadMessages?.map((message) => message.content)).toEqual(['first']);
  });

  it('keeps the thread draft PR visible on a later no-op turn', () => {
    const previous = {
      ...JOB,
      id: 'ajob_0',
      thread_id: 'thread_1',
      turn_no: 1,
      published_pr_url: 'https://github.com/o/n/pull/44',
    };
    const current = {
      ...JOB,
      thread_id: 'thread_1',
      turn_no: 2,
      state: 'succeeded' as const,
      published_pr_url: null,
    };
    const job = toDisplayJob(current, {
      thread: { ...threadFields('thread_1'), jobs: [previous, current], messages: [] },
    });

    expect(job.prUrl).toBe('https://github.com/o/n/pull/44');
  });

  it('opens the latest session PR when an earlier turn has the closed PR URL', () => {
    const previous = {
      ...JOB,
      thread_id: 'thread_1',
      turn_no: 1,
      published_pr_url: 'https://github.com/o/n/pull/44',
    };
    const current = {
      ...previous,
      id: 'ajob_2',
      turn_no: 2,
      published_pr_url: 'https://github.com/o/n/pull/45',
    };
    const job = toDisplayJob(previous, {
      thread: { ...threadFields('thread_1'), jobs: [previous, current], messages: [] },
    });

    expect(job.prUrl).toBe('https://github.com/o/n/pull/45');
  });

  it('keeps a fresh PR update while the thread read still has the earlier URL', () => {
    const stale = {
      ...JOB,
      thread_id: 'thread_1',
      turn_no: 2,
      published_pr_url: 'https://github.com/o/n/pull/44',
    };
    const fresh = { ...stale, published_pr_url: 'https://github.com/o/n/pull/45' };
    const job = toDisplayJob(fresh, {
      thread: { ...threadFields('thread_1'), jobs: [stale], messages: [] },
    });

    expect(job.prUrl).toBe('https://github.com/o/n/pull/45');
  });
});

describe('the stored messages of a turn', () => {
  const stored = (role: 'user' | 'assistant', content: string, mid_turn = false) => ({
    id: content.length,
    role,
    content,
    job_id: JOB.id,
    created_at: null,
    mid_turn,
  });
  const SETTLED = { ...JOB, thread_id: 'thread_1', state: 'succeeded' as const };
  const messages = [stored('user', 'question'), stored('assistant', 'stored answer')];
  const shown = (
    row: typeof JOB,
    { attempts = [], ...options }: { attempts?: AttemptLog[]; isLoading?: () => boolean } = {},
    own = messages,
  ) =>
    toDisplayJob(row, {
      trajectory: holding(...attempts),
      thread: { ...threadFields('thread_1'), jobs: [row], messages: own },
      ...options,
    });
  const loading = { isLoading: () => true };

  it('can end with a goal report where the log says so, or says nothing yet', () => {
    const answer = (...given: Parameters<typeof shown>) =>
      shown(...given).threadMessages?.at(-1)?.underGoal;
    const started = (producer: string) =>
      attemptLog([happened('started', { context_injections: [{ producer }] })]);

    expect(answer(SETTLED, { attempts: [started('goal')] })).toBe(true);
    expect(answer(SETTLED, { attempts: [started('memory')] })).toBeUndefined();
    expect(answer(SETTLED)).toBeUndefined();
    expect(answer(SETTLED, loading)).toBe(true);
    // A fork's copy of a turn has no log at all.
    expect(answer({ ...SETTLED, forked_from_job_id: 'ajob_0' })).toBe(true);
    // The row of a goal's own round says it.
    expect(answer({ ...SETTLED, turn_source: 'goal' }, loading)).toBeUndefined();
  });

  it('stand for what is read of it while it is read', () => {
    const attempts = [
      attemptLog([
        call('Bash', 'ls', 'a.ts'),
        text('stored answer'),
        ownerMessage('also the docs'),
        text('The rest.'),
      ]),
    ];
    const kinds = (job: ReturnType<typeof shown>) => job.events.map(({ kind }) => kind);

    // The last reply of a turn that is over comes below what was done, which is not all read.
    const early = shown(SETTLED, { attempts, ...loading });
    expect(early.threadMessages).toHaveLength(2);
    expect(kinds(early)).toEqual([]);
    const running = shown(JOB, { attempts, ...loading });
    expect(running.threadMessages).toHaveLength(2);
    expect(kinds(running)).toEqual(['tool_use']);
    const read = shown(SETTLED, { attempts });
    expect(read.threadMessages).toEqual([]);
    expect(kinds(read)).toEqual(['tool_use', 'message', 'user_message', 'message']);
    // Without a stored copy, what is read so far shows at once.
    expect(kinds(shown(SETTLED, { attempts, ...loading }, []))).toEqual(kinds(read));
  });

  it('stand for a turn of which an attempt has no whole log', () => {
    const attempts = [
      attemptLog([], { whole: false, status: 'superseded' }),
      attemptLog([text('Only the second attempt')], { attempt_id: 2 }),
    ];
    const read = shown(SETTLED, { attempts });
    expect(read.threadMessages).toHaveLength(2);
    expect(read.events).toEqual([]);
  });

  it('show in a running turn only while it is read and there is more than its prompt', () => {
    const count = (...given: Parameters<typeof shown>) => shown(...given).threadMessages?.length;
    expect(count(JOB, loading)).toBe(2);
    expect(count(JOB)).toBe(0);
    expect(count(JOB, loading, messages.slice(0, 1))).toBe(0);
  });

  it('show where the turn ended without a word', () => {
    const attempts = [attemptLog([call('Bash', 'ls', 'a.ts'), text(' ')])];
    expect(shown(SETTLED, { attempts }).threadMessages).toHaveLength(2);
  });
});

describe('projecting a running turn again', () => {
  const running = holding(
    attemptLog(
      [
        call('bash', { command: 'pwd' }, null, { state: 'open' }),
        text('Checking.'),
        call('bash', { command: 'ls' }, null, { state: 'open' }),
      ],
      { status: 'running' },
    ),
  );
  const later = (seq: number, record: object) =>
    withRecords(running, JOB.id, [
      { attempt_id: 1, seq, no: 1, record: 'grow', ...record } as never,
    ]);

  it('keeps each unchanged row and makes a new one only for a row that changed', () => {
    const project = createDisplayJobAdapter();
    const before = project(JOB, { trajectory: running }).events;
    const returned = later(4, { record: 'end', output: '/workspace' });
    const after = project(JOB, { trajectory: returned }).events;

    expect(after[0]).not.toBe(before[0]);
    expect(after[0]).toMatchObject({ kind: 'tool_use', output: ['/workspace'] });
    expect(after[1]).toBe(before[1]);
    expect(after[2]).toBe(before[2]);
  });

  it('returns the same rows when nothing of them changed', () => {
    const project = createDisplayJobAdapter();
    const before = project(JOB, { trajectory: running }).events;
    const printed = later(4, { text: 'step 1' });
    expect(attemptsOf(printed, JOB.id)).not.toBe(attemptsOf(running, JOB.id));
    expect(project(JOB, { trajectory: printed }).events).toBe(before);
    expect(project({ ...JOB }, { trajectory: printed }).events).toBe(before);
  });

  it('does not carry rows from one turn into another', () => {
    const project = createDisplayJobAdapter();
    const said = (job_id: string) => holding(attemptLog([text('Same text.')], { job_id }));
    const before = project(JOB, { trajectory: said(JOB.id) }).events;
    const other = project({ ...JOB, id: 'ajob_2' }, { trajectory: said('ajob_2') }).events;
    expect(other).toEqual(before);
    expect(other[0]).not.toBe(before[0]);
  });
});

describe('workspace pull request', () => {
  it('carries the newest pull request the conversation opened', () => {
    const none = toDisplayJob({ ...JOB, state: 'succeeded', workspace_pr_url: null }, {});
    expect(none.workspacePrUrl).toBeUndefined();

    const opened = toDisplayJob(
      { ...JOB, state: 'succeeded', workspace_pr_url: 'https://github.com/o/n/pull/4' },
      {},
    );
    expect(opened.workspacePrUrl).toBe('https://github.com/o/n/pull/4');
    // A pull request opened in an earlier turn is not this turn's.
    expect(opened.prUrl).toBeUndefined();
  });
});
