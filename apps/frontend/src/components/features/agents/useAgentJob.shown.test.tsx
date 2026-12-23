// @vitest-environment jsdom
import { liveTurn } from '@/test/turnReads';
import { event, stayOpen } from '@/test/agentStreamTestHelpers';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getAgentJob,
  getAgentJobGitMetadata,
  getAgentJobThread,
  listAllAgentThreadEvents,
  streamAgentJob,
  type AgentJobApi,
  type AgentThreadApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { APIError } from '@/lib/utils/errors';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import { AgentReadProvider, useAgentReads } from './AgentReadProvider';
import { PUSH_BATCH_MS, receiveThreadChange, resetAgentPush } from './agentPush';
import { openTask, QUICK_MOVE_REST_MS, resetTaskOpenings } from './taskOpening';
import { useAgentJob } from './useAgentJob';
import { shownChangeCount, type ShownChangeCount } from './workspace/changeCount';

// A task that is left and opened again: what its page shows before any answer, what it reads then,
// and when the copy kept of it is dropped.

const running = liveTurn();
const ended = liveTurn({ state: 'succeeded', conversation_state: 'idle' });
const said = (id: number, text: string) => event(id, 'message', { text });

const server = { job: ended, events: [] as AgentThreadEventApi[] };
const unanswered = () => new Promise<never>(() => undefined);

function answerWith(job: AgentJobApi, events: AgentThreadEventApi[]) {
  Object.assign(server, { job, events });
  vi.mocked(getAgentJob).mockImplementation(async () => server.job);
  vi.mocked(getAgentJobThread).mockImplementation(async () => {
    const { thread_id } = server.job;
    const page = { thread_id, jobs: [server.job], messages: [], sync_cursor: 'as-of-now' };
    return page as unknown as AgentThreadApi;
  });
  vi.mocked(listAllAgentThreadEvents).mockImplementation(async (_jobId, options) =>
    server.events.filter(({ id }) => id > (options?.after ?? 0)),
  );
}
function answerNothing() {
  for (const read of [getAgentJob, getAgentJobThread, listAllAgentThreadEvents])
    vi.mocked(read).mockReset().mockImplementation(unanswered);
}
function refuseWith(status: number) {
  const refusal = async () => Promise.reject(new APIError('refused', 'Refused', status));
  vi.mocked(getAgentJob).mockImplementation(refusal);
  vi.mocked(getAgentJobThread).mockImplementation(refusal);
}

let page: ReturnType<typeof useAgentJob>;
let reads: AgentReadScope;
/** What every render of the page has shown. */
let drawn: string[][];
/** The changed files that every render of the task has counted. */
let counts: ShownChangeCount[];

function Page({ keepShown }: { keepShown: boolean }) {
  page = useAgentJob(running.id, { keepShown });
  if (page.job) counts.push(shownChangeCount(page.job));
  reads = useAgentReads();
  drawn.push(page.job ? page.events.map(({ payload }) => String(payload?.text)) : ['nothing']);
  return null;
}

function openShell({ keepShown = true } = {}) {
  const shell = (open: boolean, userId = 'alice') => (
    <AgentReadProvider userId={userId}>
      {open ? <Page keepShown={keepShown} /> : null}
    </AgentReadProvider>
  );
  const view = render(shell(false));
  const show = (open: boolean, userId?: string) => {
    drawn = [];
    counts = [];
    return act(async () => view.rerender(shell(open, userId)));
  };
  return { open: (userId?: string) => show(true, userId), leave: () => show(false) };
}

/** Opens the task once, reads it whole, and leaves it. */
async function visited(job: AgentJobApi, options?: { keepShown: boolean }) {
  answerWith(job, [said(1, 'First'), said(2, 'Second')]);
  const shell = openShell(options);
  await shell.open();
  expect(drawn[0]).toEqual(['nothing']);
  expect(drawn.at(-1)).toEqual(['First', 'Second']);
  await shell.leave();
  return shell;
}

beforeEach(() => {
  vi.mocked(streamAgentJob).mockReset().mockImplementation(stayOpen);
  answerNothing();
});
afterEach(() => {
  cleanup();
  vi.mocked(getAgentJobGitMetadata).mockReset();
  resetAgentPush();
  resetTaskOpenings();
  vi.useRealTimers();
});

