// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import Link from 'next/link';
import { useState } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { cancelAgentJob } from '@/lib/api/agents';
import { listMcpInvocations } from '@/lib/api/mcp';
import type { AgentAccessApi } from '@/lib/api/session';
import { useJobRunActions } from '@/components/features/agents/job-detail/useJobRunActions';
import { SkillDialog } from '@/components/features/agents/skills/SkillDialog';
import { useFoldSidebarWhenSandboxStarts } from '@/components/features/agents/sidebar/sidebarFold';
import { sidebarFoldStorageKey } from '@/components/features/agents/sidebar/sidebarFoldPreference';
import type { AgentEvent, AgentJob } from '@/components/features/agents/types';
import { KeyboardShortcutsSettings } from '@/components/features/settings/KeyboardShortcutsSettings';
import { TaskListSettings } from '@/components/features/settings/TaskListSettings';
import { onPlatform } from '@/lib/platformTestSupport';
import { QUIET_MS, readAnswered, readFailed } from '@/lib/api/serverReach';
import { APIError } from '@/lib/utils/errors';

let access: AgentAccessApi | undefined;
let role = 'internal';
let userId: string | undefined;
const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));
const logout = vi.hoisted(() => vi.fn());

beforeEach(() => {
  access = { allowed: true, permissions: ['agent.use', 'agent.admin'] };
  role = 'internal';
  userId = undefined;
  pathname = '/';
  sessionStorage.clear();
  window.history.replaceState(null, '', '/');
  vi.mocked(listMcpInvocations)
    .mockReset()
    .mockResolvedValue({ invocations: [], has_more: false, next_before_id: null });
  vi.mocked(cancelAgentJob).mockReset();
  router.replace.mockReset();
  logout.mockReset();
});

let pathname = '/';
let statusUrl = '/status';

vi.mock('@/lib/api/agents', async (original) => ({
  ...(await original<typeof import('@/lib/api/agents')>()),
  cancelAgentJob: vi.fn(),
}));

vi.mock('@/lib/api/mcp', async (original) => ({
  ...(await original<typeof import('@/lib/api/mcp')>()),
  listMcpInvocations: vi.fn(),
}));

vi.mock('next/navigation', () => ({
  useRouter: () => router,
  usePathname: () => pathname,
  useSearchParams: () => new URLSearchParams(window.location.search),
  useSelectedLayoutSegments: () => pathname.split('/').filter(Boolean),
}));

// Without access an account waits for approval in its own panel.
vi.mock('@/components/features/auth/WaitlistPanel', () => ({
  WaitlistPanel: () => <section data-testid="waitlist-panel" />,
}));

