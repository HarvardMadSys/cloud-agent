import { vi } from 'vitest';

import { toDisplayJob } from '@/components/features/agents/adapt/jobAdapter';
import { turnRows } from '@/components/features/agents/adapt/turnRows';
import type { AgentJob } from '@/components/features/agents/types';
import type { AgentConfigApi, AgentJobApi, AgentThreadMessageApi } from '@/lib/api/agents';
import { getThreadQueue, type ThreadQueueApi } from '@/lib/api/pendingMessages';
import type { AttemptLog } from '@/lib/api/agents/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { RUNNING_JOB, threadFields } from './agentJobs';
import { agentConfig, offering, TEST_CONNECTION } from './connectionConfig';
import { soleTurnConversationState } from './conversationState';
import { terminalListing } from './terminals';
import { attemptLog, attemptTrajectory, type Told } from './trajectories';

// The API around a task page, for tests that render `JobDetail`: a model to run on, an idle queue,
// and nothing else recorded. Import this module before the page.

const router = vi.hoisted(() => ({ push: vi.fn() }));
export const navigation = router;

vi.mock('next/navigation', () => ({ useRouter: () => router, usePathname: () => '/ajob_1' }));

// Declared as functions: the factories below run before this module's own constants exist.
async function nothing() {
  return null;
}
async function offline() {
  throw new Error('offline');
}

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  cancelAgentJob: vi.fn(),
  createAgentJob: vi.fn(),
  forkAgentJob: vi.fn(),
  restoreAgentJob: vi.fn(),
  renameAgentJob: vi.fn(),
  pinAgentJob: vi.fn(),
  unpinAgentJob: vi.fn(),
  pauseAgentGoal: vi.fn(),
  resumeAgentGoal: vi.fn(),
  setAgentGoal: vi.fn(),
  clearAgentGoal: vi.fn(),
  getAgentGoal: vi.fn(),
  getAgentJobThread: vi.fn(),
  listAgentConversations: vi.fn(),
  listSideChats: vi.fn(async () => []),
  readTrajectoryPage: vi.fn(async () => ({ attempts: [], next: null })),
  readTrajectory: vi.fn(async () => []),
  readAttemptRecords: vi.fn(async () => []),
  streamTurn: vi.fn(async () => undefined),
  getAgentConfig: vi.fn(async () => pageConfig()),
  getAgentJob: vi.fn(offline),
  getAgentJobGit: vi.fn(offline),
  getAgentJobGitMetadata: vi.fn(offline),
  getAgentAttemptTrajectory: vi.fn(async (_jobId: string, attemptId: number) =>
    attemptTrajectory(attemptId),
  ),
  getAgentJobUsage: vi.fn(nothing),
  refreshAgentJobUsage: vi.fn(nothing),
  getAgentThreadStats: vi.fn(nothing),
  getAgentThreadModelTtft: vi.fn(nothing),
  listAgentTerminals: vi.fn(async () => terminalListing()),
  getAgentJobFiles: vi.fn(async () => ({ path: '', kind: 'directory', entries: [] })),
  getAgentThreadContext: vi.fn(nothing),
  getThreadContextTiming: vi.fn(nothing),
  getThreadContextCommands: vi.fn(nothing),
  getThreadContextDna: vi.fn(nothing),
  getRequestComposition: vi.fn(nothing),
  getAgentFileActivity: vi.fn(nothing),
  getAgentFileOperations: vi.fn(nothing),
  openAgentTerminal: vi.fn(),
  streamAgentTerminal: vi.fn(),
  resizeAgentTerminal: vi.fn(async () => undefined),
  writeAgentTerminalInput: vi.fn(async () => undefined),
  deleteAgentTerminal: vi.fn(async () => undefined),
  getAgentJobImage: vi.fn(),
  listAgentJobArtifactImages: vi.fn(async () => ({ images: [], truncated: false })),
}));

vi.mock('@/lib/api/agents/fileRestores', () => ({
  listFileRestores: vi.fn(async () => []),
  previewFileRestore: vi.fn(),
  restoreFiles: vi.fn(),
}));

vi.mock('@/lib/api/attachments', () => ({
  uploadAttachment: vi.fn(),
  deleteAttachment: vi.fn(async () => undefined),
}));

vi.mock('@/lib/api/mcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/mcp')>()),
  updateMcpThreadBinding: vi.fn(),
  getMcpThreadBindings: vi.fn(async () => ({ bindings: [] })),
  listMcpConnections: vi.fn(async () => ({ connections: [] })),
}));

