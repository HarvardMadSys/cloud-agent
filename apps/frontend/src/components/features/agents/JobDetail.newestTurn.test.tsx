// @vitest-environment jsdom
import { threadQueue } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import {
  getThreadQueue,
  submitThreadMessage,
  type ThreadMessageResultApi,
} from '@/lib/api/pendingMessages';

import { JobDetail } from './JobDetail';
import type { AgentJob } from './types';

function turn(no: number, overrides: Partial<AgentJob> = {}): AgentJob {
  return displayJob({
    id: `job-${no}`,
    turnNo: no,
    threadId: 'thread',
    title: 'Parser',
    prompt: 'Write the parser',
    ...overrides,
  });
}

const queue = (latest: number) =>
  threadQueue({
    thread_id: 'thread',
    latest_job_id: `job-${latest}`,
    latest_turn_no: latest,
    latest_job_state: 'succeeded',
  });

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.clearAllMocks();
  vi.mocked(getThreadQueue).mockReset();
  vi.mocked(submitThreadMessage).mockReset();
  window.history.replaceState(null, '', '/job-1');
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('puts a sent follow-up in the address in place of the turn it follows', async () => {
  vi.mocked(getThreadQueue).mockResolvedValue(queue(1));
  vi.mocked(submitThreadMessage).mockResolvedValue({
    pending: null,
    job: { id: 'job-2' } as NonNullable<ThreadMessageResultApi['job']>,
  });
  const push = vi.spyOn(window.history, 'pushState');
  const length = window.history.length;
  render(<JobDetail job={turn(1)} userId="alice" />);

  fireEvent.change(screen.getByLabelText('Add a follow-up'), {
    target: { value: 'Now handle empty input' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Send' }));

  // Back leaves the conversation rather than opening the turn before it.
  await waitFor(() => expect(window.location.pathname).toBe('/job-2'));
  expect(push).not.toHaveBeenCalled();
  expect(window.history.length).toBe(length);
});

it('moves to a newer turn a queue read reports, though no message of this page became it', async () => {
  // Started elsewhere: a goal's next round, or another tab.
  vi.mocked(getThreadQueue).mockResolvedValue(queue(2));
  const length = window.history.length;
  render(<JobDetail job={turn(1)} userId="alice" />);

  await waitFor(() => expect(window.location.pathname).toBe('/job-2'));
  expect(window.history.length).toBe(length);
});

it('stays on its turn when a queue read trails it', async () => {
  window.history.replaceState(null, '', '/job-2');
  vi.mocked(getThreadQueue).mockResolvedValue(queue(1));
  render(<JobDetail job={turn(2, { prompt: 'Now handle empty input' })} userId="alice" />);

  await waitFor(() => expect(getThreadQueue).toHaveBeenCalledWith('thread'));
  expect(window.location.pathname).toBe('/job-2');
});

it('draws a message sent into the newest turn once, in place, when the turn kept its stored copy', async () => {
  // A turn cancelled before it replied is also drawn from its stored copy, which holds the message
  // sent into it.
  vi.mocked(getThreadQueue).mockResolvedValue(queue(1));
  const job = turn(1, {
    state: 'cancelled',
    historyTurns: [],
    historyIncludesPrompt: true,
    threadMessages: [
      { id: 7, role: 'user', content: 'Write the parser', jobId: 'job-1' },
      {
        id: 8,
        role: 'user',
        content: 'Handle empty input too',
        jobId: 'job-1',
        midTurn: true,
      },
    ],
    events: [
      { kind: 'tool_use', tool: 'Bash', detail: 'ls', attemptNo: 1, sourceEventId: 4 },
      { kind: 'user_message', text: 'Handle empty input too', attemptNo: 1, sourceEventId: 5 },
    ],
  });
  render(<JobDetail job={job} userId="alice" />);

  await waitFor(() => expect(getThreadQueue).toHaveBeenCalledWith('thread'));
  expect(screen.getAllByText('Write the parser')).toHaveLength(1);
  expect(screen.getAllByText('Handle empty input too')).toHaveLength(1);
  // The one left is the log's row, among the turn's activity.
  const activity = screen.getByLabelText('Agent activity');
  expect(within(activity).getByText('Handle empty input too')).toBeInTheDocument();
  expect(document.querySelectorAll('[data-steer-badge]')).toHaveLength(1);
});

it("draws an automatic goal round as the platform's note, and its reply without the report", async () => {
  vi.mocked(getThreadQueue).mockResolvedValue(queue(2));
  window.history.replaceState(null, '', '/job-2');
  const job = turn(2, {
    prompt:
      '<goal_round kind="work" round="1">\nThis turn was started by the platform\n</goal_round>',
    goalTurn: { round: 1, reportParse: 'valid', reportOutcome: 'complete' },
    historyTurns: [],
    events: [
      {
        kind: 'message',
        text: 'Created hello.txt.\n\n```cloud-agent-goal-report\n{"version":1,"outcome":"complete","reason":"done"}\n```',
        attemptNo: 1,
        sourceEventId: 3,
      },
    ],
  });
  render(<JobDetail job={job} userId="alice" />);

  await waitFor(() => expect(getThreadQueue).toHaveBeenCalledWith('thread'));
  // Nobody wrote the round's prompt, so it is a collapsed note, not a message to copy or rewind to.
  const opening = document.querySelector<HTMLElement>('[data-block-key="job-2:prompt"]');
  expect(opening?.querySelector('details')).not.toBeNull();
  expect(within(opening!).getByText('Round 1 · automatic')).toBeInTheDocument();
  expect(within(opening!).queryByRole('button')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Edit & rewind' })).toBeNull();
  expect(screen.getByText('Created hello.txt.')).toBeInTheDocument();
  expect(screen.queryByText(/"outcome":"complete"/)).toBeNull();
});
