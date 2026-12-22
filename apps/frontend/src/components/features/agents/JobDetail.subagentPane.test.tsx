// @vitest-environment jsdom
// First, so the hoisted mock of the API client can use it.
import { agentConfig } from '@/test/connectionConfig';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { displayEvents } from './adapt/transcriptFold';
import { transcriptPresentationDefaultKey } from './conversation/transcriptPresentation';
import { JobDetail } from './JobDetail';
import type { AgentJob } from './types';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/job-a',
}));

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  cancelAgentJob: vi.fn(),
  getAgentConfig: vi.fn().mockResolvedValue(
    agentConfig({
      repos: ['owner/repository'],
      runtimes: ['claude-code'],
      github_connected: true,
    }),
  ),
  getAgentJobUsage: vi.fn().mockResolvedValue(null),
  refreshAgentJobUsage: vi.fn().mockResolvedValue(null),
  getAgentThreadStats: vi.fn().mockResolvedValue(null),
  getAgentThreadModelTtft: vi.fn().mockResolvedValue(null),
  // The inspector asks for the selected call's measurement; none is enough.
  getAgentAttemptTelemetry: vi.fn().mockResolvedValue({
    attempt_id: 1,
    attempt_no: 1,
    continuity_mode: null,
    context_status: null,
    duration_ms: null,
    resources: null,
  }),
  getAgentJobGit: vi.fn().mockRejectedValue(new Error('offline')),
  getAgentJobGitMetadata: vi.fn().mockRejectedValue(new Error('offline')),
}));

vi.mock('@/lib/api/mcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/mcp')>()),
  listMcpInvocations: vi.fn().mockResolvedValue({ invocations: [] }),
  getMcpThreadBindings: vi.fn().mockResolvedValue({ bindings: [] }),
  listMcpConnections: vi.fn().mockResolvedValue({ connections: [] }),
}));

vi.mock('@/lib/api/questions', () => ({
  listThreadQuestions: vi.fn().mockResolvedValue({ questions: [], attempt_id: 1 }),
  answerThreadQuestion: vi.fn(),
}));

vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn().mockResolvedValue([]) }));

vi.mock('@/lib/api/pendingMessages', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/pendingMessages')>()),
  submitThreadMessage: vi.fn(),
  getThreadQueue: vi.fn().mockResolvedValue({
    thread_id: 'thread-a',
    pending_messages: [],
    queue_paused_reason: null,
    latest_job_id: 'job-a',
    latest_turn_no: 1,
    latest_job_state: 'succeeded',
    mid_turn_input_supported: true,
  }),
}));

function stored(
  id: number,
  eventType: string,
  payload: Record<string, unknown>,
): AgentThreadEventApi {
  return {
    id,
    job_id: 'job-a',
    turn_no: 1,
    attempt_id: 1,
    seq: id,
    event_type: eventType,
    payload,
    created_at: `2026-08-19T10:00:${String(id).padStart(2, '0')}.000Z`,
  };
}

/** A subagent's call and its result, both naming the call that started it. */
function subagentRead(id: number, parent: string, file: string): AgentThreadEventApi[] {
  return [
    stored(id, 'tool_use', {
      id: `read-${id}`,
      name: 'Read',
      input: { file_path: file },
      parent_tool_use_id: parent,
    }),
    stored(id + 1, 'tool_result', {
      tool_use_id: `read-${id}`,
      content: `contents of ${file}`,
      parent_tool_use_id: parent,
    }),
  ];
}

/**
 * A plan, two subagents and a call of the main agent's own. The backend
 * reviewer reads four files and answers; the frontend reviewer reads one.
 */
const STORED = [
  stored(1, 'tool_use', {
    id: 'plan-1',
    name: 'TodoWrite',
    input: { todos: [{ content: 'Review both halves', status: 'in_progress' }] },
  }),
  stored(2, 'tool_result', { tool_use_id: 'plan-1', content: 'Todos updated' }),
  stored(3, 'tool_use', {
    id: 'toolu_backend',
    name: 'Agent',
    input: {
      description: 'Review the backend',
      prompt: 'Check the API handlers.',
      subagent_type: 'code-reviewer',
    },
  }),
  stored(4, 'tool_use', {
    id: 'toolu_frontend',
    name: 'Agent',
    input: { description: 'Review the frontend', prompt: 'Check the forms.' },
  }),
  ...subagentRead(10, 'toolu_backend', 'src/api.py'),
  ...subagentRead(12, 'toolu_backend', 'src/models.py'),
  ...subagentRead(14, 'toolu_backend', 'src/routes.py'),
  ...subagentRead(16, 'toolu_backend', 'src/auth.py'),
  stored(18, 'message', {
    text: 'The handlers validate input.',
    parent_tool_use_id: 'toolu_backend',
  }),
  ...subagentRead(20, 'toolu_frontend', 'src/form.tsx'),
  stored(30, 'tool_result', { tool_use_id: 'toolu_backend', content: 'Backend reviewed' }),
  stored(31, 'tool_result', { tool_use_id: 'toolu_frontend', content: 'Frontend reviewed' }),
  stored(32, 'tool_use', { id: 'tests', name: 'Bash', input: { command: 'pytest -q' } }),
  stored(33, 'tool_result', { tool_use_id: 'tests', content: '2 passed' }),
  stored(34, 'message', { text: 'Both reviews are done.' }),
];

