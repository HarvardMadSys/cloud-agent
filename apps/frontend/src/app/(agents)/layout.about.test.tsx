// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';

import { getUserProfile } from '@/lib/api/userProfile';
import { useFoldSidebarWhenSandboxStarts } from '@/components/features/agents/sidebar/sidebarFold';
import { sidebarFoldStorageKey } from '@/lib/sidebarFoldPreference';
import type { AgentEvent, AgentJob } from '@/components/features/agents/types';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { ThemeProvider } from '@/components/providers/ThemeProvider';

// About from the real account menu, in the real layout: the task list that holds the menu's row
// unmounts when it folds.

const router = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn() }));

vi.mock('@/lib/api/agents', async (original) => ({
  ...(await original<typeof import('@/lib/api/agents')>()),
  cancelAgentJob: vi.fn(),
}));
vi.mock('@/lib/api/userProfile', () => ({ getUserProfile: vi.fn() }));
vi.mock('next/navigation', () => ({
  useRouter: () => router,
  usePathname: () => '/job-1',
  useSearchParams: () => new URLSearchParams(),
  useSelectedLayoutSegments: () => ['job-1'],
}));
vi.mock('@/components/features/auth/ProtectedRoute', () => ({
  ProtectedRoute: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
vi.mock('@/components/features/agents/composer/firstRun', () => ({
  FirstRunProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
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
          id: 'ada',
          user_name: 'Ada',
          email: 'ada@example.com',
          role: 'internal',
          agent_access: { allowed: true, permissions: ['agent.use'] },
        },
      },
      logout: vi.fn(),
    }),
    useT: () => (key: Parameters<typeof translate>[1], vars?: Parameters<typeof translate>[2]) =>
      translate('en', key, vars),
  };
});
// The task list with the real account row; like the real one, nothing when folded.
vi.mock('@/components/features/agents/sidebar/AgentsSidebar', async () => {
  const { AccountMenu } = await import('@/components/features/agents/sidebar/AccountMenu');
  return {
    AgentsSidebar: ({ collapsed }: { collapsed?: boolean }) =>
      collapsed ? null : (
        <aside id="agents-sidebar" data-testid="task-list">
          <AccountMenu variant="sidebar" />
        </aside>
      ),
  };
});

import AgentsLayout from './layout';
import { DeferredAccountMenuPanel } from '@/components/features/agents/sidebar/DeferredAccountMenuPanel';

beforeAll(() => DeferredAccountMenuPanel.load());

/** Media queries; `phone` answers the layout's `(max-width: 767px)`. */
const media = vi.hoisted(() => ({ phone: false, listeners: new Set<() => void>() }));

beforeEach(() => {
  localStorage.clear();
  media.phone = false;
  media.listeners.clear();
  vi.mocked(getUserProfile).mockResolvedValue({
    email: 'ada@example.com',
    first_name: 'Ada',
    last_name: 'Lovelace',
    image_data_url: null,
    revision: 1,
    companion: 'pikachu',
    companion_chosen: false,
    companion_data_url: '',
  });
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => {
      const phoneQuery = query.includes('max-width: 767px');
      return {
        get matches() {
          return phoneQuery && media.phone;
        },
        media: query,
        addEventListener: (_: string, listener: () => void) => {
          if (phoneQuery) media.listeners.add(listener);
        },
        removeEventListener: (_: string, listener: () => void) => media.listeners.delete(listener),
      };
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function Run({ job }: { job: AgentJob }) {
  useFoldSidebarWhenSandboxStarts(job);
  return <textarea aria-label="Message" />;
}

function run(events: AgentEvent[]): AgentJob {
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
    attempts: [{ no: 1, status: 'live' }],
    currentAttemptNo: 1,
    turnNo: 1,
    events,
    diffFiles: [],
  } as AgentJob;
}

const page = (job: AgentJob) => (
  <ThemeProvider>
    <LocaleProvider>
      <AgentsLayout>
        <Run job={job} />
      </AgentsLayout>
    </LocaleProvider>
  </ThemeProvider>
);

/** The one in reach: on a phone the page beside the open list has another. */
async function accountButton() {
  const all = await screen.findAllByRole('button', { name: 'Account menu: Ada Lovelace' });
  const [found, ...more] = all.filter((button) => !button.closest('[inert]'));
  expect(more).toEqual([]);
  return found!;
}

async function openAboutFromTaskList() {
  const trigger = await accountButton();
  expect(screen.getByTestId('task-list')).toContainElement(trigger);
  fireEvent.click(trigger);
  fireEvent.click(screen.getByRole('menuitem', { name: 'About' }));
  const dialog = screen.getByRole('dialog', { name: 'About Cloud Agent' });
  expect(dialog).toContainElement(document.activeElement as HTMLElement);
  return dialog;
}

it("stays open when a run's sandbox starts and folds the task list, then hands focus to the rail's account button", async () => {
  // The fold on a run's start is the owner's choice in My Settings, off by default.
  localStorage.setItem(sidebarFoldStorageKey('ada'), '1');
  const view = render(page(run([])));
  const dialog = await openAboutFromTaskList();

  view.rerender(page(run([{ kind: 'lifecycle', text: 'started', attemptNo: 1 }])));

  expect(screen.queryByTestId('task-list')).not.toBeInTheDocument();
  expect(dialog).toBeInTheDocument();
  expect(dialog).toContainElement(document.activeElement as HTMLElement);

  fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  const inRail = await accountButton();
  expect(document.getElementById('agents-rail')).toContainElement(inRail);
  expect(inRail).toHaveFocus();
});

it("stays open when the window narrows to a phone's width, then hands focus to the header's account button", async () => {
  render(page(run([])));
  const dialog = await openAboutFromTaskList();

  act(() => {
    media.phone = true;
    for (const listener of media.listeners) listener();
  });

  expect(screen.queryByTestId('task-list')).not.toBeInTheDocument();
  expect(dialog).toBeInTheDocument();
  expect(dialog).toContainElement(document.activeElement as HTMLElement);

  fireEvent.keyDown(dialog, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  const header = await accountButton();
  expect(screen.getByRole('banner')).toContainElement(header);
  expect(header).toHaveFocus();
});

it("on a phone, keeps the task list and About open when a credit link in About is tapped, and hands focus back to the list's account button", async () => {
  media.phone = true;
  // jsdom does not navigate; the link opens a new tab in a browser anyway.
  const stay = (event: Event) => event.preventDefault();
  document.addEventListener('click', stay);
  try {
    render(page(run([])));
    fireEvent.click(screen.getByRole('button', { name: 'Expand task list' }));
    const dialog = await openAboutFromTaskList();

    const seas = within(dialog).getByRole('link', { name: 'Harvard SEAS' });
    expect(seas).toHaveAttribute('target', '_blank');
    fireEvent.click(seas);

    expect(screen.getByTestId('task-list')).toBeInTheDocument();
    expect(dialog).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    const row = await accountButton();
    expect(screen.getByTestId('task-list')).toContainElement(row);
    expect(row).toHaveFocus();
  } finally {
    document.removeEventListener('click', stay);
  }
});
