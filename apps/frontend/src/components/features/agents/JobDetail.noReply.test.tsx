// @vitest-environment jsdom
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { terminalListing } from '@/test/terminals';
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getAgentAttemptTelemetry,
  type AgentJobApi,
  type AgentThreadApi,
  type AgentThreadEventApi,
} from '@/lib/api/agents';
import { toDisplayJob } from './adapt/jobAdapter';
import { JobDetail } from './JobDetail';

// A turn that completed with no reply, no tool call and no output says so
// where its reply would be, and the newest turn says how to go on (#1693).
// `conversation/turnReply.test.ts` covers which turns count.

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/newest-turn',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentConfig: vi.fn().mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['codex'],
      ...offering(['test-model']),
      github_connected: true,
      github_install_url: null,
    }),
  ),
  getAgentJobGit: vi
    .fn()
    .mockResolvedValue({ available: false, branch: '', changes: [], patch: '', commits: [] }),
  listAgentJobArtifactImages: vi.fn().mockResolvedValue({ images: [], truncated: false }),
  getAgentJobGitMetadata: vi.fn().mockResolvedValue({
    available: false,
    branch: '',
    changes: [],
    change_count: 0,
  }),
  getAgentTrajectoryTimings: vi.fn().mockRejectedValue(new Error('Timing unavailable')),
  getAgentJob: vi.fn().mockRejectedValue(new Error('Timing unavailable')),
  getAgentAttemptTelemetry: vi.fn(),
  getAgentJobUsage: vi.fn().mockResolvedValue(null),
  refreshAgentJobUsage: vi.fn().mockResolvedValue(null),
  getAgentThreadStats: vi.fn().mockResolvedValue(null),
  getAgentThreadModelTtft: vi.fn().mockResolvedValue(null),
  listAgentTerminals: vi.fn().mockResolvedValue(terminalListing()),
  getAgentJobFiles: vi.fn().mockResolvedValue({ path: '', kind: 'directory', entries: [] }),
}));

vi.mock('@/lib/api/questions', () => ({
  listThreadQuestions: vi.fn().mockResolvedValue({ questions: [] }),
  answerThreadQuestion: vi.fn(),
}));

vi.mock('@/lib/api/mcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/mcp')>()),
  listMcpInvocations: vi.fn().mockResolvedValue({ invocations: [] }),
  getMcpThreadBindings: vi.fn().mockResolvedValue({ bindings: [] }),
  listMcpConnections: vi.fn().mockResolvedValue({ connections: [] }),
}));

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  getThreadQueue: vi.fn().mockImplementation(async (threadId: string) => ({
    thread_id: threadId,
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: null,
    latest_turn_no: null,
    latest_job_state: null,
  })),
}));

const NO_REPLY = 'The agent finished without a reply.';
const TRY_AGAIN = 'Send a follow-up to try again.';

function rawJob(id: string, turn: number, overrides: Partial<AgentJobApi> = {}): AgentJobApi {
  return {
    id,
    thread_id: 'no-reply-thread',
    parent_job_id: turn === 1 ? null : 'earlier-turn',
    turn_no: turn,
    revision: 1,
    thread_revision: 1,
    repo: 'owner/repository',
    task_prompt: `Question for turn ${turn}`,
    title: 'No reply',
    runtime: 'kilo',
    model: 'test-model',
    model_connection_id: TEST_CONNECTION,
    base_ref: 'dev',
    base_sha: 'abcdef123',
    output_branch: 'agent/no-reply-thread',
    state: 'succeeded',
    conversation_state: 'idle',
    cancel_requested: false,
    current_attempt_id: turn * 100,
    attempt_telemetry: [],
    published_pr_url: null,
    detail: null,
    metadata: null,
    created_at: null,
    updated_at: null,
    ...overrides,
  };
}

type Recorded = Pick<AgentThreadEventApi, 'event_type' | 'payload'>;