vi.mock('@/lib/api/questions', () => ({
  listThreadQuestions: vi.fn(async () => ({ questions: [], attempt_id: 1 })),
  answerThreadQuestion: vi.fn(),
}));

vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn(async () => []) }));

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  submitThreadMessage: vi.fn(),
  sendPendingMessageNow: vi.fn(),
  editPendingMessage: vi.fn(),
  deletePendingMessage: vi.fn(),
  resumeThreadQueue: vi.fn(),
  getThreadQueue: vi.fn(async (threadId: string) => threadQueue({ thread_id: threadId })),
}));

/** An owner of one repository with one connection listing `qwen-test`. */
export function pageConfig(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    repos: ['owner/repository'],
    runtimes: ['claude-code'],
    ...offering(['qwen-test']),
    github_connected: true,
    ...overrides,
  });
}

/** A queue read with nothing waiting. */
export function threadQueue(overrides: Partial<ThreadQueueApi> = {}): ThreadQueueApi {
  return {
    thread_id: 'ajob_1',
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: null,
    latest_turn_no: null,
    latest_job_state: null,
    mid_turn_input_supported: false,
    ...overrides,
  };
}

/** Name the newest turn in every queue read, which sends that need an idle chat wait for. */
export function answerQueue(
  latest_job_id: string,
  latest_job_state: string,
  overrides: Partial<ThreadQueueApi> = {},
): void {
  vi.mocked(getThreadQueue).mockImplementation(async (thread_id) =>
    threadQueue({ thread_id, latest_job_id, latest_turn_no: 1, latest_job_state, ...overrides }),
  );
}

/** A succeeded turn's row, its attempt numbered after it. */
export function settledTurn(
  id: string,
  turn: number,
  overrides: Partial<AgentJobApi> = {},
): AgentJobApi {
  return {
    ...RUNNING_JOB,
    id,
    turn_no: turn,
    repo: 'owner/repository',
    task_prompt: `Question for turn ${turn}`,
    title: 'Current task',
    model: 'qwen-test',
    model_connection_id: TEST_CONNECTION,
    base_ref: 'dev',
    state: 'succeeded',
    conversation_state: 'idle',
    current_attempt_id: turn * 100,
    ...overrides,
  };
}

/** The conversation's second turn, after `ajob_1`, succeeded unless `state` says otherwise. */
export function laterTurn(overrides: Partial<AgentJobApi> = {}): AgentJobApi {
  return {
    ...RUNNING_JOB,
    id: 'ajob_later',
    thread_id: 'ajob_1',
    parent_job_id: 'ajob_1',
    repo: 'owner/repository',
    base_sha: 'abcdef1',
    current_attempt_id: null,
    turn_no: 2,
    state: 'succeeded',
    conversation_state: soleTurnConversationState(overrides.state ?? 'succeeded'),
    task_prompt: 'Later',
    model: 'qwen-test',
    model_connection_id: TEST_CONNECTION,
    ...overrides,
  };
}

/** What the page gives `JobDetail` of `job`, whose only attempt did `spans`. */
export function did(job: AgentJob, spans: readonly Told[]) {
  const log = attemptLog(spans, {
    job_id: job.id,
    turn_no: job.turnNo,
    status: job.state === 'running' ? 'running' : 'finished',
  });
  return {
    job: { ...job, events: turnRows([log]) },
    trajectory: withRead(NO_TRAJECTORY, [log]),
  };
}

/** What the page gives `JobDetail` of the conversation whose turns are `jobs`. */
export function conversationOf(
  jobs: AgentJobApi[],
  attempts: AttemptLog[] = [],
  {
    open = jobs[jobs.length - 1],
    replies = {},
    ...options
  }: Omit<NonNullable<Parameters<typeof toDisplayJob>[1]>, 'thread' | 'trajectory'> & {
    /** The turn on screen, the last unless given. */
    open?: AgentJobApi;
    /** By a turn's id, the messages stored after its prompt: the agent's unless they say. */
    replies?: Record<string, Partial<AgentThreadMessageApi>[]>;
  } = {},
) {
  const trajectory = withRead(NO_TRAJECTORY, attempts);
  const messages = jobs.flatMap(({ id, turn_no: turnNo, task_prompt: content }) =>
    [{ role: 'user' as const, content }, ...(replies[id] ?? [])].map((message, index) => ({
      id: turnNo * 10 + index,
      job_id: id,
      role: 'assistant' as const,
      content: '',
      ...message,
    })),
  );
  const thread = { ...threadFields(open.thread_id), jobs, messages };
  return {
    job: toDisplayJob(open, { ...options, thread, trajectory }),
    trajectory,
    threadJobs: jobs,
  };
}
