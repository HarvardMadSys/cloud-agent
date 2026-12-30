// @vitest-environment jsdom
import {
  answerWith,
  asked,
  endedTurn,
  forgetAsked,
  hold,
  lastStream,
  logOf,
  refusal,
  resetServer,
  runningTurn,
  serve,
  server,
  settle,
  tell,
  textFrame,
  textsOf,
  unanswered,
  waitingTurn,
} from '@/test/turnReads';
import { act, cleanup, render } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentJobGitMetadata } from '@/lib/api/agents';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { gitStatus } from '@/test/workspace';
import { AgentReadProvider, useAgentReads } from '@/components/features/agents/AgentReadProvider';
import {
  PUSH_BATCH_MS,
  receiveThreadChange,
  resetAgentPush,
} from '@/components/features/agents/agentPush';
import { STREAM_BATCH_MS } from '@/components/features/agents/useTrajectoryLog';
import {
  openTask,
  QUICK_MOVE_REST_MS,
  resetTaskOpenings,
} from '@/components/features/agents/taskOpening';
import { STEPS_WAIT_MS, useAgentJob } from './useAgentJob';
import {
  shownChangeCount,
  type ShownChangeCount,
} from '@/components/features/agents/workspace/changeCount';

// A task that is left and opened again: what its page shows before any answer, what it reads then,
// and when the copy kept of it is dropped.

const ended = endedTurn(1);
const running = runningTurn(1);
const THREAD = ended.thread_id;

let page: ReturnType<typeof useAgentJob>;
let reads: AgentReadScope;
/** Every state that was drawn since the page opened, one after another. */
let drawn: string[];
/** The changed files that every render of the task has counted. */
let counts: ShownChangeCount[];

function Shell() {
  reads = useAgentReads();
  return null;
}

function Page({ opened, keepShown }: { opened: string; keepShown: boolean }) {
  const [id, setId] = useState(opened);
  page = useAgentJob(id, { keepShown, onNewerTurn: setId });
  const { job, trajectory } = page;
  if (job) counts.push(shownChangeCount(job));
  const now = job ? `${job.id}: ${textsOf(trajectory).join(', ')}` : 'nothing';
  if (now !== drawn.at(-1)) drawn.push(now);
  return null;
}

function openShell({ keepShown = true } = {}) {
  const shell = (opened: string | null, userId = 'alice') => (
    <AgentReadProvider userId={userId}>
      <Shell />
      {opened ? <Page key={opened} opened={opened} keepShown={keepShown} /> : null}
    </AgentReadProvider>
  );
  const view = render(shell(null));
  const show = async (opened: string | null, userId?: string) => {
    drawn = [];
    counts = [];
    act(() => view.rerender(shell(opened, userId)));
    await settle();
  };
  return {
    open: (jobId = ended.id, userId?: string) => show(jobId, userId),
    leave: () => show(null),
  };
}

function answerNothing(): void {
  for (const part of ['row', 'thread', 'steps'] as const) answerWith(part, unanswered);
}

function answerAsUsual(): void {
  for (const part of ['row', 'thread', 'steps'] as const) answerWith(part);
}

/** Opens the task once, reads it whole, and leaves it. */
async function visited(job = ended, options?: { keepShown: boolean }) {
  serve([job], [logOf(job, ['One', 'Two'])]);
  const shell = openShell(options);
  await shell.open();
  expect(drawn).toEqual(['nothing', 'job-1: One, Two']);
  await shell.leave();
  forgetAsked();
  return shell;
}

beforeEach(() => {
  resetServer();
  vi.mocked(getAgentJobGitMetadata)
    .mockReset()
    .mockResolvedValue(gitStatus({ available: false }));
  vi.useFakeTimers();
});
afterEach(() => {
  cleanup();
  resetAgentPush();
  resetTaskOpenings();
  vi.useRealTimers();
});

