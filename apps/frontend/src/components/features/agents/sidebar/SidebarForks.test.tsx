// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import {
  act,
  cleanup,
  createEvent,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import toast, { Toaster } from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { jobRow } from '@/test/agentJobs';
import { chooseRowAction } from '@/test/sidebarRows';

const api = vi.hoisted(() => ({
  list: vi.fn(),
  projects: vi.fn(),
  job: vi.fn(),
  thread: vi.fn(),
  archive: vi.fn(),
  restore: vi.fn(),
}));
const review = vi.hoisted(() => vi.fn());
const receipts = vi.hoisted(() => vi.fn());
const nav = vi.hoisted(() => ({ pathname: '/', search: '' }));
vi.mock('./AccountMenu', () => ({ AccountMenu: () => null }));
vi.mock('./useSessionReview', () => ({ useSessionReview: review }));
vi.mock('next/navigation', () => ({
  usePathname: () => nav.pathname,
  useSearchParams: () => new URLSearchParams(nav.search),
  useRouter: () => ({ replace: vi.fn(), prefetch: vi.fn() }),
}));
vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  return {
    useAuth: () => ({ state: { user: { id: 'owner' } } }),
    useT: () => (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
      translate('en', key, vars),
  };
});
vi.mock('@/lib/api/agents', () => ({
  listAgentConversations: api.list,
  listAgentProjects: api.projects,
  getAgentJob: api.job,
  getAgentJobThread: api.thread,
  archiveAgentJob: api.archive,
  restoreAgentJob: api.restore,
  pinAgentJob: vi.fn(),
  unpinAgentJob: vi.fn(),
}));
vi.mock('@/lib/api/agents/readReceipts', () => ({
  listAgentReadReceipts: receipts,
  saveAgentReadReceipts: vi.fn(async () => ({
    user_id: 'owner',
    receipts: [],
    next_cursor: null,
  })),
}));
import { AgentsSidebar } from './AgentsSidebar';
import { DEFAULT_PREFERENCES, sidebarPreferencesKey } from './sidebarPreferences';

type Row = Awaited<ReturnType<typeof import('@/lib/api/agents').listAgentConversations>>;
let clock = 60;
/** A task less recent than the ones made before it. */
function task(
  id: string,
  from: string | null = null,
  job: Parameters<typeof jobRow>[0] = {},
): Row['conversations'][number] {
  clock -= 1;
  return {
    job: jobRow({
      id,
      thread_id: id,
      repo: 'owner/repo',
      task_prompt: id,
      state: 'succeeded',
      conversation_state: 'idle',
      ...job,
    }),
    title: id,
    archived: false,
    last_activity_at: `2026-09-01T00:${String(clock).padStart(2, '0')}:00Z`,
    forked_from_thread_id: from,
  };
}
let listed: Row['conversations'] = [];
function remember(preferences: Partial<typeof DEFAULT_PREFERENCES>) {
  localStorage.setItem(
    sidebarPreferencesKey('owner'),
    JSON.stringify({ ...DEFAULT_PREFERENCES, ...preferences }),
  );
}
const remembered = () => JSON.parse(localStorage.getItem(sidebarPreferencesKey('owner'))!);

