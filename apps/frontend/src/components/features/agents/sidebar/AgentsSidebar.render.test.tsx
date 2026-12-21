// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentJobApi, AgentProjectApi } from '@/lib/api/agents';
import { jobRow } from '@/test/agentJobs';
import { QUIET_MS, readAnswered, readFailed } from '@/lib/api/serverReach';
import { APIError } from '@/lib/utils/errors';

const mocks = vi.hoisted(() => ({
  listAgentJobs: vi.fn(),
  listAgentConversations: vi.fn(),
  listAgentProjects: vi.fn(),
  pinAgentJob: vi.fn(),
  unpinAgentJob: vi.fn(),
}));

// The account menu loads the profile and has its own tests.
vi.mock('./AccountMenu', () => ({ AccountMenu: () => <div data-testid="account-menu" /> }));

vi.mock('next/navigation', () => ({
  usePathname: () => '/',
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));

vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  return {
    useAuth: () => ({ state: { user: { id: 'ada', user_name: 'Ada', email: 'ada@example.com' } } }),
    useT: () => (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
      translate('en', key, vars),
  };
});

vi.mock('@/lib/api/agents', () => ({
  archiveAgentJob: vi.fn(),
  getAgentJob: vi.fn(),
  getAgentJobFiles: vi.fn(),
  getAgentJobThread: vi.fn(),
  listAgentConversations: mocks.listAgentConversations,
  listAgentProjects: mocks.listAgentProjects,
  pinAgentJob: mocks.pinAgentJob,
  streamAgentJob: vi.fn(),
  unpinAgentJob: mocks.unpinAgentJob,
}));

vi.mock('@/lib/api/agents/readReceipts', () => ({
  listAgentReadReceipts: vi.fn(async () => ({ user_id: 'ada', receipts: [], next_cursor: null })),
  saveAgentReadReceipts: vi.fn(async () => ({ user_id: 'ada', receipts: [], next_cursor: null })),
}));
import { AgentsSidebar, SIDEBAR_WIDTH_STORAGE_KEY } from './AgentsSidebar';

function apiJob(overrides: Partial<AgentJobApi> = {}): AgentJobApi {
  return jobRow({
    id: 'job-1',
    thread_id: 'thread-1',
    turn_no: 1,
    repo: 'murphy/hybridInference',
    task_prompt: 'Explain this repo',
    runtime: 'claude-code',
    model: 'glm-5.1',
    state: 'succeeded',
    created_at: '2026-07-29T10:00:00Z',
    ...overrides,
  });
}

function apiProject(overrides: Partial<AgentProjectApi> = {}): AgentProjectApi {
  return {
    repo: 'murphy/hybridInference',
    task_count: 1,
    active_count: 0,
    last_activity_at: '2026-07-29T10:00:00Z',
    ...overrides,
  };
}

