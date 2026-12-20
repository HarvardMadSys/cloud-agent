// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentJob } from '@/components/features/agents/types';
import { useConversationReadState } from '@/components/features/agents/sidebar/useConversationReadState';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
const fixture = vi.hoisted(() => ({
  id: 'job-a',
  loading: false,
  job: null as AgentJob | null,
  error: null as string | null,
  reload: vi.fn(),
  options: undefined as { onNewerTurn?: (jobId: string) => void } | undefined,
}));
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
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'reader' } } }),
}));
vi.mock('@/components/features/agents/useAgentJobs', () => ({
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
vi.mock('@/components/features/agents/JobDetail', () => ({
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
  fixture.id = 'job-a';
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
    expect(screen.getByText('Loading job…')).toBeInTheDocument();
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
    fixture.id = 'job-b';
    fixture.loading = true;
    view.rerender(<AgentJobPage />);
    expect(screen.queryByText('Loading job…')).not.toBeInTheDocument();
    expect(screen.getByText('Open conversation')).toBe(conversation);

    fixture.job = { ...completed, id: 'job-b', turnNo: 2, state: 'queued' };
    fixture.loading = false;
    view.rerender(<AgentJobPage />);
    expect(screen.getByText('Open conversation')).toBe(conversation);

    fixture.id = completed.id;
    fixture.loading = true;
    view.rerender(<AgentJobPage />);
    expect(screen.queryByText('Loading job…')).not.toBeInTheDocument();
    fixture.job = completed;
    fixture.loading = false;
    view.rerender(<AgentJobPage />);
    expect(screen.getByText('Open conversation')).toBe(conversation);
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
    fixture.job = null;
    fixture.error = 'No such agent job: job-a';
    page();
    expect(await screen.findByRole('heading', { name: '无法加载此任务' })).toBeInTheDocument();
    expect(screen.getByText('No such agent job: job-a')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    expect(fixture.reload).toHaveBeenCalledOnce();
    expect(screen.getByRole('link', { name: '返回 Agents' })).toHaveAttribute('href', '/');
  });

  it('says a task that is not there was not found', async () => {
    fixture.job = null;
    page();
    expect(await screen.findByRole('heading', { name: '未找到此任务' })).toBeInTheDocument();
    expect(screen.getByText('它可能已被清理，或者链接已过期。')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '返回 Agents' })).toHaveAttribute('href', '/');
  });
});