describe('a task opened again', () => {
  it('shows from the first render, and stays with nothing answered', async () => {
    const shell = await visited();
    answerNothing();
    await shell.open();
    expect(drawn).toEqual(['job-1: One, Two']);
    expect(page.loading).toBe(true);
    // Left again before an answer, the kept copy is as good as it was.
    await shell.leave();
    await shell.open();
    expect(drawn).toEqual(['job-1: One, Two']);
  });

  it('reads only what came after what it holds, and changes in one step', async () => {
    const shell = await visited();
    server.attempts = [
      logOf(ended, ['One', 'Two']),
      logOf(endedTurn(1, { current_attempt_id: 2 }), ['Three']),
      logOf(endedTurn(1, { current_attempt_id: 3 }), ['Four']),
    ];
    server.jobs = [endedTurn(1, { current_attempt_id: 3 })];
    server.pageSize = 1;
    const steps = [hold('steps'), hold('steps'), hold('steps')];
    await shell.open();
    await steps[0].release();
    await steps[1].release();
    await settle(STEPS_WAIT_MS);
    expect(drawn).toEqual(['job-1: One, Two']);
    await steps[2].release();
    expect(drawn).toEqual(['job-1: One, Two', 'job-1: One, Two, Three, Four']);
    expect(page.loading).toBe(false);
    expect(asked('row')).toEqual(['job-1']);
    expect(asked('thread')).toEqual(['job-1 after=1']);
    expect(asked('steps')).toHaveLength(3);
  });

  it('has the changes its workspace had, until they are read again', async () => {
    const changes = [{ code: 'M', path: 'src/app.ts' }];
    vi.mocked(getAgentJobGitMetadata).mockResolvedValueOnce(gitStatus({ changes }));
    const shell = await visited();
    expect(page.job?.diffFiles).toEqual(['src/app.ts']);
    answerNothing();
    vi.mocked(getAgentJobGitMetadata).mockReturnValue(new Promise(() => undefined));
    await shell.open();
    expect(page.job?.diffFiles).toEqual(['src/app.ts']);
  });

  it('keeps a newer copy that was read while its page had only the older one', async () => {
    const shell = await visited();
    answerNothing();
    await shell.open();
    const older = reads.shownTasks.get(ended.id)!;
    const trajectory = new Map([[ended.id, [logOf(ended, ['One', 'Two', 'Three'])]]]);
    reads.shownTasks.keepAhead({ ...older, trajectory });
    await shell.leave();
    await shell.open();
    expect(drawn).toEqual(['job-1: One, Two, Three']);
  });

  it('is read again only once the reader stays, when clicking quickly through the list', async () => {
    const shell = await visited();
    const passBy = async () => {
      openTask({ jobId: 'another', title: 'Another' });
      openTask({ jobId: ended.id, title: 'Task', shown: true });
      vi.mocked(getAgentJobGitMetadata).mockClear();
      await shell.open();
      expect(drawn).toEqual(['job-1: One, Two']);
      await settle(QUICK_MOVE_REST_MS - 1);
      expect(server.requests).toEqual([]);
      expect(getAgentJobGitMetadata).not.toHaveBeenCalled();
    };
    await passBy();
    await shell.leave();
    await settle(QUICK_MOVE_REST_MS);
    expect(server.requests).toEqual([]);

    await passBy();
    server.attempts = [logOf(ended, ['One', 'Two', 'Three'])];
    await settle(1);
    expect(server.requests).toHaveLength(3);
    expect(getAgentJobGitMetadata).toHaveBeenCalled();
    expect(drawn.at(-1)).toBe('job-1: One, Two, Three');
  });

  it('is not kept by a page that does not ask for it', async () => {
    const shell = await visited(ended, { keepShown: false });
    answerNothing();
    await shell.open();
    expect(drawn).toEqual(['nothing']);
  });

  it('is kept for its own account alone', async () => {
    const shell = await visited();
    answerNothing();
    await shell.open(ended.id, 'bob');
    expect(drawn).toEqual(['nothing']);
    await shell.leave();
    // Back in the first account, which signed out meanwhile.
    await shell.open(ended.id, 'alice');
    expect(drawn).toEqual(['nothing']);
  });
});

describe('a running task opened again', () => {
  it('has what was streamed, not drawn yet or not, and goes on after what it reads', async () => {
    serve([running], [logOf(running, ['One'])]);
    const shell = openShell();
    await shell.open();
    await tell(textFrame(1, 2, 'Two'));
    await settle(STREAM_BATCH_MS);
    await tell(textFrame(1, 3, 'Three'));
    await shell.leave();
    expect(lastStream().isOpen()).toBe(false);

    server.attempts = [logOf(running, ['One', 'Two', 'Three', 'While away'])];
    const steps = hold('steps');
    await shell.open();
    expect(drawn).toEqual(['job-1: One, Two']);
    await steps.release();
    expect(drawn).toEqual(['job-1: One, Two', 'job-1: One, Two, Three, While away']);
    expect(asked('stream')).toEqual(['job-1 after=1.1', 'job-1 after=1.4']);
    // Sent again by a stream that starts a little earlier.
    await tell(textFrame(1, 4, 'While away'));
    await settle(STREAM_BATCH_MS);
    expect(drawn).toHaveLength(2);
  });

  it('opens no stream until the kept copy has been read again', async () => {
    const shell = await visited(running);
    answerNothing();
    await shell.open();
    await settle(10_000);
    expect(drawn).toEqual(['job-1: One, Two']);
    expect(asked('stream')).toEqual([]);
  });

  it('counts no changes when it has ended since, until its workspace is read again', async () => {
    // Left before it had a workspace.
    const shell = await visited(running);
    vi.mocked(getAgentJobGitMetadata).mockReturnValue(new Promise(() => undefined));
    serve([ended], [logOf(ended, ['One', 'Two'])]);
    await shell.open();
    expect(page.job?.state).toBe('needs_review');
    expect([...new Set(counts)]).toEqual(['jobPage.changesNotCounted', 'jobPage.countingChanges']);
  });
});