/** What a turn's log records, in order, as the page reads it. */
function logOf(job: AgentJobApi, records: Recorded[]): AgentThreadEventApi[] {
  return records.map((record, index) => ({
    id: job.turn_no! * 100 + index + 1,
    job_id: job.id,
    turn_no: job.turn_no!,
    attempt_id: job.current_attempt_id!,
    seq: index + 1,
    created_at: null,
    ...record,
  }));
}

const FINISHED: Recorded = { event_type: 'lifecycle', payload: { phase: 'result' } };
const ANSWER: Recorded = { event_type: 'message', payload: { text: 'hi' } };
const CALL: Recorded = {
  event_type: 'tool_use',
  payload: { id: 'call-1', name: 'Bash', input: { command: 'echo hi' } },
};

interface TurnShape {
  job?: Partial<AgentJobApi>;
  records?: Recorded[];
  /** Whether the durable copy holds an answer. */
  answered?: boolean;
  /** A message the owner sent into the turn: its stored copy, and its row if logged. */
  steer?: { text: string; logged: boolean };
}

/** Two turns of one conversation, as the page receives them. */
function conversation(
  newest: TurnShape,
  earlier: TurnShape = { records: [ANSWER, FINISHED], answered: true },
  openAt: 'earlier' | 'newest' = 'newest',
) {
  const shapes = [earlier, newest];
  const jobs = [rawJob('earlier-turn', 1, earlier.job), rawJob('newest-turn', 2, newest.job)];
  const events = jobs.flatMap((job, index) => {
    const steer = shapes[index].steer;
    const logged: Recorded[] = steer?.logged
      ? [{ event_type: 'user_message', payload: { text: steer.text } }]
      : [];
    return logOf(job, [...logged, ...(shapes[index].records ?? [])]);
  });
  const thread: AgentThreadApi = {
    thread_id: 'no-reply-thread',
    jobs,
    messages: jobs.flatMap((job, index) => {
      const question = {
        id: job.turn_no! * 10,
        role: 'user' as const,
        content: job.task_prompt,
        job_id: job.id,
        created_at: null,
      };
      const steer = shapes[index].steer;
      const asked = steer
        ? [question, { ...question, id: question.id + 2, content: steer.text, mid_turn: true }]
        : [question];
      if (!shapes[index].answered) return asked;
      return [
        ...asked,
        { ...question, id: question.id + 1, role: 'assistant' as const, content: 'hi' },
      ];
    }),
  };
  const current = openAt === 'earlier' ? jobs[0] : jobs[1];
  const own = events.filter((event) => event.job_id === current.id);
  return {
    job: toDisplayJob(current, { events: own, thread, threadEvents: events }),
    events,
    threadJobs: jobs,
    userId: 'no-reply-owner',
  };
}

function turnRegion(name: 'Run 1' | 'Run 2'): HTMLElement {
  return screen.getByRole('region', { name });
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.mocked(getAgentAttemptTelemetry)
    .mockReset()
    .mockImplementation(async (_jobId, attemptId) => ({
      attempt_id: attemptId,
      attempt_no: 1,
      continuity_mode: null,
      context_status: null,
      duration_ms: null,
      resources: null,
    }));
});

afterEach(cleanup);

