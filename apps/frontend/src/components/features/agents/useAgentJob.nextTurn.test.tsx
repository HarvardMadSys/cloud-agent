// @vitest-environment jsdom
import { liveTurn } from '@/test/turnReads';
import { act, cleanup, render, renderHook } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  getAgentJob,
  getAgentJobThread,
  listAllAgentThreadEvents,
  type AgentJobApi,
  type AgentThreadApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import { deferred } from '@/test/deferred';
import { setPageHidden } from '@/test/pageVisibility';
import { stored } from '@/test/storedEvents';

import type { AgentReadScope } from '@/lib/api/agentReadScope';
import { AgentReadProvider, useAgentReads } from './AgentReadProvider';
import {
  PUSH_BATCH_MS,
  PUSH_FALLBACK_POLL_MS,
  receiveJobChange,
  resetAgentPush,
  setAgentPushLive,
} from './agentPush';
import type { AgentEvent, AgentJob } from './types';
import { useAgentJob } from './useAgentJob';
import { threadFields } from '@/test/agentJobs';

const PREVIEW_CHARS = 20;
const PROMPT = 'Write the parser, and handle the empty input too';
const REPLY = 'The parser is written, and here is the table of what changed';

const ended: Partial<AgentJobApi> = { state: 'succeeded', conversation_state: 'idle' };
const first = liveTurn({ id: 'job-1', task_prompt: PROMPT, ...ended });
const second = liveTurn({
  id: 'job-2',
  turn_no: 2,
  task_prompt: 'Add a test',
  state: 'queued',
  conversation_state: 'queued',
  current_attempt_id: null,
});
const LOG: AgentThreadEventApi[] = [
  stored(1, 'tool_use', { id: 'call', name: 'commandExecution', input: 'ls' }),
  stored(2, 'message', { text: REPLY }),
];

/** A stored message as the conversation has it: a preview of its first characters. */
function preview(id: number, job_id: string, role: 'user' | 'assistant', text: string) {
  const cut = text.length > PREVIEW_CHARS;
  return {
    id,
    job_id,
    role,
    content: text.slice(0, PREVIEW_CHARS),
    content_truncated: cut,
    next_offset: cut ? PREVIEW_CHARS : null,
    created_at: null,
  };
}

function conversation(...jobs: AgentJobApi[]): AgentThreadApi {
  const messages = jobs.flatMap((job) => [
    preview(job.turn_no * 10, job.id, 'user', job.task_prompt),
    ...(job === first ? [preview(11, job.id, 'assistant', REPLY)] : []),
  ]);
  return { ...threadFields(first.thread_id), jobs, messages, current_job_id: jobs.at(-1)!.id };
}

const replies = (events: AgentEvent[] = []) =>
  events.flatMap((event) => (event.kind === 'message' ? [event.text] : []));

/** What the page draws of the conversation: each turn's prompt and replies, as it has them. */
function drawn(job: AgentJob) {
  const history = (job.historyTurns ?? []).map(({ jobId, messages, events }) => ({
    jobId,
    prompt: messages.find((message) => message.role === 'user')?.content,
    replies: replies(events),
  }));
  return [...history, { jobId: job.id, prompt: job.prompt, replies: replies(job.events) }];
}

const FINISHED = { jobId: 'job-1', prompt: PROMPT, replies: [REPLY] };
const STARTING = { jobId: 'job-2', prompt: 'Add a test', replies: [] };

beforeEach(() => {
  vi.resetAllMocks();
  resetAgentPush();
  vi.useFakeTimers();
  setAgentPushLive(true);
  vi.mocked(getAgentJob).mockImplementation(async (id) => (id === 'job-1' ? first : second));
  vi.mocked(getAgentJobThread).mockImplementation(async (id) =>
    id === 'job-1' ? conversation(first) : conversation(first, second),
  );
  vi.mocked(listAllAgentThreadEvents).mockResolvedValue(LOG);
});