vi.mock('@/components/features/auth/ProtectedRoute', () => ({
  ProtectedRoute: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

// What the layout tells the first-run answer: whether the page is out of sight.
const firstRun = vi.hoisted(() => ({ pageHidden: undefined as boolean | undefined }));
vi.mock('@/components/features/agents/firstRun', () => ({
  FirstRunProvider: ({
    children,
    pageHidden,
  }: {
    children: React.ReactNode;
    pageHidden?: boolean;
  }) => {
    firstRun.pageHidden = pageHidden;
    return <>{children}</>;
  },
}));
vi.mock('@/components/features/agents/agentPush', async (original) => ({
  ...(await original<typeof import('@/components/features/agents/agentPush')>()),
  useAgentChangeStream: vi.fn(),
}));

vi.mock('@/components/providers', async () => {
  const { translate } = await import('@/lib/i18n/translate');
  return {
    useAuth: () => ({
      state: {
        user: {
          id: userId,
          user_name: 'Ada',
          email: 'ada@example.com',
          role,
          agent_access: access,
        },
      },
      logout,
    }),
    useT: () => (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
      translate('en', key, vars),
  };
});

vi.mock('@/components/providers/AuthProvider', async () => {
  const actual = await vi.importActual<typeof import('@/components/providers/AuthProvider')>(
    '@/components/providers/AuthProvider',
  );
  return { hasAgentPermission: actual.hasAgentPermission };
});

vi.mock('@/components/providers/SiteConfigProvider', () => ({
  useSiteConfig: () => ({
    branding: { appName: APP_NAME, orgName: '', orgUrl: '', statusUrl },
  }),
}));

// The menu has its own tests; here it only matters where it is rendered.
vi.mock('@/components/features/agents/sidebar/AccountMenu', () => ({
  AccountMenu: ({ variant }: { variant: string }) => (
    <button type="button" data-testid={`account-menu-${variant}`}>
      Account menu
    </button>
  ),
}));

vi.mock('@/components/features/agents/sidebar/AgentsSidebar', () => ({
  AgentsSidebar: ({
    collapsed,
    headerAction,
    settingsNavigation,
    adminNavigation,
  }: {
    collapsed?: boolean;
    headerAction?: React.ReactNode;
    settingsNavigation?: { backHref: string };
    adminNavigation?: { backHref: string };
  }) =>
    collapsed ? null : adminNavigation ? (
      <aside id="agents-sidebar" data-testid="admin-sidebar-stub">
        <Link href={adminNavigation.backHref} onClick={(event) => event.preventDefault()}>
          Back to tasks
        </Link>
        {headerAction}
      </aside>
    ) : settingsNavigation ? (
      <aside id="agents-sidebar" data-testid="settings-sidebar-stub">
        <Link href={settingsNavigation.backHref} onClick={(event) => event.preventDefault()}>
          Back to tasks
        </Link>
        {headerAction}
        <Link href="/settings/plugins" onClick={(event) => event.preventDefault()}>
          Plugins &amp; MCPs
        </Link>
      </aside>
    ) : (
      <aside id="agents-sidebar" data-testid="sidebar-stub">
        tasks
        {headerAction}
        <Link href="/" onClick={(event) => event.preventDefault()}>
          New task
        </Link>
        <Link href="/job-1" onClick={(event) => event.preventDefault()}>
          Existing task
        </Link>
        <input
          aria-label="Task search"
          onKeyDown={(event) => {
            if (event.key === 'Escape') event.preventDefault();
          }}
        />
      </aside>
    ),
}));

import AgentsLayout from './layout';
import { SIDEBAR_COLLAPSED_STORAGE_KEY } from './sidebarStorage';

// The fixture's app name, written once: the brand link is found by it.
const APP_NAME = 'FreeInference';

/** What a closed task list leaves beside the page at a laptop's width. */
function rail(): HTMLElement {
  const found = document.getElementById('agents-rail');
  if (!found) throw new Error('no rail');
  return found;
}

function toggle(): HTMLElement {
  return screen.getByRole('button', { name: /(Collapse|Expand) task list/ });
}

describe('AgentsLayout sidebar collapse', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => cleanup());

  it("has no header at a laptop's width: the open list holds the toggle, and a folded one leaves a rail with the toggle, New task and the account menu", () => {
    render(
      <AgentsLayout>
        <p>job</p>
      </AgentsLayout>,
    );

    expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();
    // The open list holds the name, the toggle and the account row itself.
    expect(screen.queryByRole('banner')).not.toBeInTheDocument();
    expect(document.getElementById('agents-rail')).toBeNull();
    expect(screen.queryByTestId('account-menu-header')).not.toBeInTheDocument();
    expect(toggle()).toHaveAccessibleName('Collapse task list');
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    expect(toggle()).toHaveAttribute('aria-controls', 'agents-sidebar');
    expect(toggle()).toHaveAttribute('aria-keyshortcuts', 'Control+B');
    expect(screen.getByTestId('sidebar-stub')).toContainElement(toggle());

    fireEvent.click(toggle());

    expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
    expect(toggle()).toHaveAccessibleName('Expand task list');
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    expect(rail()).toContainElement(toggle());
    expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBe('1');
    // Still no header: the page keeps the window's full height.
    expect(screen.queryByRole('banner')).not.toBeInTheDocument();
    expect(within(rail()).getByTestId('account-menu-header')).toBeInTheDocument();
    // New task is the way back to the tasks. Nothing else: the areas and
    // Status are in the account menu.
    expect(within(rail()).getByRole('link', { name: 'New task' })).toHaveAttribute('href', '/');
    expect(within(rail()).getAllByRole('link')).toHaveLength(1);
    expect(within(rail()).getAllByRole('button')).toHaveLength(2);
    // The rail sits between the list's frame and the page.
    expect(rail().parentElement?.nextElementSibling).toContainElement(screen.getByRole('main'));

    fireEvent.click(toggle());

    expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();
    expect(screen.getByTestId('sidebar-stub')).toContainElement(toggle());
    expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBe('0');
    expect(document.getElementById('agents-rail')).toBeNull();
    expect(screen.queryByTestId('account-menu-header')).not.toBeInTheDocument();
  });

  it('keeps a reader who pressed the toggle on it, in the rail and back in the list', async () => {
    render(
      <AgentsLayout>
        <p>job</p>
      </AgentsLayout>,
    );
    const pressed = toggle();
    pressed.focus();
    fireEvent.click(pressed);
    expect(pressed).not.toBeInTheDocument();
    await waitFor(() => expect(toggle()).toHaveFocus());
    expect(rail()).toContainElement(toggle());

    fireEvent.click(toggle());
    await waitFor(() => expect(toggle()).toHaveFocus());
    expect(screen.getByTestId('sidebar-stub')).toContainElement(toggle());

    // The shortcut, pressed anywhere else, moves no focus.
    screen.getByRole('main').focus();
    fireEvent.keyDown(window, { key: 'b', ctrlKey: true });
    await new Promise((resolve) => window.requestAnimationFrame(resolve));
    expect(toggle()).not.toHaveFocus();
  });

  it('moves the task list and the rail together where the browser animates', () => {
    const animations: { keyframes: Keyframe[]; onfinish: (() => void) | null }[] = [];
    vi.stubGlobal(
      'matchMedia',
      vi.fn((media: string) => ({
        matches: false,
        media,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    );
    const frames = HTMLDivElement.prototype as unknown as Record<string, unknown>;
    frames.animate = (keyframes: Keyframe[]) => {
      const animation = { keyframes, onfinish: null, cancel: vi.fn() };
      animations.push(animation);
      return animation;
    };
    const measure = vi
      .spyOn(Element.prototype, 'getBoundingClientRect')
      .mockReturnValue({ width: 260 } as DOMRect);
    try {
      render(
        <AgentsLayout>
          <p>job</p>
        </AgentsLayout>,
      );
      const sidebar = screen.getByTestId('sidebar-stub');

      fireEvent.click(toggle());

      // The reader's choice is made at once: the rail offers the way back,
      // and its place grows at the pace the list leaves at...
      expect(toggle()).toHaveAccessibleName('Expand task list');
      expect(rail()).toContainElement(toggle());
      expect(rail().parentElement).toHaveClass('w-12', 'transition-[width]', 'duration-exit');
      // ...while the list, out of reach, shrinks away beside the page. It
      // keeps a picture of its toggle, so its top row does not jump; the one
      // toggle with the name and the id is the rail's.
      expect(screen.getByTestId('sidebar-stub')).toBe(sidebar);
      expect(sidebar.parentElement).toHaveAttribute('inert');
      expect(sidebar.querySelector('[aria-hidden="true"] svg')).not.toBeNull();
      expect(document.querySelectorAll('#agents-sidebar-toggle')).toHaveLength(1);
      expect(animations.map((animation) => animation.keyframes)).toEqual([
        [{ width: '260px' }, { width: '0px' }],
      ]);

      act(() => animations[0].onfinish?.());
      expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();

      // Once the list is gone the rail's place keeps its width and stops moving.
      expect(rail().parentElement).toHaveClass('w-12');
      expect(rail().parentElement).not.toHaveClass('transition-[width]');

      // Opening: the list has the live toggle at once, and the rail's place,
      // now empty, gives its width back at the pace the list arrives at.
      const place = rail().parentElement;
      fireEvent.click(toggle());
      expect(toggle()).toHaveAccessibleName('Collapse task list');
      expect(screen.getByTestId('sidebar-stub')).toContainElement(toggle());
      expect(document.querySelectorAll('#agents-sidebar-toggle')).toHaveLength(1);
      expect(document.getElementById('agents-rail')).toBeNull();
      expect(place).toHaveClass('w-0', 'transition-[width]', 'duration-enter');
      expect(animations[1].keyframes).toEqual([{ width: '0px' }, { width: '260px' }]);

      act(() => animations[1].onfinish?.());
      expect(place).not.toHaveClass('transition-[width]');
    } finally {
      delete frames.animate;
      measure.mockRestore();
      vi.unstubAllGlobals();
    }
  });

  it('starts collapsed when that is how it was left', () => {
    localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, '1');

    render(
      <AgentsLayout>
        <p>job</p>
      </AgentsLayout>,
    );

    expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
    expect(toggle()).toHaveAccessibleName('Expand task list');
  });

  // Tasks, Admin and Settings share one shell: the open list (Settings'
  // navigation there) holds the toggle and the account menu, the header holds
  // them while it is folded, and one remembered choice folds it in every area.
  it.each(['0', '1'])(
    'keeps one shell across Tasks, Admin and Settings at preference %s',
    (folded) => {
      localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, folded);
      const page = (route: string) => {
        pathname = route;
        return (
          <AgentsLayout>
            <p>page</p>
          </AgentsLayout>
        );
      };
      const view = render(page('/job-1'));
      const listToggle = () =>
        screen.getByRole('button', {
          name: /^(Collapse|Expand) (task list|settings navigation|admin sections)$/,
        });
      for (const route of ['/job-1', '/admin/hosts', '/settings/plugins', '/admin/users', '/']) {
        view.rerender(page(route));
        const list = document.getElementById('agents-sidebar');
        if (folded === '0') {
          expect(list).toContainElement(listToggle());
          expect(screen.queryByRole('banner')).not.toBeInTheDocument();
          expect(screen.queryByTestId('account-menu-header')).not.toBeInTheDocument();
        } else {
          expect(list).toBeNull();
          expect(screen.queryByRole('banner')).not.toBeInTheDocument();
          expect(rail()).toContainElement(listToggle());
          expect(rail()).toContainElement(screen.getByTestId('account-menu-header'));
          // The way back to the tasks from every area.
          expect(within(rail()).getByRole('link', { name: 'New task' })).toHaveAttribute(
            'href',
            '/',
          );
        }
      }

      // Folding or opening it on Admin is the choice every area keeps.
      view.rerender(page('/admin/hosts'));
      fireEvent.click(listToggle());
      expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBe(folded === '0' ? '1' : '0');
      view.rerender(page('/job-1'));
      expect(screen.queryByTestId('sidebar-stub') !== null).toBe(folded === '1');
    },
  );

  it.each([
    ['MacIntel', { metaKey: true }, { ctrlKey: true }],
    ['Win32', { ctrlKey: true }, { metaKey: true }],
  ])(
    'on %s, toggles and persists the task list with %j and leaves %j alone',
    (platform, primary, other) => {
      onPlatform(platform);
      render(
        <AgentsLayout>
          <p>job</p>
        </AgentsLayout>,
      );

      expect(fireEvent.keyDown(window, { key: 'b', ...other })).toBe(true);
      expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();
      expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBeNull();

      expect(fireEvent.keyDown(window, { key: 'b', ...primary })).toBe(false);
      expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
      expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBe('1');

      expect(fireEvent.keyDown(window, { key: 'b', ...primary })).toBe(false);
      expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();
      expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBe('0');
    },
  );

  it('leaves Control+B to a text field on a Mac and names Command in the hint', () => {
    onPlatform('MacIntel');
    render(
      <AgentsLayout>
        <textarea aria-label="Message" />
      </AgentsLayout>,
    );
    const composer = screen.getByRole('textbox', { name: 'Message' });

    // In a Mac text field, Control+B moves the caret back one character.
    expect(fireEvent.keyDown(composer, { key: 'b', ctrlKey: true })).toBe(true);
    expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();
    expect(toggle()).toHaveAttribute('aria-keyshortcuts', 'Meta+B');
    // The tooltip says the name and the keys; only the keys are read, once.
    expect(toggle()).toHaveAccessibleDescription('');

    expect(fireEvent.keyDown(composer, { key: 'b', metaKey: true })).toBe(false);
    expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
  });

  it('applies shortcut changes immediately on /settings/keyboard-shortcuts and keeps the mouse toggle after disabling', () => {
    pathname = '/settings/keyboard-shortcuts';
    const sidebar = 'settings-sidebar-stub';
    const sidebarToggle = () =>
      screen.getByRole('button', { name: /(Collapse|Expand) settings navigation/ });
    userId = 'layout-keyboard-settings-user';
    render(
      <AgentsLayout>
        <KeyboardShortcutsSettings />
      </AgentsLayout>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Change shortcut for Toggle task list' }));
    const input = screen.getByRole('textbox', { name: 'New shortcut for Toggle task list' });
    fireEvent.keyDown(input, { key: 'B', ctrlKey: true, shiftKey: true });
    expect(sidebarToggle()).toHaveAttribute('aria-keyshortcuts', 'Control+Shift+B');
    expect(fireEvent.keyDown(window, { key: 'b', ctrlKey: true })).toBe(true);
    expect(screen.getByTestId(sidebar)).toBeInTheDocument();
    fireEvent.keyDown(window, { key: 'B', ctrlKey: true, shiftKey: true });
    expect(screen.queryByTestId(sidebar)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Disable shortcut for Toggle task list' }));
    expect(sidebarToggle()).not.toHaveAttribute('aria-keyshortcuts');
    expect(fireEvent.keyDown(window, { key: 'B', ctrlKey: true, shiftKey: true })).toBe(true);
    expect(screen.queryByTestId(sidebar)).not.toBeInTheDocument();
    fireEvent.click(sidebarToggle());
    expect(screen.getByTestId(sidebar)).toBeInTheDocument();
  });

  it('ignores repeated or additionally modified shortcut variants', () => {
    render(
      <AgentsLayout>
        <p>job</p>
      </AgentsLayout>,
    );

    expect(fireEvent.keyDown(window, { key: 'b', ctrlKey: true, repeat: true })).toBe(false);
    expect(fireEvent.keyDown(window, { key: 'b', ctrlKey: true, shiftKey: true })).toBe(true);
    expect(fireEvent.keyDown(window, { key: 'b', ctrlKey: true, altKey: true })).toBe(true);
    expect(fireEvent.keyDown(window, { key: 'b', ctrlKey: true, metaKey: true })).toBe(true);
    expect(fireEvent.keyDown(window, { key: 'b' })).toBe(true);

    expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();
    expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBeNull();
  });
});

describe('AgentsLayout when a sandbox starts', () => {
  beforeEach(() => {
    localStorage.clear();
    pathname = '/job-1';
    // An owner who turned folding on in My Settings, unless a test says otherwise.
    userId = 'fold-on-start-owner';
    localStorage.setItem(sidebarFoldStorageKey(userId), '1');
  });
  afterEach(() => cleanup());

  /** A page showing a run, which asks the layout to fold as its sandbox starts. */
  function Run({ job }: { job: AgentJob }) {
    useFoldSidebarWhenSandboxStarts(job);
    return <textarea aria-label="Message" />;
  }

  function run(events: AgentEvent[], attempt = 1): AgentJob {
    return {
      id: 'job-1',
      threadId: 'thread-1',
      title: 'Task',
      repo: 'owner/repository',
      state: events.length ? 'running' : 'queued',
      conversationState: events.length ? 'running' : 'queued',
      baseSha: 'abcdef1',
      branch: 'agent/task',
      runtime: 'claude-code',
      model: 'qwen-test',
      sandbox: 'container',
      attempts: [{ no: attempt, status: 'live' }],
      currentAttemptNo: attempt,
      turnNo: 1,
      events,
      diffFiles: [],
      gates: [],
    };
  }

  const page = (job: AgentJob) => (
    <AgentsLayout>
      <Run job={job} />
    </AgentsLayout>
  );
  const started = (attemptNo = 1): AgentEvent => ({
    kind: 'lifecycle',
    text: 'started',
    attemptNo,
  });

  it('folds the task list once for each start and remembers nothing', () => {
    localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, '0');
    const view = render(page(run([])));
    expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();

    view.rerender(page(run([started()])));
    expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
    expect(toggle()).toHaveAccessibleName('Expand task list');
    expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBe('0');

    // Opened again, it stays open for the rest of that start...
    fireEvent.click(toggle());
    const message: AgentEvent = { kind: 'user_message', text: 'Also the docs', attemptNo: 1 };
    view.rerender(page(run([started(), message])));
    expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();

    // ...and the next attempt's sandbox folds it again.
    view.rerender(page(run([started(), message, started(2)], 2)));
    expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
  });

  it('leaves the task list to a reader who is using it', () => {
    const view = render(page(run([])));
    screen.getByRole('textbox', { name: 'Task search' }).focus();

    view.rerender(page(run([started()])));
    expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Task search' })).toHaveFocus();

    // That start is passed: leaving the list later does not fold it.
    screen.getByRole('textbox', { name: 'Message' }).focus();
    view.rerender(page(run([started(), { kind: 'user_message', text: 'Go', attemptNo: 1 }])));
    expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();
  });

  it('leaves a run that is already under way as it is', () => {
    render(page(run([started(), { kind: 'message', text: 'Reading the code.', attemptNo: 1 }])));
    expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();
  });

  it('keeps the task list as the reader left it while folding is off, as it is by default', () => {
    localStorage.removeItem(sidebarFoldStorageKey(userId!));
    const view = render(page(run([])));

    view.rerender(page(run([started()])));
    expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();
    expect(toggle()).toHaveAccessibleName('Collapse task list');
    expect(screen.queryByTestId('account-menu-header')).not.toBeInTheDocument();

    // A reader who closed the list keeps it closed: nothing opens it either.
    fireEvent.click(toggle());
    view.rerender(page(run([started(), started(2)], 2)));
    expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
  });

  it('folds at the next start once the owner turns folding on in My Settings', () => {
    localStorage.removeItem(sidebarFoldStorageKey(userId!));
    const settingsPage = (job: AgentJob) => (
      <AgentsLayout>
        <TaskListSettings />
        <Run job={job} />
      </AgentsLayout>
    );
    const view = render(settingsPage(run([])));
    const setting = screen.getByRole('checkbox', { name: 'Fold the task list when a run starts' });
    expect(setting).not.toBeChecked();

    fireEvent.click(setting);
    expect(setting).toBeChecked();
    expect(localStorage.getItem(sidebarFoldStorageKey(userId!))).toBe('1');
    view.rerender(settingsPage(run([started()])));
    expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
  });

  // The job page reads the fold request. A new one each time the list opened
  // or closed re-rendered the whole conversation as the list began to move.
  it('opens and closes the task list without re-rendering the page that asks for the fold', () => {
    let renders = 0;
    function CountedRun({ job }: { job: AgentJob }) {
      renders += 1;
      useFoldSidebarWhenSandboxStarts(job);
      return null;
    }
    render(
      <AgentsLayout>
        <CountedRun job={run([])} />
      </AgentsLayout>,
    );
    const rendered = renders;

    for (let toggles = 0; toggles < 4; toggles += 1) fireEvent.click(toggle());
    expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();
    expect(renders).toBe(rendered);
  });
});

describe('AgentsLayout mobile task list', () => {
  let query: { matches: boolean };
  let changeListeners: Set<() => void>;

  beforeEach(() => {
    localStorage.clear();
    pathname = '/';
    query = { matches: true };
    changeListeners = new Set();
    vi.stubGlobal(
      'matchMedia',
      vi.fn((media: string) => ({
        get matches() {
          return query.matches;
        },
        media,
        addEventListener: (_event: string, listener: () => void) => changeListeners.add(listener),
        removeEventListener: (_event: string, listener: () => void) =>
          changeListeners.delete(listener),
      })),
    );
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  function renderLayout() {
    return render(
      <AgentsLayout>
        <p>Task composer</p>
      </AgentsLayout>,
    );
  }

  function resizeToMobile(mobile: boolean) {
    act(() => {
      query.matches = mobile;
      changeListeners.forEach((listener) => listener());
    });
  }

  it('opens settings navigation on mobile and closes it after a section is selected', async () => {
    pathname = '/settings/my-settings';
    renderLayout();
    expect(screen.queryByTestId('settings-sidebar-stub')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Expand settings navigation' }));
    expect(screen.getByTestId('settings-sidebar-stub')).toBeVisible();
    expect(screen.getByRole('main', { hidden: true })).not.toBeVisible();
    await waitFor(() => expect(screen.getByRole('link', { name: 'Back to tasks' })).toHaveFocus());
    fireEvent.click(screen.getByRole('link', { name: 'Plugins & MCPs' }));
    expect(screen.queryByTestId('settings-sidebar-stub')).not.toBeInTheDocument();
    expect(screen.getByRole('main')).toBeVisible();
    expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBeNull();
  });

  it('skips the task list and focuses the workspace when the mobile list is open', async () => {
    renderLayout();
    fireEvent.click(screen.getByRole('button', { name: 'Expand task list' }));
    const workspace = document.getElementById('agents-workspace')!;
    expect(workspace).toHaveAttribute('hidden');

    fireEvent.click(screen.getByRole('link', { name: 'Skip to workspace' }));

    expect(workspace).not.toHaveAttribute('hidden');
    await waitFor(() => expect(workspace).toHaveFocus());
  });

  it('keeps the skip link padded when focus shows it', () => {
    renderLayout();
    const skip = screen.getByRole('link', { name: 'Skip to workspace' });
    // Tailwind's `not-sr-only` shows the link and also resets its padding, so
    // padding given without the focus variant never shows (it read as text
    // with a ring hugging it, over the app's name).
    expect(skip).toHaveClass('sr-only', 'focus:not-sr-only', 'focus:px-4', 'focus:py-3');
  });

  it('starts with the composer visible and the task list closed on a narrow screen, with the account menu in the header only while closed', () => {
    renderLayout();

    expect(window.matchMedia).toHaveBeenCalledWith('(max-width: 767px)');
    expect(screen.getByRole('main')).toBeVisible();
    expect(screen.getByText('Task composer')).toBeVisible();
    expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
    expect(toggle()).toHaveAccessibleName('Expand task list');
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBeNull();
    expect(screen.getByRole('banner')).toContainElement(screen.getByTestId('account-menu-header'));

    // Open, the list carries its own account row at the bottom. The header
    // stays over the drawer, with the name and the toggle that closes it.
    fireEvent.click(screen.getByRole('button', { name: 'Expand task list' }));
    expect(screen.queryByTestId('account-menu-header')).not.toBeInTheDocument();
    expect(screen.getByRole('banner')).toContainElement(toggle());
    expect(screen.getByRole('banner')).not.toContainElement(screen.getByTestId('sidebar-stub'));
    expect(
      screen.getByRole('banner').compareDocumentPosition(screen.getByTestId('sidebar-stub')) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it.each(['1'])(
    'opens and closes a task-list view while preserving desktop preference %s',
    (preference) => {
      localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, preference);
      renderLayout();
      const workspace = screen.getByRole('main');

      fireEvent.click(toggle());

      expect(screen.getByTestId('sidebar-stub')).toBeVisible();
      expect(workspace).not.toBeVisible();
      expect(workspace).toHaveAttribute('hidden');
      expect(screen.queryByRole('main')).not.toBeInTheDocument();
      expect(toggle()).toHaveAccessibleName('Collapse task list');
      expect(toggle()).toHaveAttribute('aria-expanded', 'true');
      expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBe(preference);

      fireEvent.click(toggle());

      expect(workspace).toBeVisible();
      expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
      expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBe(preference);
    },
  );

  // The page stays mounted under the open list, Getting started checklist
  // included, so the sidebar's row is told to show the next step meanwhile.
  it('tells the first-run answer the page is hidden while the task list covers it', () => {
    renderLayout();
    expect(firstRun.pageHidden).toBe(false);

    fireEvent.click(toggle());
    expect(screen.getByRole('main', { hidden: true })).not.toBeVisible();
    expect(firstRun.pageHidden).toBe(true);

    fireEvent.click(toggle());
    expect(screen.getByRole('main')).toBeVisible();
    expect(firstRun.pageHidden).toBe(false);
  });

  it('closes the task list with Escape, returning focus to its toggle without stopping the run it covers', () => {
    // What JobDetail mounts for a running conversation: Escape stops its turn.
    function RunningConversation() {
      useJobRunActions({ job: { id: 'ajob_1', state: 'running' } as AgentJob, onError: () => {} });
      return <p>Task composer</p>;
    }
    render(
      <AgentsLayout>
        <RunningConversation />
      </AgentsLayout>,
    );
    fireEvent.click(toggle());
    const newTask = screen.getByRole('link', { name: 'New task' });
    expect(newTask).toHaveFocus();

    fireEvent.keyDown(newTask, { key: 'Escape' });

    expect(cancelAgentJob).not.toHaveBeenCalled();
    expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
    expect(screen.getByRole('main')).toBeVisible();
    expect(toggle()).toHaveFocus();
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
  });

  it('moves focus into the task list when opened with Control+B and back when closed', async () => {
    renderLayout();
    const workspace = screen.getByRole('main');
    workspace.focus();
    expect(workspace).toHaveFocus();

    fireEvent.keyDown(workspace, { key: 'b', ctrlKey: true });

    const firstTaskLink = screen.getByRole('link', { name: 'New task' });
    expect(firstTaskLink).toHaveFocus();
    expect(workspace).not.toBeVisible();

    fireEvent.keyDown(firstTaskLink, { key: 'b', ctrlKey: true });

    expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
    expect(workspace).toBeVisible();
    await waitFor(() => expect(workspace).toHaveFocus());
    expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBeNull();
  });

  it.each([['Win32', { ctrlKey: true }]])(
    'keeps focus in a portaled Skills modal when the sidebar shortcut on %s uses %j',
    (platform, modifier) => {
      onPlatform(platform);
      function Workspace() {
        const [open, setOpen] = useState(true);
        return (
          <>
            <p>Task composer</p>
            {open && (
              <SkillDialog title="Skills" onClose={() => setOpen(false)}>
                <input aria-label="Find skills" />
              </SkillDialog>
            )}
          </>
        );
      }
      render(
        <AgentsLayout>
          <Workspace />
        </AgentsLayout>,
      );
      const workspace = screen.getByRole('main');
      const input = screen.getByRole('textbox', { name: 'Find skills' });
      expect(input).toHaveFocus();

      fireEvent.keyDown(input, { key: 'b', ...modifier });

      expect(input).toHaveFocus();
      expect(screen.getByRole('dialog', { name: 'Skills' })).toBeVisible();
      expect(workspace).toBeVisible();
      expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
      expect(toggle()).toHaveAttribute('aria-expanded', 'false');
      expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBeNull();

      fireEvent.keyDown(input, { key: 'Tab' });
      expect(screen.getByRole('button', { name: 'Close skill dialog' })).toHaveFocus();
      fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

      workspace.focus();
      fireEvent.keyDown(workspace, { key: 'b', ...modifier });
      expect(screen.getByRole('link', { name: 'New task' })).toHaveFocus();
      expect(workspace).not.toBeVisible();
    },
  );

  it('keeps an open native dialog in control until it closes', () => {
    render(
      <AgentsLayout>
        <dialog open aria-label="Task details">
          <input aria-label="Task title" />
        </dialog>
      </AgentsLayout>,
    );
    const dialog = screen.getByRole('dialog', { name: 'Task details' });
    const input = screen.getByRole('textbox', { name: 'Task title' });
    input.focus();

    fireEvent.keyDown(input, { key: 'b', ctrlKey: true });
    fireEvent.click(toggle());

    expect(input).toHaveFocus();
    expect(screen.getByRole('main')).toBeVisible();
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');

    dialog.removeAttribute('open');
    fireEvent.click(toggle());
    expect(screen.getByTestId('sidebar-stub')).toBeVisible();
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
  });

  it('allows the sidebar shortcut when a modal is hidden', () => {
    render(
      <AgentsLayout>
        <div hidden>
          <div role="dialog" aria-modal="true" aria-label="Inactive dialog" />
        </div>
        <p>Task composer</p>
      </AgentsLayout>,
    );

    fireEvent.keyDown(screen.getByRole('main'), { key: 'b', ctrlKey: true });

    expect(screen.getByTestId('sidebar-stub')).toBeVisible();
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
  });

  it('keeps the task list open when a descendant has handled Escape', () => {
    renderLayout();
    fireEvent.click(toggle());
    const search = screen.getByRole('textbox', { name: 'Task search' });
    search.focus();

    expect(fireEvent.keyDown(search, { key: 'Escape' })).toBe(false);

    expect(screen.getByTestId('sidebar-stub')).toBeVisible();
    expect(screen.queryByRole('main')).not.toBeInTheDocument();
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    expect(search).toHaveFocus();
  });

  it.each(['New task', 'Existing task'])(
    'returns to the workspace when selecting %s, including the current route',
    async (linkName) => {
      renderLayout();
      const workspace = screen.getByRole('main');
      fireEvent.click(toggle());

      fireEvent.click(screen.getByRole('link', { name: linkName }));

      expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
      expect(screen.getByRole('main')).toBeVisible();
      expect(toggle()).toHaveAttribute('aria-expanded', 'false');
      expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBeNull();
      await waitFor(() => expect(workspace).toHaveFocus());
    },
  );

  it.each(['0', '1'])(
    'restores desktop preference %s when resizing out of an open mobile task list',
    (preference) => {
      localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, preference);
      renderLayout();
      fireEvent.click(toggle());

      resizeToMobile(false);

      expect(screen.getByRole('main')).toBeVisible();
      expect(toggle()).toHaveAttribute('aria-expanded', String(preference === '0'));
      if (preference === '0') expect(screen.getByTestId('sidebar-stub')).toBeVisible();
      else expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
      expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBe(preference);

      resizeToMobile(true);

      expect(screen.getByRole('main')).toBeVisible();
      expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
      expect(toggle()).toHaveAttribute('aria-expanded', 'false');
      expect(localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY)).toBe(preference);
    },
  );
});

describe('AgentsLayout areas', () => {
  beforeEach(() => {
    localStorage.clear();
    pathname = '/';
    statusUrl = '/status';
  });
  afterEach(() => cleanup());

  function renderLayout() {
    render(
      <AgentsLayout>
        <p>job</p>
      </AgentsLayout>,
    );
  }

  // Admin, My settings and Status are items of the account menu (its own
  // tests), so the shell has no switch between the areas and no row of links.
  it.each(['/', '/job-1', '/admin/users', '/settings/plugins'])(
    'keeps the areas, Status, Dashboard, Log out and the website preferences out of the shell on %s',
    (route) => {
      pathname = route;
      statusUrl = 'https://status.example.test/';

      renderLayout();
      fireEvent.click(
        screen.getByRole('button', {
          name: /^Collapse (task list|settings navigation|admin sections)$/,
        }),
      );

      expect(screen.queryByRole('navigation', { name: 'Product navigation' })).toBeNull();
      for (const name of ['Status', 'Tasks', 'Admin', 'My settings', 'Dashboard'])
        expect(screen.queryByRole('link', { name })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Log out' })).not.toBeInTheDocument();
      expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    },
  );

  // The credits, Terms and build details are under About in the account menu
  // (its own tests); a strip of them under every page took the
  // conversation's height on a short window.
  it('pins no footer under the pages, with the task list open or folded', () => {
    renderLayout();
    expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();
    expect(screen.queryByRole('contentinfo')).not.toBeInTheDocument();
    expect(document.querySelector('footer')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Collapse task list' }));
    expect(screen.getByTestId('account-menu-header')).toBeInTheDocument();
    expect(document.querySelector('footer')).toBeNull();
  });

  it.each(['/archived'])(
    'keeps the workspace sidebar on %s and only changes the main content',
    (route) => {
      pathname = route;
      renderLayout();
      expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Appearance' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Language' })).not.toBeInTheDocument();

      fireEvent.click(toggle());
      expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
      fireEvent.click(toggle());
      expect(screen.getByTestId('sidebar-stub')).toBeInTheDocument();
    },
  );

  it.each(['/settings/my-settings'])(
    'replaces the task sidebar with collapsible settings navigation on %s',
    (route) => {
      pathname = route;
      renderLayout();
      expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
      expect(screen.getByTestId('settings-sidebar-stub')).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Collapse settings navigation' }));
      expect(screen.queryByTestId('settings-sidebar-stub')).not.toBeInTheDocument();
      fireEvent.keyDown(window, { key: 'b', ctrlKey: true });
      expect(screen.getByTestId('settings-sidebar-stub')).toBeInTheDocument();
    },
  );

  it('remembers a repository query changed on the new-chat route', () => {
    userId = 'alice';
    const view = render(
      <AgentsLayout>
        <p>chat</p>
      </AgentsLayout>,
    );
    window.history.replaceState(null, '', '/?repo=owner%2Frepo');
    view.rerender(
      <AgentsLayout>
        <p>repository chat</p>
      </AgentsLayout>,
    );
    pathname = '/settings/my-settings';
    window.history.replaceState(null, '', pathname);
    view.rerender(
      <AgentsLayout>
        <p>settings</p>
      </AgentsLayout>,
    );
    expect(screen.getByRole('link', { name: 'Back to tasks' })).toHaveAttribute(
      'href',
      '/?repo=owner%2Frepo',
    );
  });

  it('returns to the last chat across settings sections and isolates the destination by account', () => {
    userId = 'alice';
    pathname = '/job-1';
    const view = render(
      <AgentsLayout>
        <p>chat</p>
      </AgentsLayout>,
    );
    pathname = '/settings/my-settings';
    view.rerender(
      <AgentsLayout>
        <p>settings</p>
      </AgentsLayout>,
    );
    expect(screen.getByRole('link', { name: 'Back to tasks' })).toHaveAttribute('href', '/job-1');
    pathname = '/settings/plugins';
    view.rerender(
      <AgentsLayout>
        <p>plugins</p>
      </AgentsLayout>,
    );
    expect(screen.getByRole('link', { name: 'Back to tasks' })).toHaveAttribute('href', '/job-1');
    userId = 'bob';
    view.rerender(
      <AgentsLayout>
        <p>plugins</p>
      </AgentsLayout>,
    );
    expect(screen.getByRole('link', { name: 'Back to tasks' })).toHaveAttribute('href', '/');
  });
});

describe('AgentsLayout permissions', () => {
  afterEach(cleanup);

  it('admits a free account with agent.use while hiding administration', () => {
    role = 'free';
    access = { allowed: true, permissions: ['agent.use'] };
    render(
      <AgentsLayout>
        <p>private workspace</p>
      </AgentsLayout>,
    );
    expect(screen.getByText('private workspace')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Admin' })).not.toBeInTheDocument();
  });

  // Only an administrator gets the admin sections beside an admin address.
  it.each([
    [['agent.use', 'agent.admin'], 'admin-sidebar-stub', 'Collapse admin sections'],
    [['agent.use'], 'sidebar-stub', 'Collapse task list'],
  ])('beside an admin address, %j shows %s', (permissions, stub, toggle) => {
    access = { allowed: true, permissions } as AgentAccessApi;
    pathname = '/admin/users';
    render(<AgentsLayout>page</AgentsLayout>);
    expect(within(screen.getByTestId(stub)).getByRole('button', { name: toggle })).toBeVisible();
  });

  it.each([undefined, { allowed: false, permissions: [] }] as const)(
    'does not admit an admin from role alone with decision %j',
    (decision) => {
      role = 'admin';
      access = decision ? { allowed: decision.allowed, permissions: [] } : undefined;
      render(
        <AgentsLayout>
          <p>private workspace</p>
        </AgentsLayout>,
      );
      expect(screen.queryByText('private workspace')).not.toBeInTheDocument();
      expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
      expect(screen.getByTestId('waitlist-panel')).toBeInTheDocument();
    },
  );
});

describe('AgentsLayout without tool approvals', () => {
  afterEach(cleanup);
  it('has no Approvals tab and never reads pending tool calls', async () => {
    localStorage.clear();
    userId = 'ada';
    render(
      <AgentsLayout>
        <p>job</p>
      </AgentsLayout>,
    );
    expect(await screen.findByTestId('sidebar-stub')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Approvals/ })).not.toBeInTheDocument();
    expect(listMcpInvocations).not.toHaveBeenCalled();
  });
});

describe('AgentsLayout sign-out', () => {
  afterEach(cleanup);

  // Without admission there is no task list, and with it no account row; the
  // header avatar is then the only way to sign out or switch accounts.
  it('offers the account menu to an account without agent access', () => {
    access = { allowed: false, permissions: [] };
    render(
      <AgentsLayout>
        <p>job</p>
      </AgentsLayout>,
    );
    expect(screen.queryByTestId('sidebar-stub')).not.toBeInTheDocument();
    expect(screen.getByRole('banner')).toContainElement(screen.getByTestId('account-menu-header'));
    // There is no list to open, so no toggle for one.
    expect(screen.queryByRole('button', { name: /task list/ })).not.toBeInTheDocument();
    expect(
      within(screen.getByRole('banner')).getByRole('link', { name: APP_NAME }),
    ).toHaveAttribute('href', '/');
  });
});

describe('AgentsLayout while the server does not answer', () => {
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it('says so once, over the page, and leaves the page around the task as it is', () => {
    vi.useFakeTimers();
    render(
      <AgentsLayout>
        <p>job</p>
      </AgentsLayout>,
    );
    const workspace = document.getElementById('agents-workspace')!;
    act(() => {
      readFailed(new APIError('NETWORK_ERROR', 'Failed to fetch'));
      vi.advanceTimersByTime(QUIET_MS);
    });
    expect(screen.getAllByText('Reconnecting…')).toHaveLength(1);
    // What shows stale data dims itself: the task list and the task's view.
    // The page, with its composer, keeps its contrast.
    expect(workspace).not.toHaveClass('opacity-60');
    expect(screen.getByTestId('sidebar-stub').parentElement).not.toHaveClass('opacity-60');

    act(() => readAnswered());
    expect(screen.queryByText('Reconnecting…')).not.toBeInTheDocument();
  });
});
