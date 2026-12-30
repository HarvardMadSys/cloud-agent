// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast, { Toaster } from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentConversationApi, AgentJobApi } from '@/lib/api/agents';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { jobRow } from '@/test/agentJobs';
import { expectReady, held } from '@/test/heldRequest';
import { chooseRowAction, openViewOptions } from '@/test/sidebarRows';

const api = vi.hoisted(() => ({
  list: vi.fn(),
  projects: vi.fn(),
  pin: vi.fn(),
  unpin: vi.fn(),
  get: vi.fn(),
  thread: vi.fn(),
  pathname: '/',
}));
// The account menu loads the profile and has its own tests.
vi.mock('./AccountMenu', () => ({ AccountMenu: () => <div data-testid="account-menu" /> }));

vi.mock('next/navigation', () => ({
  usePathname: () => api.pathname,
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: vi.fn(), prefetch: vi.fn() }),
}));
vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  return {
    useAuth: () => ({ state: { user: { id: 'pins-user' } } }),
    useT: () => (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
      translate('en', key, vars),
  };
});
vi.mock('@/lib/api/agents', () => ({
  listAgentConversations: api.list,
  listAgentProjects: api.projects,
  pinAgentJob: api.pin,
  unpinAgentJob: api.unpin,
  archiveAgentJob: vi.fn(),
  getAgentJob: api.get,
  getAgentJobThread: api.thread,
}));
vi.mock('@/lib/api/agents/readReceipts', () => ({
  listAgentReadReceipts: vi.fn(async () => ({
    user_id: 'pins-user',
    receipts: [],
    next_cursor: null,
  })),
  saveAgentReadReceipts: vi.fn(async () => ({
    user_id: 'pins-user',
    receipts: [],
    next_cursor: null,
  })),
}));
import { AgentsSidebar } from './AgentsSidebar';
import { DEFAULT_PREFERENCES, sidebarPreferencesKey } from './sidebarPreferences';