afterEach(() => {
  cleanup();
  resetAgentPush();
  vi.useRealTimers();
});

/** Shows the finished turn, then asks for the next; `seen` has every state the page drew. */
async function followUp() {
  const seen: ReturnType<typeof drawn>[] = [];
  const hook = renderHook(
    ({ id }) => {
      const read = useAgentJob(id);
      if (read.job) seen.push(drawn(read.job));
      return read;
    },
    { initialProps: { id: 'job-1' } },
  );
  await act(async () => {});
  expect(seen.at(-1)).toEqual([FINISHED]);
  seen.length = 0;
  hook.rerender({ id: 'job-2' });
  await act(async () => {});
  return { seen, ...hook };
}

async function pushNextTurn(revision: number) {
  await act(async () => {
    receiveJobChange({ id: 'job-2', thread_id: first.thread_id, revision, state: 'queued' });
    await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
  });
}

it('draws the next turn once its conversation is read, not when its row is pushed', async () => {
  const thread = deferred<AgentThreadApi>();
  vi.mocked(getAgentJobThread).mockImplementation(async (id) =>
    id === 'job-1' ? conversation(first) : thread.promise,
  );
  const { seen } = await followUp();
  const reads = vi.mocked(getAgentJob).mock.calls.length;
  await pushNextTurn(2);
  expect(vi.mocked(getAgentJob).mock.calls.length).toBe(reads + 1);
  expect(seen.at(-1)).toEqual([FINISHED]);

  await act(async () => thread.resolve(conversation(first, second)));
  expect(seen.at(-1)).toEqual([FINISHED, STARTING]);
  // No state in between had the finished turn twice, or without its reply.
  expect(new Set(seen.map((state) => JSON.stringify(state)))).toEqual(
    new Set([[FINISHED], [FINISHED, STARTING]].map((state) => JSON.stringify(state))),
  );
});

it('keeps the finished turn whole while the next turn’s events are read', async () => {
  const added = deferred<AgentThreadEventApi[]>();
  vi.mocked(listAllAgentThreadEvents).mockImplementation(async (id) =>
    id === 'job-1' ? LOG : added.promise,
  );
  const { result, seen } = await followUp();
  expect(result.current.loading).toBe(true);
  expect(seen.at(-1)).toEqual([FINISHED, STARTING]);

  await act(async () => added.resolve([]));
  expect(result.current.loading).toBe(false);
  for (const state of seen) expect(state[0]).toEqual(FINISHED);
});

it('reads the next turn again when it is pushed after its read failed', async () => {
  vi.mocked(getAgentJobThread)
    .mockResolvedValueOnce(conversation(first))
    .mockRejectedValueOnce(new Error('refused'));
  const { result, seen } = await followUp();
  expect(result.current.job?.id).toBe('job-1');
  expect(result.current.error).not.toBeNull();

  await pushNextTurn(2);
  expect(seen.at(-1)).toEqual([FINISHED, STARTING]);
  expect(result.current.error).toBeNull();
});

