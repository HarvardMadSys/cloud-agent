// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentJob } from '@/components/features/agents/types';
import { useConversationReadState } from '@/components/features/agents/sidebar/useConversationReadState';
import { showTurn } from '@/components/features/agents/conversation/turnAddress';
import { openTask, resetTaskOpenings } from '@/components/features/agents/taskOpening';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
const fixture = vi.hoisted(() => ({
  id: 'job-a',
  user: 'reader',
  loading: false,
  job: null as AgentJob | null,
  error: null as string | null,
  reload: vi.fn(),
  options: undefined as { onNewerTurn?: (jobId: string) => void } | undefined,
}));
/** The page moves its address to another turn of its conversation, as `useAgentJob` asks. */
function moveToTurn(jobId: string) {
  window.history.replaceState(null, '', `/${fixture.id}`);
  showTurn(jobId, fixture.id);
  fixture.id = jobId;
}
vi.mock('@/lib/api/agents/readReceipts', () => ({
  listAgentReadReceipts: vi.fn(async () => ({
    user_id: 'reader',
    receipts: [],
    next_cursor: null,
  })),
  saveAgentReadReceipts: vi.fn(async () => ({
    user_id: 'reader',
    receipts: [],
    next_cursor: null,
  })),
}));
vi.mock('next/navigation', () => ({ usePathname: () => `/${fixture.id}` }));
vi.mock('@/components/providers', async () => ({
  useAuth: () => ({ state: { user: { id: fixture.user } } }),
  // A task opened by Run draws its first message as the transcript does.
  useT: (await import('@/components/providers/LocaleProvider')).useT,
}));
vi.mock('@/components/features/agents/useAgentJob', () => ({
  useAgentJob: (_jobId: string, options?: { onNewerTurn?: (jobId: string) => void }) => {
    fixture.options = options;
    return {
      job: fixture.job,
      loading: fixture.loading,
      error: fixture.error,
      events: [],
      reload: fixture.reload,
    };
  },
}));
vi.mock('@/components/features/agents/job-detail/JobDetail', () => ({
  JobDetail: () => <div>Open conversation</div>,
}));
import AgentJobPage from './page';
const completed = {
  id: 'job-a',
  threadId: 'thread-a',
  state: 'done',
  currentAttemptId: 3,
  turnNo: 1,
  events: [] as AgentJob['events'],
} as AgentJob;
function ReadStatus() {
  const { isUnread } = useConversationReadState('reader');
  return (
    <span>
      {isUnread({
        key: 'thread-a',
        job: completed,
        jobIds: ['job-a'],
        archived: false,
        lastActivityAt: null,
      })
        ? 'Unread'
        : 'Read'}
    </span>
  );
}
beforeEach(() => {
  localStorage.clear();
  resetTaskOpenings();
  fixture.id = 'job-a';
  fixture.user = 'reader';
  fixture.loading = false;
  fixture.error = null;
  fixture.reload.mockClear();
  fixture.job = { ...completed, state: 'running' };
});
afterEach(cleanup);
describe('viewed completion receipt', () => {
  it('marks a live completion read without any sidebar row mounted', async () => {
    const { rerender } = render(
      <>
        <ReadStatus />
        <AgentJobPage />
      </>,
    );
    expect(screen.getByText('Unread')).toBeInTheDocument();
    fixture.job = completed;
    rerender(
      <>
        <ReadStatus />
        <AgentJobPage />
      </>,
    );
    await waitFor(() => expect(screen.getByText('Read')).toBeInTheDocument());
  });
  it('does not acknowledge the previous task retained during navigation', async () => {
    fixture.id = 'job-b';
    fixture.job = completed;
    fixture.loading = true;
    render(
      <>
        <ReadStatus />
        <AgentJobPage />
      </>,
    );
    expect(screen.getByText('Unread')).toBeInTheDocument();
  });
});