describe('AgentsSidebar layout', () => {
  beforeEach(() => {
    localStorage.clear();
    mocks.listAgentConversations.mockImplementation(
      async (options: { repo?: string; pinned?: boolean } = {}) => {
        const jobs: AgentJobApi[] = await mocks.listAgentJobs(
          options.repo ? 200 : 50,
          false,
          options.repo,
        );
        return {
          conversations: jobs
            .filter(
              (job) => options.pinned === undefined || Boolean(job.pinned_at) === options.pinned,
            )
            .map((job) => ({
              job,
              title: job.task_prompt,
              archived: false,
              last_activity_at: job.created_at,
            })),
          next_cursor: null,
        };
      },
    );
    window.innerWidth = 1400;
    mocks.listAgentJobs.mockResolvedValue([]);
    mocks.listAgentProjects.mockResolvedValue([]);
    mocks.pinAgentJob.mockResolvedValue({
      thread_id: 'thread-1',
      pinned: true,
      pinned_at: '2026-07-29T12:00:00Z',
    });
    mocks.unpinAgentJob.mockResolvedValue({
      thread_id: 'thread-1',
      pinned: false,
      pinned_at: null,
    });
  });

  afterEach(() => {
    cleanup();
    vi.resetAllMocks();
  });

  it('renders at the remembered width, ends with the account menu, and resizes from the seam', async () => {
    render(<AgentsSidebar />);
    await waitFor(() => expect(screen.getByText('No tasks yet.')).toBeInTheDocument());

    const sidebar = document.getElementById('agents-sidebar')!;
    expect(sidebar).toHaveStyle({ width: '288px' });

    // The account menu closes the list, in place of separate settings and documentation links.
    const archived = within(sidebar).getByRole('link', { name: 'Archived' });
    const account = within(sidebar).getByTestId('account-menu');
    expect(
      archived.compareDocumentPosition(account) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(screen.queryByRole('link', { name: 'My settings' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Documentation' })).not.toBeInTheDocument();

    const seam = screen.getByRole('separator', { name: 'Resize task list' });
    expect(seam).toHaveAttribute('aria-controls', 'agents-sidebar');
    fireEvent.pointerDown(seam, { button: 0, clientX: 288 });
    fireEvent.pointerMove(window, { clientX: 360 });
    fireEvent.pointerUp(window, { clientX: 360 });

    expect(sidebar).toHaveStyle({ width: '360px' });
    expect(localStorage.getItem(SIDEBAR_WIDTH_STORAGE_KEY)).toBe('360');
  });

  it('says the projects did not load, with a space before Retry, when the server refused', async () => {
    mocks.listAgentProjects
      .mockRejectedValueOnce(new APIError('SERVER_ERROR', 'HTTP 500', 500))
      .mockResolvedValue([]);
    render(<AgentsSidebar />);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(/^Could not load projects\. Retry$/);
    fireEvent.click(within(alert).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });

  it('shows no error of its own, and is still loading, while the server does not answer', async () => {
    mocks.listAgentProjects.mockRejectedValue(new APIError('NETWORK_ERROR', 'Failed to fetch'));
    mocks.listAgentConversations.mockRejectedValue(
      new APIError('SERVICE_UNAVAILABLE', 'HTTP 502', 502),
    );
    render(<AgentsSidebar />);
    await waitFor(() => expect(mocks.listAgentProjects).toHaveBeenCalled());
    await waitFor(() => expect(mocks.listAgentConversations).toHaveBeenCalled());
    expect(await screen.findByText('Loading…')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByText('No tasks yet.')).not.toBeInTheDocument();
  });

  it('dims the list in place while the shell says it is reconnecting', async () => {
    render(<AgentsSidebar />);
    await waitFor(() => expect(screen.getByText('No tasks yet.')).toBeInTheDocument());
    const sidebar = document.getElementById('agents-sidebar')!;
    const width = sidebar.style.width;
    expect(sidebar).not.toHaveClass('opacity-60');
    vi.useFakeTimers();
    try {
      act(() => {
        readFailed(new APIError('NETWORK_ERROR', 'Failed to fetch'));
        vi.advanceTimersByTime(QUIET_MS);
      });
      expect(sidebar).toHaveClass('opacity-60', 'motion-reduce:transition-none', 'z-20');
      expect(sidebar.style.width).toBe(width);
      act(() => readAnswered());
      expect(sidebar).not.toHaveClass('opacity-60');
      expect(sidebar).not.toHaveClass('z-20');
    } finally {
      vi.useRealTimers();
    }
  });

  it('renders neither the list nor its seam when collapsed', () => {
    render(<AgentsSidebar collapsed />);

    expect(document.getElementById('agents-sidebar')).not.toBeInTheDocument();
    expect(screen.queryByRole('separator', { name: 'Resize task list' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'New task' })).not.toBeInTheDocument();
  });
});

describe('AgentsSidebar project tree', () => {
  beforeEach(() => {
    localStorage.clear();
    mocks.listAgentConversations.mockImplementation(
      async (options: { repo?: string; pinned?: boolean } = {}) => {
        const jobs: AgentJobApi[] = await mocks.listAgentJobs(
          options.repo ? 200 : 50,
          false,
          options.repo,
        );
        return {
          conversations: jobs
            .filter(
              (job) => options.pinned === undefined || Boolean(job.pinned_at) === options.pinned,
            )
            .map((job) => ({
              job,
              title: job.task_prompt,
              archived: false,
              last_activity_at: job.created_at,
            })),
          next_cursor: null,
        };
      },
    );
    window.innerWidth = 1400;
    mocks.listAgentProjects.mockResolvedValue([
      apiProject({ task_count: 2, active_count: 1 }),
      apiProject({
        repo: 'murphy/sglang',
        task_count: 1,
        last_activity_at: '2026-06-01T10:00:00Z',
      }),
    ]);
    mocks.pinAgentJob.mockResolvedValue({
      thread_id: 'hi-1',
      pinned: true,
      pinned_at: '2026-07-29T12:00:00Z',
    });
    mocks.unpinAgentJob.mockResolvedValue({
      thread_id: 'hi-2',
      pinned: false,
      pinned_at: null,
    });
    // The shared page is newest-first across every project, so the quiet one
    // has nothing in it — exactly the case a folder must survive.
    mocks.listAgentJobs.mockImplementation(
      async (_limit?: number, _archived?: boolean, repo?: string) => {
        if (repo === 'murphy/sglang') {
          return [
            apiJob({
              id: 'sg-1',
              thread_id: 'sg',
              repo: 'murphy/sglang',
              task_prompt: 'Profile the scheduler',
              created_at: '2026-06-01T10:00:00Z',
            }),
          ];
        }
        if (repo && repo !== 'murphy/hybridInference') return [];
        return [
          apiJob({ id: 'hi-1', thread_id: 'hi-1', task_prompt: 'Explain this repo' }),
          apiJob({
            id: 'hi-2',
            thread_id: 'hi-2',
            task_prompt: 'Add Git terminal',
            state: 'running',
            created_at: '2026-07-29T11:00:00Z',
            pinned_at: '2026-07-29T12:00:00Z',
          }),
        ];
      },
    );
  });

  afterEach(() => {
    cleanup();
    vi.resetAllMocks();
  });

  it('groups tasks under project folders, opens the most recent one, and offers each its own new-task link', async () => {
    render(<AgentsSidebar />);

    await waitFor(() =>
      expect(screen.getByRole('button', { name: /hybridInference/ })).toBeInTheDocument(),
    );
    const project = screen.getByRole('button', { name: /hybridInference/ });
    expect(project).toHaveAttribute('aria-expanded', 'true');
    expect(project).toHaveAttribute('title', 'murphy/hybridInference');
    expect(screen.getByText('Add Git terminal')).toBeInTheDocument();

    const newTask = screen.getByRole('link', { name: 'New task in hybridInference' });
    expect(newTask).toHaveAttribute('href', '/?repo=murphy%2FhybridInference');
    expect(project).not.toContainElement(newTask);

    // The quiet project is a folder of its own, closed, with its rows unloaded.
    const quiet = screen.getByRole('button', { name: /sglang/ });
    expect(quiet).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('Profile the scheduler')).not.toBeInTheDocument();
  });

  it('loads a quiet project only once its folder is opened, and remembers that', async () => {
    render(<AgentsSidebar />);
    await waitFor(() => expect(screen.getByRole('button', { name: /sglang/ })).toBeInTheDocument());
    expect(mocks.listAgentJobs).not.toHaveBeenCalledWith(
      expect.anything(),
      expect.anything(),
      'murphy/sglang',
    );

    fireEvent.click(screen.getByRole('button', { name: /sglang/ }));

    await waitFor(() => expect(screen.getByText('Profile the scheduler')).toBeInTheDocument());
    expect(mocks.listAgentJobs).toHaveBeenCalledWith(200, false, 'murphy/sglang');
    expect(
      JSON.parse(localStorage.getItem('agents.sidebar.navigation.ada') ?? '{}').expanded,
    ).toMatchObject({
      'murphy/sglang': true,
    });
  });

  it('marks a closed folder that is hiding live work', async () => {
    render(<AgentsSidebar />);
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /hybridInference/ })).toBeInTheDocument(),
    );

    fireEvent.click(screen.getByRole('button', { name: /hybridInference/ }));

    await waitFor(() => expect(screen.getByLabelText('1 running or queued')).toBeInTheDocument());
    expect(
      within(screen.getByRole('region', { name: 'Pinned' })).getByText('Add Git terminal'),
    ).toBeInTheDocument();
    expect(screen.queryByText('Explain this repo')).not.toBeInTheDocument();
  });

  it('renders pinned state and refreshes jobs and projects after pin changes', async () => {
    render(<AgentsSidebar />);
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Unpin Add Git terminal' })).toBeInTheDocument(),
    );

    const unpin = screen.getByRole('button', { name: 'Unpin Add Git terminal' });
    expect(unpin).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(unpin);

    await waitFor(() => expect(mocks.unpinAgentJob).toHaveBeenCalledWith('hi-2'));
    await waitFor(() => expect(mocks.listAgentJobs.mock.calls.length).toBeGreaterThan(1));
    expect(mocks.listAgentJobs).toHaveBeenCalledWith(200, false, 'murphy/hybridInference');
    expect(mocks.listAgentProjects.mock.calls.length).toBeGreaterThan(1);

    const pin = screen.getByRole('button', { name: 'Pin Explain this repo' });
    expect(pin).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(pin);
    await waitFor(() => expect(mocks.pinAgentJob).toHaveBeenCalledWith('hi-1'));
  });
});
