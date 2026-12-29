// @vitest-environment jsdom
import { threadQueue } from '@/test/jobDetailPage';
import { jobRow } from '@/test/agentJobs';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobApi, AgentJobEventApi, AgentThreadApi } from '@/lib/api/agents';
import { getAgentThreadMessage } from '@/lib/api/agents/threads';
import { getThreadQueue } from '@/lib/api/pendingMessages';

import { toDisplayJob } from '@/components/features/agents/adapt/jobAdapter';
import { JobDetail } from './JobDetail';

vi.mock('@/lib/api/agents/threads', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  getAgentThreadMessage: vi.fn(),
}));

// Issue #1913: Chat showed a goal round's prompt as its owner's message, and the report that ends a
// turn under a goal.

const PROMPT =
  '<goal_round kind="work" round="1">\nThis turn was started by the platform because the ' +
  'conversation has an active goal.\n</goal_round>';
const REPLY = 'hello.txt is in place.';
const FENCE = '```cloud-agent-goal-report\n';
const REPORT = `${FENCE}{"version":1,"outcome":"complete","reason":"It says hello.","evidence":["cat hello.txt: hello"]}\n\`\`\``;

/** What of the protocol Chat never shows. */
const PROTOCOL = /`|cloud-agent|version|outcome/;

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
  native_fork_available: true,
});

/** A turn the owner started. */
const OWN = { turn_source: 'human', goal_round: null, task_prompt: 'Make hello.txt' } as const;
const OWN_RUNNING: AgentJobApi = { ...RUNNING, ...OWN, sandbox_id: 'box', workspace_shared: true };
const OWN_FINISHED: AgentJobApi = {
  ...OWN_RUNNING,
  state: 'succeeded',
  conversation_state: 'idle',
};

function row(id: number, event_type: string, payload: Record<string, unknown>): AgentJobEventApi {
  return { id, attempt_id: 1, seq: id, event_type, payload, created_at: null };
}
/** What a run starts with; `producers` added text to its prompt. */
const started = (...producers: string[]) =>
  row(1, 'lifecycle', {
    phase: 'started',
    context_injections: producers.map((producer) => ({ producer, items: 1, chars: 900 })),
  });
const piece = (id: number, delta: string) =>
  row(id, 'raw', { protocol: 'reply-preview', preview_id: 'reply', delta });

/** A stored reply, or the beginning of a long one. */
type Reply = string | { content: string; content_truncated: true; next_offset: number };

function thread(job: AgentJobApi, replies: Reply[] = []): AgentThreadApi {
  const contents: Reply[] = [job.task_prompt, ...replies];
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
      ...(typeof content === 'string' ? { content } : content),
      job_id: job.id,
      created_at: null,
    })),
  } as AgentThreadApi;
}

function shown(
  job: AgentJobApi,
  events: AgentJobEventApi[],
  replies?: Reply[],
  historyLoading = false,
) {
  const stored = events.map((event) => ({ ...event, job_id: job.id, turn_no: job.turn_no }));
  return (
    <JobDetail
      job={toDisplayJob(job, {
        events,
        thread: thread(job, replies),
        threadEvents: stored,
        historyLoading,
      })}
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
      expect(chat()).not.toMatch(PROTOCOL);
    });

    events.push(row(20, 'message', { text: whole, preview_id: 'reply' }));
    page.rerender(shown(FINISHED, events));
    expectNote();
    expect(chat()).toContain(REPLY);
    expect(chat()).not.toMatch(PROTOCOL);
    expect(within(turn()).getByText('complete')).toBeInTheDocument();
    expect(within(turn()).getByText('cat hello.txt: hello').closest('details')).not.toBeNull();
  });

  it('is the same when its turn is drawn from the stored copy, as after a fork', async () => {
    render(shown(FINISHED, [], [`${REPLY}\n\n${REPORT}`]));
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    expectNote();
    expect(chat()).toContain(REPLY);
    expect(chat()).not.toMatch(PROTOCOL);
  });

  it('keeps a block that a Stop cut short held back', async () => {
    const stopped: AgentJobApi = {
      ...FINISHED,
      state: 'cancelled',
      goal_report_parse: 'absent',
      goal_report_outcome: null,
      goal_report_detail: null,
    };
    const cut = `${REPLY}\n\n${REPORT.slice(0, 60)}`;
    const page = render(shown(stopped, [started(), piece(2, cut)]));
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    expect(chat()).toContain(REPLY);
    expect(chat()).not.toMatch(PROTOCOL);

    page.rerender(shown(stopped, [started(), row(2, 'message', { text: cut })]));
    expect(chat()).toContain(REPLY);
    expect(chat()).not.toMatch(PROTOCOL);
  });

  it('moves the evidence of a long stored reply to the note once its end is loaded', async () => {
    const evidence = 'x'.repeat(900);
    const long = REPORT.replace('cat hello.txt: hello', evidence);
    vi.mocked(getAgentThreadMessage).mockResolvedValueOnce({
      id: 11,
      job_id: 'ajob_2',
      role: 'assistant',
      content: long.slice(100),
      next_offset: null,
      created_at: null,
    });
    const start = {
      content: long.slice(0, 100),
      content_truncated: true,
      next_offset: 100,
    } as const;
    // The claim adds the goal to a round's prompt too, so its record says the same as an owner's.
    render(shown(FINISHED, [started('goal')], [start]));
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    // Its beginning holds nothing but the block, so the reason on record stands in for it.
    expect(chat()).toContain('It says hello.');
    expect(chat()).not.toMatch(PROTOCOL);

    fireEvent.click(within(turn()).getByRole('button', { name: 'Load more of this message' }));
    const item = await within(turn()).findByText(evidence);
    expect(turn().querySelectorAll('details')).toHaveLength(1);
    expect(item.closest('details')).toBe(
      within(turn()).getByText('Goal round 1 · automatic').closest('details'),
    );
    expect(chat()).toContain('It says hello.');
    expect(chat()).not.toMatch(PROTOCOL);
  });
});

/** The owner's message as any other, and the reply with its report folded under it. */
function expectOwnTurn() {
  expect(within(turn()).queryByText(/Goal round/)).not.toBeInTheDocument();
  expect(within(turn()).getByText('Make hello.txt').closest('details')).toBeNull();
  expect(within(turn()).getByRole('button', { name: 'Edit & rewind' })).toBeInTheDocument();
  expect(chat()).toContain(REPLY);
  expect(chat()).not.toMatch(PROTOCOL);
  const report = within(turn()).getByText('What the agent reported').closest('details')!;
  expect(report).not.toHaveAttribute('open');
  expect(within(report).getByText('complete')).toBeInTheDocument();
  expect(within(report).getAllByText('It says hello.').length).toBeGreaterThan(0);
  expect(within(report).getByText('cat hello.txt: hello')).toBeInTheDocument();
}

describe('an owner’s turn under a goal in Chat', () => {
  it('is answered without a trace of the report, which is folded under the reply', async () => {
    const events = [started('memory', 'goal')];
    const page = render(shown(OWN_RUNNING, events));
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    const whole = `${REPLY}\n\n${REPORT}`;
    const cuts = [0, 2, 12, 60, REPORT.length].map((at) => REPLY.length + 2 + at);
    cuts.forEach((cut, index) => {
      events.push(piece(2 + index, whole.slice(index ? cuts[index - 1] : 0, cut)));
      page.rerender(shown(OWN_RUNNING, [...events]));
      expect(chat()).toContain(REPLY);
      expect(chat()).not.toMatch(PROTOCOL);
    });

    events.push(row(20, 'message', { text: whole, preview_id: 'reply' }));
    page.rerender(shown(OWN_FINISHED, events));
    expectOwnTurn();
  });

  it('is the same after a reload, before its record is read and once it is', async () => {
    const reply = `${REPLY}\n\n${REPORT}`;
    const page = render(shown(OWN_FINISHED, [], [reply], true));
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    expectOwnTurn();
    page.rerender(shown(OWN_FINISHED, [started('goal')], [reply], true));
    expectOwnTurn();
    const events = [started('goal'), row(2, 'message', { text: reply })];
    page.rerender(shown(OWN_FINISHED, events, [reply]));
    expectOwnTurn();
  });

  it('keeps what the platform would refuse as the agent wrote it', async () => {
    const refused = REPORT.replace('"version":1', '"version":1,"version":1');
    const events = [started('goal'), row(2, 'message', { text: `${REPLY}\n\n${refused}` })];
    render(shown(OWN_FINISHED, events));
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    expect(chat()).toContain('"outcome":"complete"');
    expect(within(turn()).queryByText('What the agent reported')).not.toBeInTheDocument();
  });

  it('shows the whole text once words follow the closed block', async () => {
    const events = [started('goal'), piece(2, `${REPLY}\n\n${REPORT}\n\nAnd one more thing.`)];
    render(shown(OWN_RUNNING, events));
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    await waitFor(() => expect(chat()).toContain('And one more thing.'));
    expect(chat()).toContain('"outcome":"complete"');
  });

  it('holds the report of a long stored reply under it once its end is loaded', async () => {
    const reply = `${REPLY}\n\n${REPORT}`;
    vi.mocked(getAgentThreadMessage).mockResolvedValueOnce({
      id: 11,
      job_id: 'ajob_2',
      role: 'assistant',
      content: reply.slice(80),
      next_offset: null,
      created_at: null,
    });
    const start = {
      content: reply.slice(0, 80),
      content_truncated: true,
      next_offset: 80,
    } as const;
    render(shown(OWN_FINISHED, [started('goal')], [start]));
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    expect(chat()).toContain(REPLY);
    expect(chat()).not.toMatch(PROTOCOL);
    fireEvent.click(within(turn()).getByRole('button', { name: 'Load more of this message' }));
    await within(turn()).findByText('What the agent reported');
    expectOwnTurn();
  });
});

describe('an owner’s turn without a goal in Chat', () => {
  it('stays whole, whatever its text says', async () => {
    const human: AgentJobApi = { ...OWN_FINISHED, task_prompt: PROMPT };
    const reply = `${REPLY}\n\n${REPORT}`;
    const events = [started('memory'), row(2, 'message', { text: reply })];
    const page = render(shown(human, events));
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    const expectWhole = () => {
      expect(within(turn()).queryByText(/Goal round/)).not.toBeInTheDocument();
      expect(chat()).toContain('This turn was started by the platform');
      expect(chat()).toContain('"outcome":"complete"');
    };
    expectWhole();
    // Its record is read before the rest of its log.
    page.rerender(shown(human, [started()], [reply], true));
    expectWhole();
  });
});

describe('an owner’s turn in a fork, whose copy of it has no record', () => {
  const copy: AgentJobApi = { ...OWN_FINISHED, forked_from_job_id: 'ajob_source' };

  it('has the report that its reply ends with folded under it', async () => {
    const page = render(shown(copy, [], [`${REPLY}\n\n${REPORT}`], true));
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    expectOwnTurn();
    page.rerender(shown(copy, [], [`${REPLY}\n\n${REPORT}`]));
    expectOwnTurn();
  });

  it.each([
    ['other JSON', `${REPLY}\n\n\`\`\`json\n{"version":1,"outcome":"complete"}\n\`\`\``],
    ['a report with words after it', `${REPLY}\n\n${REPORT}\n\nThis is how it looks.`],
    ['a report the platform would refuse', `${REPLY}\n\n${FENCE}{"outcome":"complete"}\n\`\`\``],
  ])('keeps a reply with %s whole', async (_, reply) => {
    render(shown(copy, [], [reply]));
    await waitFor(() => expect(getThreadQueue).toHaveBeenCalled());
    expect(chat()).toContain('"outcome":"complete"');
    expect(within(turn()).queryByText('What the agent reported')).not.toBeInTheDocument();
  });
});