describe('follow-up loading', () => {
  it('retains a mounted conversation when a background reload fails and offers a local retry', () => {
    fixture.job = completed;
    const view = render(<AgentJobPage />);
    const conversation = screen.getByText('Open conversation');
    fixture.error = 'Network failure';
    view.rerender(<AgentJobPage />);
    expect(screen.getByText('Open conversation')).toBe(conversation);
    expect(
      screen.getByText('Refresh failed — showing the last successful read.'),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(fixture.reload).toHaveBeenCalledOnce();
  });

  it('only shows the full loading screen when no conversation has loaded', () => {
    fixture.job = null;
    fixture.loading = true;
    render(<AgentJobPage />);
    expect(screen.getByText('Loading task…')).toBeInTheDocument();
  });

  it('opens the newest turn in place of an earlier one, keeping the query', () => {
    window.history.replaceState(null, '', '/job-a?view=context#latest');
    const length = window.history.length;
    render(<AgentJobPage />);

    // The hook found that the conversation has moved past the turn the address
    // names, for instance a bookmark taken before a follow-up.
    fixture.options?.onNewerTurn?.('job-b');

    expect(window.location.pathname).toBe('/job-b');
    expect(window.location.search).toBe('?view=context');
    expect(window.location.hash).toBe('#latest');
    // Replaced, not added: Back leaves the conversation.
    expect(window.history.length).toBe(length);
  });

  it('keeps the mounted conversation through a slow next-turn fetch and Back', () => {
    fixture.job = completed;
    const view = render(<AgentJobPage />);
    const conversation = screen.getByText('Open conversation');
    moveToTurn('job-b');
    fixture.loading = true;
    view.rerender(<AgentJobPage />);
    expect(screen.queryByText('Loading task…')).not.toBeInTheDocument();
    expect(screen.getByText('Open conversation')).toBe(conversation);

    fixture.job = { ...completed, id: 'job-b', turnNo: 2, state: 'queued' };
    fixture.loading = false;
    view.rerender(<AgentJobPage />);
    expect(screen.getByText('Open conversation')).toBe(conversation);

    fixture.id = completed.id;
    fixture.loading = true;
    view.rerender(<AgentJobPage />);
    expect(screen.queryByText('Loading task…')).not.toBeInTheDocument();
    fixture.job = completed;
    fixture.loading = false;
    view.rerender(<AgentJobPage />);
    expect(screen.getByText('Open conversation')).toBe(conversation);
  });
});

describe('opening another task', () => {
  it('takes the conversation it leaves off the screen at the click, naming the task being opened', () => {
    fixture.job = completed;
    render(<AgentJobPage />);
    expect(screen.getByText('Open conversation')).toBeInTheDocument();

    // A sidebar row was clicked; the route has not answered yet.
    act(() => openTask({ jobId: 'job-b', title: 'Other task', repo: 'owner/repo' }));

    expect(screen.queryByText('Open conversation')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1, name: 'Other task' })).toBeInTheDocument();
    expect(screen.getByText('owner/repo')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Loading task…');
    // Nothing takes text until the task has loaded.
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(document.title).toContain('Other task');
  });

  it('shows the opened task and its first message while it loads, then its conversation', () => {
    openTask({ jobId: 'job-a', title: 'Fix the flaky test', prompt: 'Fix the flaky test' });
    fixture.job = null;
    fixture.loading = true;
    const view = render(<AgentJobPage />);
    expect(
      screen.getByRole('heading', { level: 1, name: 'Fix the flaky test' }),
    ).toBeInTheDocument();
    expect(screen.getAllByText('Fix the flaky test')).toHaveLength(2);

    // The address named an earlier turn, and the page moves on to the newest
    // without remounting (`showTurn`): the task keeps its name meanwhile.
    moveToTurn('job-b');
    view.rerender(<AgentJobPage />);
    expect(
      screen.getByRole('heading', { level: 1, name: 'Fix the flaky test' }),
    ).toBeInTheDocument();

    fixture.job = completed;
    fixture.loading = false;
    view.rerender(<AgentJobPage />);
    expect(screen.getByText('Open conversation')).toBeInTheDocument();

    // Read, it is forgotten: the task's next load names nothing it did not read.
    fixture.job = null;
    fixture.loading = true;
    view.rerender(<AgentJobPage />);
    expect(screen.queryByRole('heading', { level: 1 })).not.toBeInTheDocument();
    expect(screen.getByText('Loading task…')).toBeInTheDocument();
  });
});