const JOB: AgentJob = {
  id: 'job-a',
  threadId: 'thread-a',
  title: 'Task thread-a',
  prompt: 'Review the change',
  state: 'done',
  conversationState: 'idle',
  repo: 'owner/repository',
  baseRef: 'dev',
  baseSha: 'abcdef1',
  branch: 'agent/task',
  runtime: 'claude-code',
  model: 'qwen-test',
  sandbox: 'container',
  attempts: [{ no: 1, status: 'finished' }],
  currentAttemptNo: 1,
  turnNo: 1,
  // What the page reads from the same records: the transcript's rows.
  events: displayEvents(STORED).map((event) => ({ ...event, attemptNo: 1 })),
  diffFiles: [],
  diffStat: { add: 0, del: 0 },
  gates: [],
};

/** Whether the page is as wide as the pane needs. */
let wide = true;

beforeEach(() => {
  wide = true;
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      matches:
        query === '(min-width: 1024px)'
          ? wide
          : query === 'not all and (min-width: 1024px)' && !wide,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

/**
 * The page for an account that keeps Standard, which draws each call of the
 * finished run as its own row. Compact, the level of an account with no
 * choice, folds them, and these cases are about where the rows are drawn.
 */
function renderPage() {
  localStorage.setItem(transcriptPresentationDefaultKey('reader'), 'standard');
  render(<JobDetail job={JOB} events={STORED} threadJobs={[]} userId="reader" />);
  return {
    transcript: () => screen.getByRole('region', { name: 'Task progress' }),
    pane: () => screen.queryByRole('region', { name: 'Subagents' }),
    activity: () => screen.queryByRole('region', { name: 'To-dos pane' }),
    showActivity: (list: 'to-dos' | 'subagents' = 'to-dos') =>
      fireEvent.click(screen.getByRole('button', { name: `Show ${list}` })),
  };
}

/** The pane's boxes, by the subagent each shows. */
function boxes(pane: HTMLElement) {
  const list = within(pane).getByRole('list', { name: 'Subagents of this run' });
  return within(list)
    .getAllByRole('article')
    .filter((box) => box.parentElement?.parentElement === list);
}

describe('the subagent pane', () => {
  it('draws a box for each subagent, with its calls folded to the latest two', () => {
    const page = renderPage();

    const pane = page.pane()!;
    expect(pane).toHaveAttribute('id', 'job-subagent-pane');
    const toggle = screen.getByRole('button', { name: 'Hide subagents (2)' });
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(toggle).toHaveAttribute('aria-controls', 'job-subagent-pane');
    expect(toggle).toHaveTextContent('2');

    const [backend, frontend, ...rest] = boxes(pane);
    expect(rest).toEqual([]);
    expect(backend).toHaveAccessibleName('Review the backend');
    expect(frontend).toHaveAccessibleName('Review the frontend');
    expect(backend).toHaveTextContent('code-reviewer');
    expect(within(backend).getByText('Instructions from the main agent')).toBeInTheDocument();
    // Four calls: the latest two, and the two before them behind one chip.
    expect(within(backend).getByRole('button', { name: '+2 more' })).toBeInTheDocument();
    expect(backend).toHaveTextContent('src/routes.py');
    expect(backend).toHaveTextContent('src/auth.py');
    expect(backend).not.toHaveTextContent('src/api.py');
    expect(backend).toHaveTextContent('The handlers validate input.');
    expect(backend).not.toHaveTextContent('src/form.tsx');
    expect(frontend).toHaveTextContent('src/form.tsx');
    expect(within(frontend).queryByRole('button', { name: /more$/ })).not.toBeInTheDocument();

    // Opening the fold shows the box's earlier calls.
    fireEvent.click(within(backend).getByRole('button', { name: '+2 more' }));
    expect(backend).toHaveTextContent('src/api.py');
    expect(backend).toHaveTextContent('src/models.py');
  });

  it('takes the subagents’ work from the transcript while it shows', async () => {
    const page = renderPage();

    // The launches and the main agent's own work stay in Chat.
    expect(page.transcript()).toHaveTextContent('Review the backend');
    expect(page.transcript()).toHaveTextContent('pytest -q');
    expect(page.transcript()).toHaveTextContent('Both reviews are done.');
    expect(page.transcript()).not.toHaveTextContent('src/auth.py');
    expect(page.transcript()).not.toHaveTextContent('src/form.tsx');
    // The to-dos pane waits to be asked for.
    expect(page.activity()).not.toBeInTheDocument();

    fireEvent.click(within(page.pane()!).getByRole('button', { name: 'Close subagents' }));
    expect(page.pane()).not.toBeInTheDocument();
    const toggle = screen.getByRole('button', { name: 'Show subagents (2)' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await waitFor(() => expect(toggle).toHaveFocus());
    // Closed, everything is where it was before the pane.
    expect(page.transcript()).toHaveTextContent('src/auth.py');
    expect(page.transcript()).toHaveTextContent('src/form.tsx');

    fireEvent.click(toggle);
    expect(boxes(page.pane()!)).toHaveLength(2);
    expect(page.transcript()).not.toHaveTextContent('src/auth.py');
  });

  it('switches Chat to a subagent from its box and marks the box current', () => {
    const page = renderPage();

    const [backend] = boxes(page.pane()!);
    fireEvent.click(
      within(backend).getByRole('button', { name: 'Switch to subagent: Review the backend' }),
    );

    const conversation = screen.getByRole('region', { name: 'Subagent: Review the backend' });
    expect(conversation).toHaveTextContent('The handlers validate input.');
    expect(backend).toHaveAttribute('aria-current', 'true');
    expect(backend).toHaveTextContent('Current');
    expect(within(backend).queryByRole('button', { name: /^Switch to subagent/ })).toBeNull();
    // The other box is still a way to its own subagent.
    const [, frontend] = boxes(page.pane()!);
    expect(frontend).not.toHaveAttribute('aria-current');
  });

  it('gives the right-hand region to the inspector and takes it back from its toggle', async () => {
    const page = renderPage();

    fireEvent.click(
      within(page.transcript()).getByRole('button', { name: 'Inspect Bash: pytest -q' }),
    );
    expect(await screen.findByRole('region', { name: 'Step details' })).toBeVisible();
    expect(page.pane()).not.toBeInTheDocument();
    // The transcript has the subagents' calls back while the pane is away.
    expect(page.transcript()).toHaveTextContent('src/auth.py');

    const toggle = screen.getByRole('button', { name: 'Show subagents (2)' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    expect(screen.queryByRole('region', { name: 'Step details' })).not.toBeInTheDocument();
    expect(boxes(page.pane()!)).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Hide subagents (2)' })).toBeInTheDocument();
  });

  it('leaves the subagents to their own sheet where the page is too narrow for it', () => {
    wide = false;
    const page = renderPage();

    expect(page.pane()).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /subagents \(\d+\)$/ })).not.toBeInTheDocument();
    expect(page.transcript()).toHaveTextContent('src/auth.py');
    page.showActivity('subagents');
    const sheet = screen.getByRole('dialog', { name: 'Subagents pane' });
    expect(within(sheet).getByRole('region', { name: 'Subagents details' })).toBeVisible();
    // The to-dos keep their own sheet: opening one list closes the other.
    fireEvent.click(within(sheet).getByRole('button', { name: 'Close subagents' }));
    page.showActivity();
    expect(screen.getByRole('dialog', { name: 'To-dos pane' })).toBeVisible();
    expect(screen.queryByRole('dialog', { name: 'Subagents pane' })).not.toBeInTheDocument();
  });
});

/** What this browser has stored, key by key. */
function saved(): Record<string, string | null> {
  const entries: Record<string, string | null> = {};
  for (let index = 0; index < localStorage.length; index += 1) {
    const key = localStorage.key(index)!;
    entries[key] = localStorage.getItem(key);
  }
  return entries;
}

describe('the to-dos and subagents pane', () => {
  it('takes the right-hand region from the subagent pane and gives it back', () => {
    const page = renderPage();
    expect(page.pane()).toBeInTheDocument();

    page.showActivity();
    expect(page.pane()).not.toBeInTheDocument();
    const activity = page.activity()!;
    expect(within(activity).getByRole('region', { name: 'To-dos details' })).toBeVisible();
    // Beside Chat the subagents have their own pane, so this one never lists them.
    expect(screen.queryByRole('button', { name: 'Show subagents' })).not.toBeInTheDocument();
    expect(activity).not.toHaveTextContent('Review the backend');
    // Its subagents' calls are back in the transcript while their pane is away.
    expect(page.transcript()).toHaveTextContent('src/auth.py');
    expect(screen.getByRole('button', { name: 'Show subagents (2)' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );

    // Taking the region back closes this pane and stores nothing.
    const before = saved();
    fireEvent.click(screen.getByRole('button', { name: 'Show subagents (2)' }));
    expect(page.activity()).not.toBeInTheDocument();
    expect(boxes(page.pane()!)).toHaveLength(2);
    expect(page.transcript()).not.toHaveTextContent('src/auth.py');
    expect(saved()).toEqual(before);
  });

  it('starts closed on every task, and closing it hands focus to its toggle', async () => {
    let page = renderPage();
    expect(page.activity()).not.toBeInTheDocument();

    page.showActivity();
    expect(page.activity()).toBeVisible();
    cleanup();
    // The next task opens without it, whatever the reader did on this one.
    page = renderPage();
    expect(page.activity()).not.toBeInTheDocument();

    page.showActivity();
    fireEvent.click(within(page.activity()!).getByRole('button', { name: 'Close to-dos' }));
    expect(page.activity()).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Show to-dos' })).toHaveFocus());
    expect(saved()).not.toHaveProperty('agents.activity.open');
  });

  it('closes when the reader leaves Chat', () => {
    const page = renderPage();
    page.showActivity();
    expect(page.activity()).toBeVisible();

    fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
    expect(page.activity()).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'chat' }));
    expect(page.activity()).not.toBeInTheDocument();

    // The lists belong to Chat: no other view offers a way in to them.
    for (const view of ['trajectory', 'context']) {
      fireEvent.click(screen.getByRole('button', { name: view }));
      expect(
        screen.queryByRole('button', { name: /^(Show|Hide) (to-dos|subagents)$/ }),
      ).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /^To-dos \d/ })).not.toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole('button', { name: 'chat' }));
    expect(screen.getByRole('button', { name: 'Show to-dos' })).toBeVisible();
    expect(screen.getByRole('button', { name: /^To-dos \d/ })).toBeVisible();
  });

  it('resizes from its seam between 300 and 640px, and keeps the width', () => {
    // Wide enough that the pane's own maximum is the bound, not half the window.
    vi.stubGlobal('innerWidth', 1600);
    let page = renderPage();
    page.showActivity();
    const pane = () => page.activity()!.style.getPropertyValue('--job-activity-width');
    const seam = () => screen.getByRole('separator', { name: 'Resize to-dos' });
    expect(seam()).toHaveAttribute('aria-valuenow', '360');
    expect(seam()).toHaveAttribute('aria-valuemin', '300');
    expect(seam()).toHaveAttribute('aria-valuemax', '640');

    // The pane is on the right, so ArrowLeft widens it.
    fireEvent.keyDown(seam(), { key: 'ArrowLeft' });
    expect(seam()).toHaveAttribute('aria-valuenow', '376');
    expect(pane()).toBe('376px');
    fireEvent.keyDown(seam(), { key: 'ArrowRight', shiftKey: true });
    expect(seam()).toHaveAttribute('aria-valuenow', '312');
    fireEvent.keyDown(seam(), { key: 'ArrowRight' });
    fireEvent.keyDown(seam(), { key: 'ArrowRight' });
    expect(seam()).toHaveAttribute('aria-valuenow', '300');
    fireEvent.keyDown(seam(), { key: 'Home' });
    fireEvent.keyDown(seam(), { key: 'ArrowLeft' });
    expect(seam()).toHaveAttribute('aria-valuenow', '640');
    fireEvent.keyDown(seam(), { key: 'ArrowRight', shiftKey: true });
    expect(localStorage.getItem('agents.activity.width')).toBe('576');

    // The width is the reader's for the next task; the pane still starts closed.
    cleanup();
    page = renderPage();
    expect(page.activity()).not.toBeInTheDocument();
    page.showActivity();
    expect(pane()).toBe('576px');
    expect(seam()).toHaveAttribute('aria-valuenow', '576');
  });

  it('opens as a sheet on a narrow page', async () => {
    wide = false;
    const page = renderPage();
    expect(screen.queryByRole('dialog', { name: 'To-dos pane' })).not.toBeInTheDocument();

    page.showActivity();
    const sheet = screen.getByRole('dialog', { name: 'To-dos pane' });
    expect(sheet).toHaveAttribute('aria-modal', 'true');
    await waitFor(() => expect(sheet).toHaveFocus());
    fireEvent.keyDown(sheet, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: 'To-dos pane' })).not.toBeInTheDocument();
  });
});