describe('a conversation opened again', () => {
  const next = waitingTurn(2);
  const LOGS = [logOf(ended, ['One', 'Two'])];

  it('has every turn that its page had, before anything has answered', async () => {
    serve([ended, next], LOGS);
    const shell = openShell();
    await shell.open('job-2');
    await shell.leave();
    answerNothing();
    await shell.open('job-2');
    expect(drawn).toEqual(['job-2: One, Two']);
    expect(page.job?.historyTurns?.map(({ jobId }) => jobId)).toEqual(['job-1']);
    // Opened at an earlier turn, it stays at the one it was left at.
    await shell.leave();
    answerAsUsual();
    await shell.open('job-1');
    expect(drawn).toEqual(['job-2: One, Two']);
  });

  it('goes on in one step to a turn that started meanwhile', async () => {
    const shell = await visited();
    serve([ended, next], LOGS);
    await shell.open();
    expect(drawn).toEqual(['job-1: One, Two', 'job-2: One, Two']);
    expect(page.job?.historyTurns?.map(({ jobId }) => jobId)).toEqual(['job-1']);
  });

  it('shows what it had when it is opened at a turn that started meanwhile', async () => {
    const shell = await visited();
    const third = runningTurn(3);
    serve([ended, endedTurn(2), third], [...LOGS, logOf(endedTurn(2), ['Between'])]);
    const thread = hold('thread');
    // Its row in the sidebar says so on the click.
    reads.shownTasks.addTurn(THREAD, 'job-3');
    await shell.open('job-3');
    await settle(STEPS_WAIT_MS);
    expect(drawn).toEqual(['job-1: One, Two']);
    await thread.release();
    expect(drawn).toEqual(['job-1: One, Two', 'job-3: One, Two, Between']);
    expect(asked('row')).toEqual(['job-3']);
  });
});

describe('a kept task', () => {
  it.each([404, 403])(
    'leaves the page when the server answers %s, and is dropped',
    async (status) => {
      const shell = await visited();
      for (const part of ['row', 'thread', 'steps'] as const) answerWith(part, refusal(status));
      await shell.open();
      expect(drawn).toEqual(['job-1: One, Two', 'nothing']);
      expect(page.error === null).toBe(status === 404);
      await shell.leave();
      answerNothing();
      await shell.open();
      expect(drawn).toEqual(['nothing']);
    },
  );

  it.each([500, 503])('stays when the server answers %s', async (status) => {
    const shell = await visited();
    answerWith('row', refusal(status, { json: status === 500 }));
    await shell.open();
    expect(drawn).toEqual(['job-1: One, Two']);
    // While the edge answers in the server’s place, the page goes on loading.
    expect(page.loading).toBe(status === 503);
    expect(page.error === null).toBe(status === 503);
    await shell.leave();
    answerNothing();
    await shell.open();
    expect(drawn).toEqual(['job-1: One, Two']);
  });

  it('is dropped when the conversation is deleted here', async () => {
    const shell = await visited();
    act(() => announceAgentSessionsChanged({ threadIds: [THREAD], deleted: true }));
    answerNothing();
    await shell.open();
    expect(drawn).toEqual(['nothing']);
  });

  it('is not kept when it was deleted elsewhere while its page was open', async () => {
    serve([ended], LOG);
    const shell = openShell();
    await shell.open();
    answerNothing();
    act(() => receiveThreadChange({ id: THREAD, deleted: true }));
    await settle(PUSH_BATCH_MS);
    await shell.leave();
    await shell.open();
    expect(drawn).toEqual(['nothing']);
  });

  it('is not kept when it was archived while its page was open and had not read that', async () => {
    serve([ended], LOG);
    const shell = openShell();
    await shell.open();
    answerNothing();
    act(() => announceAgentSessionsChanged({ threadIds: [THREAD], archived: true }));
    await shell.leave();
    await shell.open();
    expect(drawn).toEqual(['nothing']);
  });

  it('shows the title it was given since', async () => {
    const shell = await visited();
    act(() => announceAgentSessionsChanged({ threadIds: [THREAD], title: 'Renamed' }));
    answerNothing();
    await shell.open();
    expect(page.job?.title).toBe('Renamed');
  });
});

const LOG = [logOf(ended, ['One'])];