describe('a turn that completed without a reply', () => {
  it('says so where the newest turn’s reply would be, and how to try again (#1693)', () => {
    render(<JobDetail {...conversation({ records: [FINISHED] })} />);
    const newest = turnRegion('Run 2');
    const notice = within(newest).getByText(`${NO_REPLY} ${TRY_AGAIN}`);
    // In the secondary ink, under the turn's activity and above the footer
    // every turn ends with.
    expect(notice).toHaveClass('text-xs', 'text-secondary');
    const footer = document.querySelector('[data-block-key="newest-turn:footer"]')!;
    expect(notice.compareDocumentPosition(footer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // The run keeps its Done state: no failure card.
    expect(within(newest).queryByText('Run failed')).not.toBeInTheDocument();
    // An earlier turn that answered says nothing.
    expect(within(turnRegion('Run 1')).queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
  });

  it('says nothing when the newest turn answered, or only ran tools', () => {
    const { rerender } = render(
      <JobDetail {...conversation({ records: [ANSWER, FINISHED], answered: true })} />,
    );
    expect(screen.queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
    rerender(<JobDetail {...conversation({ records: [CALL, FINISHED] })} />);
    expect(screen.queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
  });

  it('says nothing for a turn the owner stopped, or whose answer is its pull request', () => {
    const { rerender } = render(
      <JobDetail
        {...conversation({ job: { state: 'cancelled', cancel_requested: true }, records: [] })}
      />,
    );
    expect(within(turnRegion('Run 2')).getByText('Run stopped')).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
    rerender(
      <JobDetail
        {...conversation({
          job: { published_pr_url: 'https://github.com/owner/repository/pull/7' },
          records: [FINISHED],
        })}
      />,
    );
    expect(screen.queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
  });

  it('says so under an empty follow-up to a turn that opened a pull request', () => {
    const pr = 'https://github.com/owner/repository/pull/7';
    const props = conversation(
      { records: [FINISHED] },
      { job: { published_pr_url: pr }, records: [ANSWER, FINISHED], answered: true },
    );
    // The conversation's link still names the earlier turn's pull request.
    expect(props.job.prUrl).toBe(pr);
    render(<JobDetail {...props} />);
    expect(within(turnRegion('Run 2')).getByText(`${NO_REPLY} ${TRY_AGAIN}`)).toBeInTheDocument();
    expect(within(turnRegion('Run 1')).queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
  });

  it('says so when the only message in the newest turn is one the owner sent into it', () => {
    // Drawn from its row in the log, or, when the log has none, its stored copy (#1708).
    for (const logged of [true, false]) {
      render(
        <JobDetail
          {...conversation({ records: [FINISHED], steer: { text: 'Hurry up', logged } })}
        />,
      );
      const newest = turnRegion('Run 2');
      expect(within(newest).getAllByText('Hurry up')).toHaveLength(1);
      expect(within(newest).getByText(`${NO_REPLY} ${TRY_AGAIN}`)).toBeInTheDocument();
      cleanup();
    }
  });

  it('says so when the newest turn’s only reply has no text', () => {
    const blank: Recorded = { event_type: 'message', payload: { text: ' \n' } };
    render(<JobDetail {...conversation({ records: [blank, FINISHED] })} />);
    expect(within(turnRegion('Run 2')).getByText(`${NO_REPLY} ${TRY_AGAIN}`)).toBeInTheDocument();
  });

  it('says only what happened under an earlier turn, which a later one has answered', () => {
    render(
      <JobDetail
        {...conversation({ records: [ANSWER, FINISHED], answered: true }, { records: [FINISHED] })}
      />,
    );
    expect(within(turnRegion('Run 1')).getByText(NO_REPLY)).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(TRY_AGAIN))).not.toBeInTheDocument();
    expect(within(turnRegion('Run 2')).queryByText(NO_REPLY)).not.toBeInTheDocument();
  });

  it('does not say to try again where the turn can take no follow-up here', () => {
    // The page shows an earlier turn at its own URL, and the conversation went on.
    const { rerender } = render(
      <JobDetail
        {...conversation(
          { records: [ANSWER, FINISHED], answered: true },
          { records: [FINISHED] },
          'earlier',
        )}
      />,
    );
    expect(within(turnRegion('Run 1')).getByText(NO_REPLY)).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(TRY_AGAIN))).not.toBeInTheDocument();
    // The chat's session is lost: its own guidance says to start a new task.
    rerender(
      <JobDetail {...conversation({ job: { native_state: 'lost' }, records: [FINISHED] })} />,
    );
    expect(within(turnRegion('Run 2')).getByText(NO_REPLY)).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(TRY_AGAIN))).not.toBeInTheDocument();
  });
});
