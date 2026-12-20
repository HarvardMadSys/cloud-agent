// @vitest-environment jsdom
import { agentConfig, offering, TEST_CONNECTION } from '@/test/connectionConfig';
import { terminalListing } from '@/test/terminals';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentJobApi, AgentThreadApi, AgentThreadEventApi } from '@/lib/api/agents';
import { toDisplayJob } from './adapt/jobAdapter';
import { JobDetail } from './JobDetail';

// The turn that started a loop in the background and ended (H12 of the UX
// audit): the transcript says what was left in the background under the turn,
// and its button opens the chat's Terminal.

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/current-turn',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentConfig: vi.fn().mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      ...offering(['test-model']),
      github_connected: true,
      github_install_url: null,
    }),
  ),
  getAgentJobGit: vi.fn().mockResolvedValue({
    available: true,
    branch: 'agent/loop-thread',
    changes: [],
    patch: '',
    commits: [],
  }),
  listAgentJobArtifactImages: vi.fn().mockResolvedValue({ images: [], truncated: false }),
  getAgentJobGitMetadata: vi.fn().mockResolvedValue({
    available: false,
    branch: '',
    changes: [],
    change_count: 0,
  }),
  getAgentTrajectoryTimings: vi.fn().mockRejectedValue(new Error('Timing unavailable')),
  getAgentJob: vi.fn().mockRejectedValue(new Error('Timing unavailable')),
  getAgentAttemptTelemetry: vi.fn().mockRejectedValue(new Error('Timing unavailable')),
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

const LOOP = 'for i in $(seq 1 10); do echo "tick $i"; sleep 60; done';
const SERVER = 'npm run dev';
const OUTPUT = '/tmp/claude-11001/-workspace/5d0e/tasks';

function rawJob(id: string, turn: number): AgentJobApi {
  return {
    id,
    thread_id: 'loop-thread',
    parent_job_id: turn === 1 ? null : 'history-turn',
    turn_no: turn,
    revision: 1,
    thread_revision: 1,
    repo: 'owner/repository',
    task_prompt: turn === 1 ? 'Start the dev server' : 'Using a bash loop, print a tick a minute',
    title: 'Background loop',
    runtime: 'claude-code',
    model: 'test-model',
    model_connection_id: TEST_CONNECTION,
    base_ref: 'dev',
    base_sha: 'abcdef123',
    output_branch: 'agent/loop-thread',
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
  };
}

/** `Bash` run in the background, as the host stores Claude Code 2.1.337's call and result. */
function startedInBackground(job: AgentJobApi, taskId: string, command: string) {
  const event = (seq: number, event_type: string, payload: Record<string, unknown>) =>
    ({
      id: job.turn_no! * 100 + seq,
      job_id: job.id,
      turn_no: job.turn_no!,
      attempt_id: job.current_attempt_id!,
      seq,
      event_type,
      payload,
      created_at: null,
    }) satisfies AgentThreadEventApi;
  const path = `${OUTPUT}/${taskId}.output`;
  return [
    event(1, 'tool_use', {
      name: 'Bash',
      id: `toolu_${taskId}`,
      input: { command, run_in_background: true },
    }),
    event(2, 'tool_result', {
      tool_use_id: `toolu_${taskId}`,
      is_error: false,
      content: `Command running in background with ID: ${taskId}. Output is being written to: ${path}`,
      structured_output: { backgroundTaskId: taskId, backgroundOutputPath: path },
    }),
    event(3, 'message', { text: "It's running in the background. I'll say done when it ends." }),
    event(4, 'lifecycle', { phase: 'result', text: '' }),
  ];
}

function fixture() {
  const jobs = [rawJob('history-turn', 1), rawJob('current-turn', 2)];
  const events = [
    ...startedInBackground(jobs[0], 'b_server', SERVER),
    ...startedInBackground(jobs[1], 'b_loop', LOOP),
  ];
  const thread: AgentThreadApi = {
    thread_id: 'loop-thread',
    jobs,
    messages: jobs.map((job) => ({
      id: job.turn_no! * 10,
      role: 'user' as const,
      content: job.task_prompt,
      job_id: job.id,
      created_at: null,
    })),
  };
  return {
    job: toDisplayJob(jobs[1], {
      events: events.filter((event) => event.job_id === 'current-turn'),
      thread,
      threadEvents: events,
    }),
    events,
    threadJobs: jobs,
    userId: 'loop-owner',
  };
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});
afterEach(cleanup);

describe('a turn that ended with a command in the background', () => {
  it('says so under the turn and opens the Terminal from there', () => {
    render(<JobDetail {...fixture()} />);
    const left = screen.getByRole('region', { name: 'Commands started in the background' });
    expect(left).toHaveTextContent('1 command started in the background');
    expect(within(left).getByText(LOOP)).toBeInTheDocument();
    expect(within(left).getByText(`Output: ${OUTPUT}/b_loop.output`)).toBeInTheDocument();
    // Only the turn being read: an earlier turn's command is that turn's.
    expect(left).not.toHaveTextContent(SERVER);
    expect(
      within(screen.getByRole('region', { name: 'Run 1' })).queryByRole('region', {
        name: 'Commands started in the background',
      }),
    ).not.toBeInTheDocument();

    fireEvent.click(within(left).getByRole('button', { name: 'Open Terminal' }));

    const workspace = screen.getByRole('region', { name: 'Task workspace' });
    const views = within(workspace).getByRole('tablist', { name: 'Workspace views' });
    expect(within(views).getByRole('tab', { name: 'Terminal' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });
});