describe('an address the page moved to another task', () => {
  it('starts that task’s page anew, with nothing of the one before', () => {
    fixture.job = completed;
    const view = render(<AgentJobPage />);
    const conversation = screen.getByText('Open conversation');
    fixture.id = 'job-c';
    fixture.job = { ...completed, id: 'job-c', title: 'Third task' };
    view.rerender(<AgentJobPage />);
    expect(screen.getByText('Open conversation')).not.toBe(conversation);
    expect(document.title).toContain('Third task');
    expect(fixture.options).toMatchObject({ keepShown: true });
  });

  it('keeps the conversation being left on screen for a task that shows at once', () => {
    fixture.job = completed;
    render(<AgentJobPage />);
    act(() => openTask({ jobId: 'job-c', title: 'Third task', shown: true }));
    expect(screen.getByText('Open conversation')).toBeInTheDocument();
    expect(screen.queryByText('Loading task…')).not.toBeInTheDocument();
  });

  it('reads the task again when the reader comes back before the page has left it', () => {
    fixture.job = completed;
    render(<AgentJobPage />);
    act(() => openTask({ jobId: 'job-c', title: 'Third task' }));
    expect(fixture.reload).not.toHaveBeenCalled();
    act(() => openTask({ jobId: 'job-a', title: 'First task' }));
    expect(screen.getByText('Open conversation')).toBeInTheDocument();
    expect(fixture.reload).toHaveBeenCalledOnce();
  });
});

describe('another account signed in from another tab', () => {
  it('starts the page anew, with nothing of the account before', () => {
    fixture.job = completed;
    const view = render(<AgentJobPage />);
    const conversation = screen.getByText('Open conversation');
    fixture.user = 'other-reader';
    view.rerender(<AgentJobPage />);
    expect(screen.getByText('Open conversation')).not.toBe(conversation);
  });
});

describe('an address no task can have', () => {
  it.each([
    ['answered not found', null],
    ['could not be read', 'Network failure'],
  ])('says the page was not found when it %s', (_case, error) => {
    fixture.id = 'pricing';
    fixture.job = null;
    fixture.error = error;
    render(<AgentJobPage />);
    expect(screen.getByRole('heading', { name: 'Page not found' })).toBeInTheDocument();
    expect(document.title).toContain('Page not found');
    expect(screen.queryByText(/task not found|load this task/i)).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go to tasks' })).toHaveAttribute('href', '/');
  });
});

describe('in Chinese', () => {
  // Chinese loads on demand, and these tests read it synchronously.
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });
  beforeEach(() => localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN'));

  function page() {
    return render(
      <LocaleProvider>
        <AgentJobPage />
      </LocaleProvider>,
    );
  }

  it('says the task is loading', async () => {
    fixture.job = null;
    fixture.loading = true;
    page();
    expect(await screen.findByText('正在加载任务…')).toBeInTheDocument();
  });

  it('says the task could not be loaded, with the reason, a retry and a way back', async () => {
    fixture.id = 'ajob_a1';
    fixture.job = null;
    fixture.error = 'No such agent job: job-a';
    page();
    expect(await screen.findByRole('heading', { name: '无法加载此任务' })).toBeInTheDocument();
    expect(screen.getByText('No such agent job: job-a')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    expect(fixture.reload).toHaveBeenCalledOnce();
    expect(screen.getByRole('link', { name: '返回任务' })).toHaveAttribute('href', '/');
  });

  it('says a task that is not there was not found', async () => {
    fixture.id = 'ajob_a1';
    fixture.job = null;
    page();
    expect(await screen.findByRole('heading', { name: '未找到此任务' })).toBeInTheDocument();
    expect(screen.getByText('它可能已被清理，或者链接已过期。')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '返回任务' })).toHaveAttribute('href', '/');
  });
});
