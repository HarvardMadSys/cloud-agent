// @vitest-environment jsdom
import { threadQueue } from '@/test/jobDetailPage';
import { jobRow } from '@/test/agentJobs';
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobApi, AgentJobEventApi, AgentThreadApi } from '@/lib/api/agents';
import { getThreadQueue } from '@/lib/api/pendingMessages';

import { toDisplayJob } from './adapt/jobAdapter';
import { JobDetail } from './JobDetail';

// Issue #1913: Chat showed a goal round's prompt as its owner's message, and the round's report.

const PROMPT =
  '<goal_round kind="work" round="1">\nThis turn was started by the platform because the ' +
  'conversation has an active goal.\n</goal_round>';
const REPLY = 'hello.txt is in place.';
const FENCE = '```cloud-agent-goal-report\n';
const REPORT = `${FENCE}{"version":1,"outcome":"complete","reason":"It says hello.","evidence":["cat hello.txt: hello"]}\n\`\`\``;

const ROUND = jobRow({
  id: 'ajob_2',
  thread_id: 'athr_1',
  turn_no: 2,
  task_prompt: PROMPT,
  title: 'Make a file',
  turn_source: 'goal',
  goal_round: 1,
});
const RUNNING: AgentJobApi = { ...ROUND, state: 'running', conversation_state: 'running' };
const FINISHED: AgentJobApi = {
  ...ROUND,
  state: 'succeeded',
  conversation_state: 'idle',
  goal_report_parse: 'valid',
  goal_report_outcome: 'complete',
  goal_report_detail: 'It says hello.',
};

const FIRST = jobRow({
  id: 'ajob_1',
  thread_id: 'athr_1',
  turn_no: 1,
  task_prompt: 'Look around',
  title: 'Make a file',
  state: 'succeeded',
  conversation_state: 'idle',
});

function row(id: number, event_type: string, payload: Record<string, unknown>): AgentJobEventApi {
  return { id, attempt_id: 1, seq: id, event_type, payload, created_at: null };
}
const piece = (id: number, delta: string) =>
  row(id, 'raw', { protocol: 'reply-preview', preview_id: 'reply', delta });

function thread(job: AgentJobApi, replies: string[] = []): AgentThreadApi {
  const contents = [PROMPT, ...replies];
  return {
    thread_id: 'athr_1',
    repo: job.repo,
    title: job.title,
    created_at: null,
    updated_at: null,
    archived_at: null,
    current_job_id: job.id,
    jobs: [FIRST, job],
    messages: contents.map((content, index) => ({
      id: 10 + index,
      role: index === 0 ? 'user' : 'assistant',
      content,
      job_id: job.id,
      created_at: null,
    })),
  } as AgentThreadApi;
}

function shown(job: AgentJobApi, events: AgentJobEventApi[], replies?: string[]) {
  const stored = events.map((event) => ({ ...event, job_id: job.id, turn_no: job.turn_no }));
  return (
    <JobDetail
      job={toDisplayJob(job, { events, thread: thread(job, replies), threadEvents: stored })}
      userId="alice"
    />
  );
}

const turn = () => screen.getByRole('region', { name: 'Run 2' });

function expectNote() {
  const note = within(turn()).getByText('Goal round 1 · automatic').closest('details');
  expect(note).not.toHaveAttribute('open');
  // The prompt is still there to read, inside the note alone.
  const prompt = within(turn()).getByText(/This turn was started by the platform/);
  expect(prompt.closest('details')).toBe(note);
  expect(within(turn()).queryByRole('button', { name: 'Edit & rewind' })).not.toBeInTheDocument();
}

/** The turn's text outside its note. */
function chat(): string {
  const copy = turn().cloneNode(true) as HTMLElement;
  copy.querySelectorAll('details').forEach((details) => details.remove());
  return copy.textContent ?? '';
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.clearAllMocks();
  vi.mocked(getThreadQueue).mockResolvedValue(
    threadQueue({ thread_id: 'athr_1', latest_job_id: 'ajob_2', latest_turn_no: 2 }),
  );
  window.history.replaceState(null, '', '/ajob_2');
});

afterEach(cleanup);

describe('a goal round in Chat', () => {
  it('opens with a note, and its reply arrives without a trace of the report', async () => {
    const events = [row(1, 'lifecycle', { phase: 'turn_started' })];
    const page = render(shown(RUNNING, events));
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    expectNote();
    expect(within(turn()).queryByRole('button', { name: 'Copy message' })).not.toBeInTheDocument();

    // Pieces that end inside the fence, inside its name and inside the JSON.
    const whole = `${REPLY}\n\n${REPORT}`;
    const cuts = [0, 2, 12, 60, REPORT.length].map((at) => REPLY.length + 2 + at);
    const deltas = cuts.map((cut, index) => whole.slice(index ? cuts[index - 1] : 0, cut));
    deltas.forEach((delta, index) => {
      events.push(piece(2 + index, delta));
      page.rerender(shown(RUNNING, [...events]));
      expect(chat()).toContain(REPLY);
      expect(chat()).not.toMatch(/`|cloud-agent|version|outcome/);
    });

    events.push(row(20, 'message', { text: whole, preview_id: 'reply' }));
    page.rerender(shown(FINISHED, events));
    expectNote();
    expect(chat()).toContain(REPLY);
    expect(chat()).not.toMatch(/cloud-agent|version|outcome/);
    expect(within(turn()).getByText('complete')).toBeInTheDocument();
    expect(within(turn()).getByText('cat hello.txt: hello').closest('details')).not.toBeNull();
  });

  it('is the same when its turn is drawn from the stored copy, as after a fork', async () => {
    render(shown(FINISHED, [], [`${REPLY}\n\n${REPORT}`]));
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    expectNote();
    expect(chat()).toContain(REPLY);
    expect(chat()).not.toMatch(/cloud-agent|version|outcome/);
  });

  it('is told by the job’s record: what a person typed and got back stays whole', async () => {
    const human: AgentJobApi = { ...FINISHED, turn_source: 'human', goal_round: null };
    render(shown(human, [row(2, 'message', { text: `${REPLY}\n\n${REPORT}` })]));
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    expect(within(turn()).queryByText(/Goal round/)).not.toBeInTheDocument();
    expect(chat()).toContain('This turn was started by the platform');
    expect(chat()).toContain('"outcome":"complete"');
  });
});