describe('a task opened again', () => {
  it('shows from the first render, and stays with nothing answered', async () => {
    const shell = await visited(ended);
    answerNothing();
    await shell.open();
    for (const lines of drawn) expect(lines).toEqual(['First', 'Second']);
    expect(page.loading).toBe(true);
    // Left again before an answer, the kept copy is as good as it was.
    await shell.leave();
    await shell.open();
    expect(drawn[0]).toEqual(['First', 'Second']);
  });

  it('has the changes its workspace had, until they are read again', async () => {
    const changes = [{ code: 'M', path: 'src/app.ts' }];
    vi.mocked(getAgentJobGitMetadata).mockResolvedValueOnce({
      available: true,
      revision: 'r1',
      branch: 'main',
      changes,
      change_count: 1,
    } as never);
    const shell = await visited(ended);
    expect(page.job?.diffFiles).toEqual(['src/app.ts']);
    answerNothing();
    vi.mocked(getAgentJobGitMetadata).mockImplementationOnce(unanswered);
    await shell.open();
    expect(page.job?.diffFiles).toEqual(['src/app.ts']);
  });

  it('keeps a newer copy read while its page had only the older one', async () => {
    const shell = await visited(ended);
    answerNothing();
    await shell.open();
    const older = reads.shownTasks.get(ended.id)!;
    reads.shownTasks.keepAhead({ ...older, events: [...older.events, said(3, 'Third')], after: 3 });
    await shell.leave();
    await shell.open();
    expect(drawn[0]).toEqual(['First', 'Second', 'Third']);
  });

  it('is read again only once the reader stays, when clicking quickly through the list', async () => {
    const shell = await visited(ended);
    vi.useFakeTimers();
    const counted = [getAgentJob, getAgentJobThread, getAgentJobGitMetadata];
    const passBy = async () => {
      openTask({ jobId: 'another', title: 'Another' });
      openTask({ jobId: ended.id, title: 'Task', shown: true });
      for (const read of counted) vi.mocked(read).mockClear();
      await shell.open();
      expect(drawn[0]).toEqual(['First', 'Second']);
      await act(async () => vi.advanceTimersByTime(QUICK_MOVE_REST_MS - 1));
      for (const read of counted) expect(read).not.toHaveBeenCalled();
    };
    await passBy();
    await shell.leave();
    await act(async () => vi.advanceTimersByTime(QUICK_MOVE_REST_MS));
    for (const read of counted) expect(read).not.toHaveBeenCalled();

    await passBy();
    server.events = [...server.events, said(3, 'Third')];
    await act(async () => vi.advanceTimersByTimeAsync(1));
    for (const read of counted) expect(read).toHaveBeenCalled();
    expect(drawn.at(-1)).toEqual(['First', 'Second', 'Third']);
  });

  it('reads only what came after what it holds', async () => {
    const shell = await visited(ended);
    server.events = [...server.events, said(3, 'Third')];
    vi.mocked(getAgentJobThread).mockClear();
    vi.mocked(listAllAgentThreadEvents).mockClear();
    await shell.open();
    expect(getAgentJobThread).toHaveBeenCalledExactlyOnceWith(running.id, { after: 'as-of-now' });
    expect(listAllAgentThreadEvents).toHaveBeenCalledOnce();
    expect(vi.mocked(listAllAgentThreadEvents).mock.calls[0][1]?.after).toBe(2);
    expect(drawn.at(-1)).toEqual(['First', 'Second', 'Third']);
    expect(page.loading).toBe(false);
  });

  it('keeps nothing for a page that does not ask for it', async () => {
    const shell = await visited(ended, { keepShown: false });
    answerNothing();
    await shell.open();
    expect(drawn.at(-1)).toEqual(['nothing']);
  });

  it('is kept for its own account alone', async () => {
    const shell = await visited(ended);
    answerNothing();
    await shell.open('bob');
    expect(drawn.at(-1)).toEqual(['nothing']);
    await shell.leave();
    // Back in the first account, which signed out meanwhile.
    await shell.open('alice');
    expect(drawn.at(-1)).toEqual(['nothing']);
  });
});