describe('a conversation opened again', () => {
  let seen: ReturnType<typeof drawn>[];
  let move: (id: string) => void;

  let reads: AgentReadScope;

  function Shell() {
    reads = useAgentReads();
    return null;
  }
  function Page({ opened }: { opened: string }) {
    const [id, setId] = useState(opened);
    move = setId;
    const { job } = useAgentJob(id, { keepShown: true, onNewerTurn: setId });
    if (job) seen.push(drawn(job));
    return null;
  }
  function openShell() {
    const shell = (opened: string | null) => (
      <AgentReadProvider userId="alice">
        <Shell />
        {opened ? <Page opened={opened} /> : null}
      </AgentReadProvider>
    );
    const view = render(shell(null));
    return (opened: string | null) => {
      seen = [];
      return act(async () => view.rerender(shell(opened)));
    };
  }

  it('draws every turn whole before anything has answered', async () => {
    const show = openShell();
    await show('job-1');
    await act(async () => move('job-2'));
    expect(seen.at(-1)).toEqual([FINISHED, STARTING]);
    await show(null);

    const unanswered = () => new Promise<never>(() => undefined);
    for (const read of [getAgentJob, getAgentJobThread, listAllAgentThreadEvents])
      vi.mocked(read).mockImplementation(unanswered);
    await show('job-2');
    expect(seen.length).toBeGreaterThan(0);
    for (const state of seen) expect(state).toEqual([FINISHED, STARTING]);
  });

  it('goes on in one step to a turn that started meanwhile', async () => {
    vi.mocked(getAgentJobThread).mockImplementation(async () => conversation(first));
    const show = openShell();
    await show('job-1');
    await show(null);

    vi.mocked(getAgentJobThread).mockImplementation(async () => conversation(first, second));
    const added = deferred<AgentThreadEventApi[]>();
    vi.mocked(listAllAgentThreadEvents).mockReturnValue(added.promise);
    await show('job-1');
    expect(seen[0]).toEqual([FINISHED]);
    expect(seen.at(-1)).toEqual([FINISHED, STARTING]);
    await act(async () => added.resolve([]));
    expect(new Set(seen.map((state) => JSON.stringify(state)))).toEqual(
      new Set([[FINISHED], [FINISHED, STARTING]].map((state) => JSON.stringify(state))),
    );
  });

  it('shows what it had when it is opened at a turn that started meanwhile', async () => {
    vi.mocked(getAgentJobThread).mockImplementation(async () => conversation(first));
    const show = openShell();
    await show('job-1');
    await show(null);

    const thread = deferred<AgentThreadApi>();
    vi.mocked(getAgentJobThread).mockReturnValue(thread.promise);
    const added = deferred<AgentThreadEventApi[]>();
    vi.mocked(listAllAgentThreadEvents).mockClear().mockReturnValue(added.promise);
    // Its row in the sidebar says so on the click.
    reads.shownTasks.addTurn(first.thread_id, 'job-2');
    await show('job-2');
    expect(seen.length).toBeGreaterThan(0);
    for (const state of seen) expect(state).toEqual([FINISHED]);

    await act(async () => thread.resolve(conversation(first, second)));
    expect(seen.at(-1)).toEqual([FINISHED, STARTING]);
    await act(async () => added.resolve([]));
    // Only what was added since is read, and no state in between had anything else.
    const asked = vi.mocked(listAllAgentThreadEvents).mock.calls;
    expect(asked.map(([id, options]) => [id, options?.after])).toEqual([['job-2', 2]]);
    expect(new Set(seen.map((state) => JSON.stringify(state)))).toEqual(
      new Set([[FINISHED], [FINISHED, STARTING]].map((state) => JSON.stringify(state))),
    );
  });

  it('shows the turn it was left at when an earlier one is opened, and stays there', async () => {
    const show = openShell();
    await show('job-1');
    await act(async () => move('job-2'));
    await show(null);

    vi.mocked(getAgentJobThread).mockImplementation(async () => conversation(first, second));
    await show('job-1');
    expect(seen.length).toBeGreaterThan(0);
    for (const state of seen) expect(state).toEqual([FINISHED, STARTING]);
  });
});

it('reads a waiting turn again each time the page is shown, and not while it is hidden', async () => {
  renderHook(() => useAgentJob('job-2'));
  await act(async () => {});
  const reads = vi.mocked(getAgentJob).mock.calls.length;
  try {
    setPageHidden(true);
    await act(async () => vi.advanceTimersByTimeAsync(PUSH_FALLBACK_POLL_MS * 3));
    expect(getAgentJob).toHaveBeenCalledTimes(reads);
    await act(async () => setPageHidden(false));
    expect(getAgentJob).toHaveBeenCalledTimes(reads + 1);
    setPageHidden(true);
    await act(async () => setPageHidden(false));
    expect(getAgentJob).toHaveBeenCalledTimes(reads + 2);
  } finally {
    setPageHidden(false);
  }
});