beforeEach(() => {
  clock = 60;
  nav.pathname = '/';
  nav.search = '';
  localStorage.clear();
  review.mockReturnValue(false);
  receipts.mockResolvedValue({ user_id: 'owner', receipts: [], next_cursor: null });
  listed = [task('root'), task('child', 'root'), task('grandchild', 'child'), task('other')];
  api.list.mockImplementation(async ({ pinned }: { pinned?: boolean }) => ({
    conversations: listed.filter((row) => Boolean(row.job.pinned_at) === Boolean(pinned)),
    next_cursor: null,
  }));
  api.projects.mockResolvedValue([
    { repo: 'owner/repo', task_count: 4, active_count: 0, last_activity_at: null },
  ]);
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const rowLink = (id: string) => document.querySelector<HTMLElement>(`a[href="/${id}"]`)!;
const order = () =>
  [...document.querySelectorAll('#agents-sidebar a[href]')]
    .map((link) => link.getAttribute('href')!.slice(1))
    .filter((id) => listed.some((row) => row.job.id === id));
const chevron = (id: string) => screen.getByRole('button', { name: `Forks of ${id}` });
function openGrandchild() {
  nav.pathname = '/grandchild';
  const { job } = listed[2];
  api.job.mockResolvedValue(job);
  api.thread.mockResolvedValue({
    thread_id: 'grandchild',
    title: 'grandchild',
    jobs: [job],
    messages: [],
    current_job_id: 'grandchild',
    forked_from: { job_id: 'child', thread_id: 'child', title: 'child' },
  });
}
async function shown() {
  render(<AgentsSidebar />);
  await screen.findByRole('link', { name: 'other' });
}

describe('forks under their tasks', () => {
  // jsdom drops `min()`, so the indent itself is measured in `e2e/sidebar-forks.spec.ts`.
  it('draws each fork under its task and says whose it is', async () => {
    await shown();
    expect(order()).toEqual(['root', 'child', 'grandchild', 'other']);
    expect(rowLink('root')).toHaveAccessibleName('root');
    expect(rowLink('child')).toHaveAccessibleName('child, a fork of root');
    expect(rowLink('grandchild')).toHaveAccessibleName('grandchild, a fork of child');
    expect(rowLink('child').querySelector('[aria-label="Fork"]')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Forks of grandchild' })).toBeNull();
  });

  it('keeps the mark on a fork whose task is not in the list, renamed or not', async () => {
    listed = [task('orphan', 'gone'), task('other')];
    await shown();
    expect(screen.getByRole('link', { name: 'orphan (Fork)' })).toBeInTheDocument();
    expect(rowLink('orphan').querySelector('[aria-label="Fork"]')).not.toBeNull();
  });

  it('brings the forks of an archived task to the top at once', async () => {
    await shown();
    act(() => announceAgentSessionsChanged({ threadIds: ['root'], archived: true }));
    expect(rowLink('root')).toBeNull();
    expect(order()).toEqual(['child', 'grandchild', 'other']);
    expect(rowLink('child')).toHaveAccessibleName('child (Fork)');
    expect(rowLink('grandchild')).toHaveAccessibleName('grandchild, a fork of child');
  });

  it.each([
    { id: 'root', without: ['child', 'grandchild', 'other'] },
    { id: 'child', without: ['root', 'other', 'grandchild'] },
    { id: 'grandchild', without: ['root', 'child', 'other'] },
  ])('puts $id back in its place in the family on Undo', async ({ id, without }) => {
    // Archived, it is out of the lists that are read; its forks still name it.
    const all = listed;
    let reads = 0;
    api.projects.mockImplementation(async () => [
      {
        repo: 'owner/repo',
        task_count: listed.length,
        active_count: 0,
        last_activity_at: null,
        refresh_token: `read-${(reads += 1)}`,
        membership_token: 'members',
      },
    ]);
    const change = (archived: boolean) => async () => {
      listed = all.filter((row) => !archived || row.job.id !== id);
      announceAgentSessionsChanged({ threadIds: [id], archived });
    };
    api.archive.mockImplementation(change(true));
    api.restore.mockImplementation(change(false));
    // The toaster asks it about reduced motion.
    vi.stubGlobal('matchMedia', () => ({ matches: true }));
    render(
      <>
        <AgentsSidebar />
        <Toaster toastOptions={{ removeDelay: 0 }} />
      </>,
    );
    await screen.findByRole('link', { name: 'other' });
    chooseRowAction(id, 'Archive task');
    const undo = await screen.findByRole('button', { name: 'Undo' });
    await waitFor(() => expect(order().sort()).toEqual([...without].sort()));
    fireEvent.click(undo);
    await waitFor(() => expect(order()).toEqual(['root', 'child', 'grandchild', 'other']));
    expect(rowLink('child')).toHaveAccessibleName('child, a fork of root');
    expect(rowLink('grandchild')).toHaveAccessibleName('grandchild, a fork of child');
    act(() => toast.remove());
    vi.unstubAllGlobals();
  });

  it('nests in the one flat list, and leaves the pinned rows flat', async () => {
    remember({ group: 'flat' });
    listed = [
      task('root', null, { pinned_at: '2026-09-01T00:00:00Z' }),
      task('pinned-fork', 'root', { pinned_at: '2026-09-02T00:00:00Z' }),
      task('child', 'root'),
      task('grandchild', 'child'),
      task('other'),
    ];
    render(<AgentsSidebar />);
    await screen.findByRole('link', { name: /^other/ });
    await screen.findByRole('link', { name: /^pinned-fork/ });
    expect(order()).toEqual(['pinned-fork', 'root', 'child', 'grandchild', 'other']);
    expect(rowLink('pinned-fork')).toHaveAccessibleName('pinned-fork (Fork) · owner/repo');
    expect(rowLink('child')).toHaveAccessibleName('child (Fork) · owner/repo');
    expect(rowLink('grandchild')).toHaveAccessibleName('grandchild, a fork of child · owner/repo');
    expect(screen.queryByRole('button', { name: 'Forks of root' })).toBeNull();
  });
});

describe('folding a family', () => {
  it('hides every fork below the task, and remembers it', async () => {
    await shown();
    expect(chevron('root')).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(chevron('root'));
    expect(chevron('root')).toHaveAttribute('aria-expanded', 'false');
    expect(order()).toEqual(['root', 'other']);
    expect(remembered().foldedForks).toEqual(['root']);
    cleanup();
    await shown();
    expect(order()).toEqual(['root', 'other']);
    fireEvent.click(chevron('root'));
    expect(order()).toEqual(['root', 'child', 'grandchild', 'other']);
    expect(remembered().foldedForks).toEqual([]);
  });

  it('shows on the folded row what its forks are doing, the most pressing first', async () => {
    remember({ foldedForks: ['root'] });
    listed = [
      task('root'),
      task('queued', 'root', { state: 'queued', conversation_state: 'queued' }),
      task('grandchild', 'queued', { state: 'running', conversation_state: 'running' }),
      task('other'),
    ];
    await shown();
    expect(rowLink('root')).toHaveAccessibleDescription(
      /^A fork is running\. This task: Unread result\. Done/,
    );
    expect(chevron('root')).toHaveAccessibleDescription(/^A fork is running/);
    review.mockImplementation((job: { id: string }) => job.id === 'grandchild');
    act(() => announceAgentSessionsChanged({ threadIds: ['other'], title: 'other' }));
    expect(rowLink('root')).toHaveAccessibleDescription(/^A fork is waiting for your answer/);
    // The row's tooltip says it too: with a mouse, the row's buttons cover the mark.
    expect(rowLink('root').title).toMatch(/\nA fork is waiting for your answer\. This task: /);
    fireEvent.click(chevron('root'));
    expect(rowLink('root')).toHaveAccessibleDescription(/^Unread result\. Done/);
  });

  it('keeps its own run over a fork that is only queued', async () => {
    remember({ foldedForks: ['root'] });
    listed = [
      task('root', null, { state: 'running', conversation_state: 'running' }),
      task('child', 'root', { state: 'queued', conversation_state: 'queued' }),
      task('other'),
    ];
    await shown();
    expect(rowLink('root')).toHaveAccessibleDescription(/^Running/);
  });

  it('shows on the folded row that a fork has a result to read', async () => {
    remember({ foldedForks: ['root'] });
    const at = { state: 'succeeded', conversation_state: 'idle' } as const;
    receipts.mockResolvedValue({
      user_id: 'owner',
      receipts: ['root', 'other'].map((id) => ({
        job_id: id,
        thread_id: id,
        turn_no: 1,
        attempt_id: null,
      })),
      next_cursor: null,
    });
    listed = [
      task('root', null, at),
      task('failed', 'root', { state: 'failed', conversation_state: 'failed' }),
      task('running', 'root', { state: 'running', conversation_state: 'running' }),
      task('other', null, at),
    ];
    await shown();
    await waitFor(() =>
      expect(within(rowLink('root')).getByTitle(/A fork has an unread result/)).toHaveAttribute(
        'data-mark',
        'unread',
      ),
    );
    expect(rowLink('root')).toHaveAccessibleDescription(
      /^A fork is running\. A fork has an unread result\. This task: Done/,
    );
    expect(within(rowLink('other')).queryByTitle(/unread/)).toBeNull();
    // Unfolding reads nothing: the dot goes to the fork's own row.
    fireEvent.click(chevron('root'));
    expect(within(rowLink('root')).queryByTitle(/unread/)).toBeNull();
    expect(within(rowLink('failed')).getByTitle(/^Unread result\. Failed/)).toHaveAttribute(
      'data-mark',
      'failed',
    );
  });

  it('unfolds for the task that is opened, and lets the reader fold it again', async () => {
    remember({ foldedForks: ['root', 'child'] });
    openGrandchild();
    await shown();
    expect(
      await screen.findByRole('link', { name: 'grandchild, a fork of child' }),
    ).toHaveAttribute('aria-current', 'page');
    expect(remembered().foldedForks).toEqual([]);
    fireEvent.click(chevron('root'));
    expect(order()).toEqual(['root', 'other']);
  });

  it('stays as the reader folded it through a search and another grouping', async () => {
    openGrandchild();
    await shown();
    await screen.findByRole('link', { name: 'grandchild, a fork of child' });
    fireEvent.click(chevron('root'));
    expect(order()).toEqual(['root', 'other']);

    fireEvent.click(screen.getByRole('button', { name: 'Search and filter tasks' }));
    const input = screen.getByLabelText('Search tasks');
    fireEvent.change(input, { target: { value: 'other' } });
    await waitFor(() => expect(screen.queryByRole('button', { name: 'repo' })).toBeNull());
    fireEvent.change(input, { target: { value: '' } });
    await waitFor(() => expect(chevron('root')).toBeInTheDocument());
    await waitFor(() => expect(order()).toEqual(['root', 'other']));

    for (const [grouping, name] of [
      ['In one list', 'root · owner/repo'],
      ['Project', 'root'],
    ]) {
      fireEvent.click(screen.getByRole('button', { name: 'View options' }));
      fireEvent.click(screen.getByRole('menuitemradio', { name: grouping }));
      await waitFor(() => expect(rowLink('root')).toHaveAccessibleName(name));
      await waitFor(() => expect(order()).toEqual(['root', 'other']));
    }
    expect(remembered().foldedForks).toEqual(['root']);
  });

  it.each(['project', 'flat'] as const)(
    'reads nothing for a hidden fork while the sidebar is collapsed, and stays folded (%s)',
    async (group) => {
      remember({ foldedForks: ['root'], group });
      listed[1] = task('child', 'root', { state: 'running', conversation_state: 'running' });
      const { rerender } = render(<AgentsSidebar />);
      await screen.findByRole('link', { name: /^other/ });
      const asked = () => review.mock.calls.filter(([job]) => job.id === 'child').length;
      expect(asked()).toBeGreaterThan(0);

      rerender(<AgentsSidebar collapsed />);
      expect(rowLink('root')).toBeNull();
      review.mockClear();
      act(() => announceAgentSessionsChanged({ threadIds: ['other'], title: 'Renamed' }));
      rerender(<AgentsSidebar collapsed />);
      expect(review).not.toHaveBeenCalled();

      rerender(<AgentsSidebar />);
      await waitFor(() => expect(order()).toEqual(['root', 'other']));
      expect(rowLink('root')).toHaveAccessibleDescription(/^A fork is running/);
      expect(asked()).toBeGreaterThan(0);
    },
  );

  it('unfolds again when the task is opened again', async () => {
    openGrandchild();
    const { rerender } = render(<AgentsSidebar />);
    await screen.findByRole('link', { name: 'grandchild, a fork of child' });
    fireEvent.click(chevron('root'));
    expect(order()).toEqual(['root', 'other']);
    nav.pathname = '/';
    rerender(<AgentsSidebar />);
    await waitFor(() =>
      expect(document.querySelector('a[aria-current="page"][href="/"]')).toBeTruthy(),
    );
    expect(order()).toEqual(['root', 'other']);
    nav.pathname = '/grandchild';
    rerender(<AgentsSidebar />);
    await waitFor(() => expect(order()).toEqual(['root', 'child', 'grandchild', 'other']));
  });

  it('leaves the remembered layout alone where a project is drawn before it is read', async () => {
    nav.search = 'repo=owner/repo';
    remember({ foldedForks: ['root'], addedProjects: ['owner/empty'] });
    await shown();
    expect(order()).toEqual(['root', 'other']);
    expect(remembered()).toMatchObject({ foldedForks: ['root'], addedProjects: ['owner/empty'] });
  });

  it('counts the rows drawn toward a project’s limit', async () => {
    remember({ foldedForks: ['root'] });
    listed = [
      task('root'),
      ...Array.from({ length: 5 }, (_, n) => task(`fork-${n}`, 'root')),
      ...Array.from({ length: 14 }, (_, n) => task(`task-${n}`)),
    ];
    render(<AgentsSidebar />);
    await screen.findByRole('link', { name: 'task-13' });
    expect(order()).toHaveLength(15);
    expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull();
    fireEvent.click(chevron('root'));
    expect(order()).toHaveLength(15);
    expect(order().slice(0, 7).at(-1)).toBe('task-0');
    fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
    expect(order()).toHaveLength(20);
  });
});

describe('ordering families by hand', () => {
  beforeEach(() =>
    remember({
      order: 'manual',
      manualInitialized: true,
      projects: ['owner/repo'],
      tasks: { 'repo:owner/repo': ['root', 'child', 'grandchild', 'twin', 'other'] },
    }),
  );
  const over = (element: HTMLElement, type: 'dragOver' | 'drop', clientY: number) => {
    const event = createEvent[type](element, { dataTransfer: { dropEffect: '' } });
    Object.defineProperty(event, 'clientY', { value: clientY });
    fireEvent(element, event);
  };
  const lift = (id: string) =>
    fireEvent.dragStart(rowLink(id).parentElement!, {
      dataTransfer: { setData: vi.fn(), clearData: vi.fn() },
    });

  it('moves a family as one, and marks a drop after it below its last fork', async () => {
    await shown();
    const root = rowLink('root').parentElement!;
    lift('other');
    over(root, 'dragOver', 5);
    expect(root).not.toHaveAttribute('data-drop-position');
    expect(rowLink('grandchild').parentElement).toHaveAttribute('data-drop-position', 'after');
    fireEvent.dragEnd(rowLink('other').parentElement!);
    fireEvent.keyDown(rowLink('root'), { key: 'ArrowDown', altKey: true });
    expect(order()).toEqual(['other', 'root', 'child', 'grandchild']);
  });

  it.each(['child', 'grandchild'])('takes a drop on its fork %s as one below it', async (fork) => {
    listed.push(task('last'));
    await shown();
    lift('last');
    const target = rowLink(fork).parentElement!;
    over(target, 'dragOver', 5);
    expect(target).not.toHaveAttribute('data-drop-position', 'before');
    expect(rowLink('grandchild').parentElement).toHaveAttribute('data-drop-position', 'after');
    over(target, 'drop', 5);
    expect(order()).toEqual(['root', 'child', 'grandchild', 'last', 'other']);
  });

  it('takes no drop on its own forks', async () => {
    await shown();
    lift('root');
    over(rowLink('grandchild').parentElement!, 'dragOver', 5);
    expect(document.querySelector('[data-drop-position]')).toBeNull();
    over(rowLink('grandchild').parentElement!, 'drop', 5);
    expect(order()).toEqual(['root', 'child', 'grandchild', 'other']);
  });

  it('keeps a fork among its siblings', async () => {
    listed.splice(3, 0, task('twin', 'root'));
    await shown();
    lift('child');
    over(rowLink('other').parentElement!, 'drop', 5);
    expect(order()).toEqual(['root', 'child', 'grandchild', 'twin', 'other']);
    fireEvent.keyDown(rowLink('child'), { key: 'ArrowDown', altKey: true });
    expect(order()).toEqual(['root', 'twin', 'child', 'grandchild', 'other']);
  });
});