describe('a running task opened again', () => {
  const lastStream = () => vi.mocked(streamAgentJob).mock.lastCall![1];

  it('goes on streaming after the last event it has, frames not yet drawn included', async () => {
    answerWith(running, [said(1, 'First')]);
    const shell = openShell();
    await shell.open();
    expect(lastStream().lastEventId).toBe(1);
    // It arrives, and the page is left before the frame's window has committed it.
    await act(async () => lastStream().onEvent(said(2, 'Second')));
    await shell.leave();

    server.events = [said(1, 'First'), said(2, 'Second'), said(3, 'While away')];
    vi.mocked(streamAgentJob).mockClear();
    await shell.open();
    expect(streamAgentJob).toHaveBeenCalledOnce();
    expect(lastStream().lastEventId).toBe(3);
    // Sent again by a stream that starts a little earlier.
    await act(async () => lastStream().onEvent(said(3, 'While away')));
    expect(drawn.at(-1)).toEqual(['First', 'Second', 'While away']);
  });

  it('counts no changes when it has ended since, until its workspace is read again', async () => {
    // Left before it had a workspace.
    const shell = await visited(running);
    vi.mocked(getAgentJobGitMetadata).mockImplementation(unanswered);
    server.job = ended;
    await shell.open();
    expect(page.job?.state).toBe('needs_review');
    expect([...new Set(counts)]).toEqual(['jobPage.changesNotCounted', 'jobPage.countingChanges']);
  });

  it('opens no stream until the kept copy has been read again', async () => {
    const shell = await visited(running);
    vi.mocked(streamAgentJob).mockClear();
    answerNothing();
    await shell.open();
    expect(drawn.at(-1)).toEqual(['First', 'Second']);
    expect(streamAgentJob).not.toHaveBeenCalled();
  });
});

describe('a kept task', () => {
  it.each([404, 403])(
    'leaves the page when the server answers %s, and is dropped',
    async (status) => {
      const shell = await visited(ended);
      refuseWith(status);
      await shell.open();
      expect(drawn[0]).toEqual(['First', 'Second']);
      expect(page.job).toBeNull();
      expect(page.error === null).toBe(status === 404);
      await shell.leave();
      answerNothing();
      await shell.open();
      expect(drawn[0]).toEqual(['nothing']);
    },
  );

  it('stays when the server could not be asked', async () => {
    const shell = await visited(ended);
    vi.mocked(getAgentJob).mockRejectedValue(new APIError('down', 'Down', 500));
    await shell.open();
    expect(drawn.at(-1)).toEqual(['First', 'Second']);
    expect(page.error).not.toBeNull();
    await shell.leave();
    answerNothing();
    await shell.open();
    expect(drawn[0]).toEqual(['First', 'Second']);
  });

  it('is dropped when the conversation is deleted here', async () => {
    const shell = await visited(ended);
    act(() => announceAgentSessionsChanged({ threadIds: [ended.thread_id], deleted: true }));
    answerNothing();
    await shell.open();
    expect(drawn[0]).toEqual(['nothing']);
  });

  it('is not kept when it was deleted elsewhere while its page was open', async () => {
    answerWith(ended, [said(1, 'First')]);
    const shell = openShell();
    await shell.open();
    vi.useFakeTimers();
    answerNothing();
    await act(async () => {
      receiveThreadChange({ id: ended.thread_id, deleted: true });
      vi.advanceTimersByTime(PUSH_BATCH_MS);
    });
    vi.useRealTimers();
    await shell.leave();
    await shell.open();
    expect(drawn[0]).toEqual(['nothing']);
  });

  it('is not kept when it was archived while its page was open and had not read that', async () => {
    answerWith(ended, [said(1, 'First')]);
    const shell = openShell();
    await shell.open();
    answerNothing();
    await act(async () =>
      announceAgentSessionsChanged({ threadIds: [ended.thread_id], archived: true }),
    );
    await shell.leave();
    await shell.open();
    expect(drawn[0]).toEqual(['nothing']);
  });

  it('shows the title it was given since', async () => {
    const shell = await visited(ended);
    act(() => announceAgentSessionsChanged({ threadIds: [ended.thread_id], title: 'Renamed' }));
    answerNothing();
    await shell.open();
    expect(page.job?.title).toBe('Renamed');
  });
});