function conversation(id: string, repo: string, pinned: boolean): AgentConversationApi {
  return {
    job: jobRow({
      id,
      thread_id: id,
      repo,
      state: 'succeeded',
      task_prompt: id,
      pinned_at: pinned ? '2026-09-10T00:00:00Z' : null,
    }),
    title: id,
    archived: false,
    last_activity_at: '2026-09-10T00:00:00Z',
  };
}
/** For `waitFor`: the row titled `title` shows in the Pinned section. */
function pinned(title: string) {
  return () =>
    expect(screen.getByRole('region', { name: 'Pinned' })).toContainElement(
      screen.getByRole('link', { name: new RegExp(`^${title}`) }),
    );
}
const page = (
  <>
    <AgentsSidebar />
    <Toaster toastOptions={{ removeDelay: 0 }} />
  </>
);
let rows: AgentConversationApi[];
beforeEach(() => {
  // The toaster asks it about reduced motion.
  vi.stubGlobal('matchMedia', () => ({ matches: true }));
  localStorage.clear();
  api.pathname = '/';
  api.get.mockRejectedValue(new Error('No selection'));
  api.thread.mockResolvedValue(null);
  rows = [
    conversation('Pinned quiet task', 'owner/quiet', true),
    conversation('Regular task', 'owner/recent', false),
  ];
  api.projects.mockResolvedValue([
    { repo: 'owner/recent', task_count: 1, active_count: 0, last_activity_at: '2026-09-10' },
    { repo: 'owner/quiet', task_count: 1, active_count: 0, last_activity_at: '2026-01-01' },
  ]);
  api.list.mockImplementation(
    async ({ pinned, repo, q }: { pinned?: boolean; repo?: string; q?: string }) => ({
      conversations: rows
        .filter(
          (row) =>
            (pinned === undefined || Boolean(row.job.pinned_at) === pinned) &&
            (!repo || row.job.repo === repo) &&
            (!q || row.title.includes(q)),
        )
        .map((row) => ({ ...row, job: { ...row.job } })),
      next_cursor: null,
    }),
  );
  api.pin.mockImplementation(async (id: string) => {
    rows.find((row) => row.job.id === id)!.job.pinned_at = '2026-09-10T12:00:00Z';
    return { thread_id: id, pinned: true, pinned_at: '2026-09-10T12:00:00Z' };
  });
  api.unpin.mockImplementation(async (id: string) => {
    rows.find((row) => row.job.id === id)!.job.pinned_at = null;
    return { thread_id: id, pinned: false, pinned_at: null };
  });
});
afterEach(() => {
  act(() => toast.remove());
  cleanup();
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

describe('standalone pinned section', () => {
  it('shares manual pin order across projects and grouping modes', async () => {
    rows.push(conversation('Another pin', 'owner/recent', true));
    render(<AgentsSidebar />);
    await screen.findByRole('link', { name: /Another pin/ });
    openViewOptions();
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Manual' }));
    const order = () =>
      within(screen.getByRole('region', { name: 'Pinned' }))
        .getAllByRole('link')
        .map((link) => link.getAttribute('href'));
    expect(order()).toEqual(['/Pinned quiet task', '/Another pin']);
    fireEvent.keyDown(screen.getByRole('link', { name: /Another pin/ }), {
      key: 'ArrowUp',
      altKey: true,
    });
    expect(order()).toEqual(['/Another pin', '/Pinned quiet task']);
    expect(
      JSON.parse(localStorage.getItem(sidebarPreferencesKey('pins-user'))!).tasks.pinned,
    ).toEqual(['Another pin', 'Pinned quiet task']);
    openViewOptions();
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'In one list' }));
    expect(order()).toEqual(['/Another pin', '/Pinned quiet task']);
    openViewOptions();
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Project' }));
    expect(order()).toEqual(['/Another pin', '/Pinned quiet task']);
  });

  it('does not reinsert a selected task when its old detail resolves after pinning', async () => {
    api.pathname = '/Regular task';
    const oldJob = { ...rows[1].job };
    let resolveDetail!: (job: AgentJobApi) => void;
    api.get.mockImplementation(
      () =>
        new Promise<AgentJobApi>((resolve) => {
          resolveDetail = resolve;
        }),
    );
    render(<AgentsSidebar />);
    await screen.findByRole('button', { name: 'More actions for Regular task' });
    chooseRowAction('Regular task', 'Pin task');
    await waitFor(pinned('Regular task'));
    await act(async () => resolveDetail(oldJob));
    const selected = screen.getByRole('link', { name: /Regular task/ });
    expect(selected).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('region', { name: 'Pinned' })).toContainElement(selected);
    expect(screen.getAllByRole('link', { name: /Regular task/ })).toHaveLength(1);
    chooseRowAction('Regular task', 'Unpin task');
    await waitFor(() =>
      expect(document.getElementById('project-owner%2Frecent')).toContainElement(
        screen.getByRole('link', { name: 'Regular task' }),
      ),
    );
    expect(screen.getAllByRole('link', { name: /Regular task/ })).toHaveLength(1);
    expect(screen.getByRole('link', { name: 'Regular task' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });

  it('loads further pins independently of project history', async () => {
    rows = Array.from({ length: 51 }, (_, index) =>
      conversation(`Pin ${index + 1}`, 'owner/quiet', true),
    );
    api.list.mockImplementation(
      async ({ pinned, cursor }: { pinned?: boolean; cursor?: string }) => ({
        conversations: pinned ? rows.slice(cursor ? 50 : 0, cursor ? 51 : 50) : [],
        next_cursor: pinned && !cursor ? 'next-pins' : null,
      }),
    );
    render(<AgentsSidebar />);
    await screen.findByRole('link', { name: /^Pin 1 ·/ });
    expect(screen.queryByRole('link', { name: /Pin 51/ })).not.toBeInTheDocument();
    for (let index = 0; index < 3; index += 1)
      fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
    await screen.findByRole('link', { name: /Pin 51/ });
    expect(api.list).toHaveBeenCalledWith(
      expect.objectContaining({ pinned: true, cursor: 'next-pins' }),
      expect.any(AbortSignal),
    );
    expect(screen.getByTitle('owner/quiet')).toHaveAttribute('aria-expanded', 'false');
  });

  it('shows pins from collapsed projects above Projects exactly once', async () => {
    render(<AgentsSidebar />);
    const pinned = await screen.findByText('Pinned');
    const task = await screen.findByRole('link', { name: /Pinned quiet task/ });
    expect(
      pinned.compareDocumentPosition(screen.getByText('Projects')) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(screen.getByTitle('owner/quiet')).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(screen.getByTitle('owner/quiet'));
    await waitFor(() =>
      expect(api.list).toHaveBeenCalledWith(
        expect.objectContaining({ repo: 'owner/quiet', pinned: false }),
        expect.any(AbortSignal),
      ),
    );
    expect(screen.getAllByRole('link', { name: /Pinned quiet task/ })).toHaveLength(1);
    expect(document.getElementById('project-owner%2Fquiet')).not.toContainElement(task);
  });

  it('moves tasks on pin and unpin and removes the empty section', async () => {
    render(<AgentsSidebar />);
    await screen.findByRole('button', { name: 'More actions for Regular task' });
    chooseRowAction('Regular task', 'Pin task');
    await waitFor(pinned('Regular task'));
    expect(document.getElementById('project-owner%2Frecent')).not.toContainElement(
      screen.getByRole('link', { name: /Regular task/ }),
    );
    chooseRowAction('Regular task', 'Unpin task');
    await waitFor(() =>
      expect(
        within(document.getElementById('project-owner%2Frecent')!).getByRole('link', {
          name: 'Regular task',
        }),
      ).toBeInTheDocument(),
    );
    chooseRowAction('Pinned quiet task', 'Unpin task');
    await waitFor(() =>
      expect(screen.queryByText('Pinned', { exact: true })).not.toBeInTheDocument(),
    );
    fireEvent.click(screen.getByTitle('owner/quiet'));
    await waitFor(() =>
      expect(document.getElementById('project-owner%2Fquiet')).toContainElement(
        screen.getByRole('link', { name: 'Pinned quiet task' }),
      ),
    );
  });

  it.each([
    { item: 'Pin task', failure: 'Could not pin the task.' },
    { item: 'Unpin task', failure: 'Could not unpin the task.' },
  ] as const)(
    'holds each of two rows until its own $item is answered, and names the one that failed',
    async ({ item, failure }) => {
      const pins = item === 'Pin task';
      rows = ['First task', 'Second task'].map((id) => conversation(id, 'owner/recent', !pins));
      const [first, second] = [held<unknown>(), held<unknown>()];
      const request = pins ? api.pin : api.unpin;
      request.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
      render(page);
      await screen.findByRole('link', { name: /First task/ });
      const more = (title: string) =>
        screen.getByRole('button', { name: `More actions for ${title}` });
      chooseRowAction('First task', item);
      chooseRowAction('Second task', item);
      expect(more('First task')).toHaveAttribute('aria-disabled', 'true');
      expect(more('Second task')).toHaveAttribute('aria-disabled', 'true');

      // The service gives no reason of its own.
      await first.refuse(new Error(''));
      expectReady(more('First task'));
      expect(more('Second task')).toHaveAttribute('aria-disabled', 'true');
      const notice = screen.getByText(failure).closest('[role="alert"]');
      expect(notice).toHaveTextContent(`${failure}First taskRetry`);

      const pinned_at = pins ? '2026-09-10T12:00:00Z' : null;
      rows[1].job.pinned_at = pinned_at;
      await second.answer({ pinned_at });
      await waitFor(() => expectReady(more('Second task')));
      expect(screen.queryByRole('region', { name: 'Pinned' })?.textContent ?? '').toContain(
        pins ? 'Second task' : 'First task',
      );
    },
  );

  it('gives focus back to the row after a Retry that was clicked and refused', async () => {
    api.pin
      .mockRejectedValueOnce(new Error('refused'))
      .mockRejectedValueOnce(new Error('refused again'));
    render(page);
    const row = await screen.findByRole('link', { name: /^Regular task/ });
    const quick = within(row.closest<HTMLElement>('[aria-busy]')!).getByRole('button', {
      name: 'Pin task',
    });
    act(() => quick.focus());
    fireEvent.click(quick, { detail: 1 });
    const retry = await screen.findByRole('button', { name: 'Retry' });
    act(() => retry.focus());
    fireEvent.click(retry, { detail: 1 });
    await screen.findByText('refused again');
    const again = screen.getByRole('button', { name: 'Retry' });
    act(() => again.focus());
    fireEvent.keyDown(again, { key: 'Escape' });
    expect(row).toHaveFocus();
  });

  it('leaves the open task alone, in name and in place, when another is pinned', async () => {
    rows.push(conversation('Open task', 'owner/recent', false));
    api.pathname = '/Open task';
    render(page);
    await screen.findByRole('link', { name: /Regular task/ });
    // The sidebar forgets the row it knew, and the lists have not been read again.
    api.list.mockReturnValue(new Promise(() => {}));
    act(() => announceAgentSessionsChanged({ threadIds: ['Regular task'] }));

    api.pin.mockRejectedValueOnce(new Error('refused'));
    chooseRowAction('Regular task', 'Pin task');
    const notice = (await screen.findByText('refused')).closest('[role="alert"]');
    expect(notice).toHaveTextContent(/^refusedRegular taskRetry$/);

    api.pin.mockResolvedValueOnce({ pinned_at: '2026-09-10T12:00:00Z' });
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(api.pin).toHaveBeenLastCalledWith('Regular task');
    await waitFor(() => expect(screen.queryByText('refused')).toBeNull());
    await waitFor(() =>
      expectReady(screen.getByRole('button', { name: 'More actions for Regular task' })),
    );
    expect(screen.getByRole('region', { name: 'Pinned' })).not.toContainElement(
      screen.getByRole('link', { name: /Open task/ }),
    );
  });

  it('moves the Projects heading with the projects when the pins come and go', async () => {
    // jsdom lays nothing out: each element stands 30px further down for every row before it.
    const property = (name: 'offsetTop' | 'offsetParent', get: (element: HTMLElement) => unknown) =>
      vi.spyOn(HTMLElement.prototype, name, 'get').mockImplementation(function (this: HTMLElement) {
        return get(this) as never;
      });
    property(
      'offsetParent',
      (element) => element.parentElement?.closest('aside > div') ?? document.body,
    );
    property('offsetTop', (element) => {
      const rows = [...document.querySelectorAll('aside h2, aside a, aside [data-flip-key]')];
      return 30 * rows.filter((row) => row.compareDocumentPosition(element) & 4).length;
    });
    const slid = new Map<Element, unknown>();
    const { animate } = Element.prototype;
    vi.stubGlobal('matchMedia', () => ({ matches: false }));
    Element.prototype.animate = function (frames) {
      const [{ transform }] = frames as Keyframe[];
      if (transform) slid.set(this, transform);
      return { finished: new Promise(() => {}), cancel() {} } as unknown as Animation;
    };
    const movedWith = (row: HTMLElement) =>
      slid.get([...slid.keys()].find((element) => element.contains(row))!);
    const project = () => screen.getByTitle('owner/quiet');
    const heading = () => screen.getByText('Projects');
    let answer = () => {};
    const listed = api.list.getMockImplementation()!;
    api.list.mockImplementation(async (query: { pinned?: boolean }) => {
      if (query.pinned) await new Promise<void>((resolve) => (answer = resolve));
      return listed(query);
    });
    try {
      render(<AgentsSidebar />);
      await screen.findByRole('link', { name: /Regular task/ });
      slid.clear();
      await act(async () => answer());
      await screen.findByText('Pinned');
      expect(movedWith(project())).toMatch(/translateY\(-/);
      expect(movedWith(heading())).toBe(movedWith(project()));

      slid.clear();
      chooseRowAction('Pinned quiet task', 'Unpin task');
      await waitFor(() => expect(screen.queryByText('Pinned')).not.toBeInTheDocument());
      await waitFor(() => expect(movedWith(project())).toMatch(/translateY\(\d/));
      expect(movedWith(heading())).toBe(movedWith(project()));
    } finally {
      Element.prototype.animate = animate;
      vi.unstubAllGlobals();
      vi.restoreAllMocks();
    }
  });

  it('keeps pins separate in flat mode and searches each task once', async () => {
    localStorage.setItem(
      sidebarPreferencesKey('pins-user'),
      JSON.stringify({ ...DEFAULT_PREFERENCES, group: 'flat' }),
    );
    render(<AgentsSidebar />);
    await screen.findByText('Pinned', { exact: true });
    await screen.findByRole('link', { name: /Regular task/ });
    expect(screen.getAllByRole('link', { name: /Pinned quiet task/ })).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Search and filter tasks' }));
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Pinned quiet' } });
    await waitFor(() =>
      expect(api.list).toHaveBeenCalledWith(
        expect.objectContaining({ q: 'Pinned quiet' }),
        expect.any(AbortSignal),
      ),
    );
    await waitFor(() =>
      expect(screen.getAllByRole('link', { name: /Pinned quiet task/ })).toHaveLength(1),
    );
    expect(screen.queryByText('Pinned', { exact: true })).not.toBeInTheDocument();
  });
});
