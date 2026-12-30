// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FirstRunProvider, useFirstRun } from '@/components/features/agents/composer/firstRun';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  getAgentConfig,
  listAgentConversations,
  type AgentConversationApi,
  type AgentJobApi,
} from '@/lib/api/agents';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { agentConfigKey } from '@/components/features/agents/lastAgentConfig';
import { GettingStartedProgress, GettingStartedSettings } from './GettingStartedSettings';
import { agentConfig, offering } from '@/test/connectionConfig';
import { press } from '@/test/heldRequest';

vi.mock('next/navigation', () => ({
  usePathname: () => '/settings/getting-started',
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<object>()),
  useSignedInAccount: () => 'alice',
}));
vi.mock('@/lib/api/agents', () => ({
  getAgentConfig: vi.fn(),
  listAgentConversations: vi.fn(),
}));

const SKIPPED = 'agents.gettingStarted.skipped.alice';

function SidebarSkip() {
  const firstRun = useFirstRun();
  return <button onClick={firstRun.skip}>Skip guide</button>;
}

function renderSettings(conversations: number) {
  vi.mocked(listAgentConversations).mockResolvedValue({
    conversations: Array.from(
      { length: conversations },
      (_, index): AgentConversationApi => ({
        job: { id: `job_${index}`, thread_id: `thread_${index}` } as AgentJobApi,
        title: 'A task',
        archived: false,
        last_activity_at: null,
      }),
    ),
    next_cursor: null,
  });
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({
      repos: [],
      runtimes: ['claude-code'],
      github_connected: false,
      github_install_url: '/agents/integrations',
    }),
  );
  return render(
    <LocaleProvider>
      <FirstRunProvider userId="alice">
        <GettingStartedSettings />
        <SidebarSkip />
      </FirstRunProvider>
    </LocaleProvider>,
  );
}

beforeEach(() => {
  window.localStorage.clear();
  vi.clearAllMocks();
});
afterEach(cleanup);

describe('getting started on the Setting page', () => {
  it('restores skipped guidance with focus on its confirmation, and again after a sidebar skip', async () => {
    window.localStorage.setItem(SKIPPED, '1');
    renderSettings(0);

    const first = await screen.findByRole('button', { name: 'Show again' });
    expect(screen.getByText('Getting started')).toBeInTheDocument();
    press(first);

    expect(screen.getByRole('status')).toHaveTextContent('Shown');
    expect(screen.getByRole('status')).toHaveFocus();
    expect(screen.queryByRole('button', { name: 'Show again' })).not.toBeInTheDocument();
    expect(window.localStorage.getItem(SKIPPED)).toBe('0');

    fireEvent.click(screen.getByRole('button', { name: 'Skip guide' }));
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    const show = screen.getByRole('button', { name: 'Show again' });
    press(show);

    expect(screen.getByRole('status')).toHaveFocus();
    expect(window.localStorage.getItem(SKIPPED)).toBe('0');
  });

  it('is offered to someone who skipped it with one task done and GitHub still ahead', async () => {
    window.localStorage.setItem(SKIPPED, '1');
    renderSettings(1);
    // The page lists the steps too, which is what reads them.
    render(
      <LocaleProvider>
        <FirstRunProvider userId="alice">
          <GettingStartedProgress />
          <GettingStartedSettings />
        </FirstRunProvider>
      </LocaleProvider>,
    );

    expect(await screen.findByRole('button', { name: 'Show again' })).toBeVisible();
  });

  it('names what Show again brings back', async () => {
    window.localStorage.setItem(SKIPPED, '1');
    renderSettings(0);

    expect(await screen.findByRole('button', { name: 'Show again' })).toBeVisible();
    expect(screen.getByText('Getting started')).toBeVisible();
  });

  it.each([
    ['a newcomer who has not skipped it', 0, false],
    ['someone with two conversations, even with Skip remembered', 2, true],
  ])('is not offered to %s', async (_case, conversations, skipped) => {
    if (skipped) window.localStorage.setItem(SKIPPED, '1');
    renderSettings(conversations);

    await waitFor(() => expect(listAgentConversations).toHaveBeenCalled());
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(screen.queryByRole('button', { name: 'Show again' })).not.toBeInTheDocument();
    expect(screen.queryByText('Getting started')).not.toBeInTheDocument();
  });
});

describe('the steps on the Getting started page', () => {
  function renderProgress(conversations: number, overrides: Parameters<typeof agentConfig>[0]) {
    vi.mocked(listAgentConversations).mockResolvedValue({
      conversations: Array.from(
        { length: conversations },
        (_, index): AgentConversationApi => ({
          job: { id: `job_${index}`, thread_id: `thread_${index}` } as AgentJobApi,
          title: 'A task',
          archived: false,
          last_activity_at: null,
        }),
      ),
      next_cursor: null,
    });
    vi.mocked(getAgentConfig).mockResolvedValue(
      agentConfig({
        runtimes: ['claude-code'],
        github_install_url: '/agents/integrations',
        ...overrides,
      }),
    );
    return render(
      <LocaleProvider>
        <FirstRunProvider userId="alice">
          <GettingStartedProgress />
        </FirstRunProvider>
      </LocaleProvider>,
    );
  }

  it('ticks the model, GitHub and the first task for an owner who has done them', async () => {
    renderProgress(2, {
      ...offering(['mine']),
      github_connected: true,
      repos: ['owner/repository'],
    });

    const steps = screen.getByRole('list', { name: 'Getting started' });
    for (const done of [
      'Connect a model, done',
      'Connect GitHub, done',
      'Choose repositories, done',
      'Run your first task, done',
    ]) {
      expect(await within(steps).findByText(done)).toBeInTheDocument();
    }
    expect(within(steps).queryByRole('link')).not.toBeInTheDocument();
    expect(within(steps).queryByRole('button')).not.toBeInTheDocument();
    expect(within(steps).getByText('1. Connect a model')).toBeInTheDocument();
    expect(within(steps).getAllByText('Done')).toHaveLength(4);
  });

  it('leaves the steps still ahead as ways to take them, repositories once GitHub is connected', async () => {
    renderProgress(0, offering(['mine']));

    const steps = screen.getByRole('list', { name: 'Getting started' });
    expect(await within(steps).findByText('Connect a model, done')).toBeInTheDocument();
    const task = within(steps).getByRole('link', { name: 'Run your first task' });
    expect(task).toHaveAttribute('href', '/');
    expect(task).toHaveTextContent(/^Start/);
    expect(within(steps).getByText('2. Run your first task')).toBeInTheDocument();
    expect(within(steps).getByRole('button', { name: 'Connect GitHub' })).toBeInTheDocument();
    expect(within(steps).getByText('4. Choose repositories')).toBeInTheDocument();
    expect(within(steps).queryByRole('button', { name: 'Choose repositories' })).toBeNull();
  });

  it('offers the repositories once GitHub is connected', async () => {
    renderProgress(1, { github_connected: true });

    const steps = screen.getByRole('list', { name: 'Getting started' });
    fireEvent.click(await within(steps).findByRole('button', { name: 'Choose repositories' }));
    expect(
      within(steps).getByRole('button', { name: 'Continue to GitHub' }),
    ).toHaveAccessibleDescription(/^Choose on GitHub which repositories/);
  });

  it('opens a GitHub step in place, with a named button that goes', async () => {
    renderProgress(0, { model_connection_required: false });

    const steps = screen.getByRole('list', { name: 'Getting started' });
    const connect = await within(steps).findByRole('button', {
      name: 'Connect GitHub',
      expanded: false,
    });
    fireEvent.click(connect);

    expect(connect).toHaveAttribute('aria-expanded', 'true');
    expect(
      within(steps).getByRole('button', { name: 'Continue to GitHub' }),
    ).toHaveAccessibleDescription(
      'Authorize Cloud Agent on GitHub so that agents can push branches and open pull requests as you, only in the repository each task works on.',
    );
  });

  it('lists the steps every site can have, none ticked, until the answer is in', () => {
    vi.mocked(listAgentConversations).mockReturnValue(new Promise(() => {}));
    vi.mocked(getAgentConfig).mockReturnValue(new Promise(() => {}));
    render(
      <LocaleProvider>
        <FirstRunProvider userId="alice">
          <GettingStartedProgress />
        </FirstRunProvider>
      </LocaleProvider>,
    );

    const steps = screen.getByRole('list', { name: 'Getting started' });
    // A model is a step only where the owner has to connect it.
    expect(within(steps).getByRole('link', { name: 'Run your first task' })).toHaveAttribute(
      'href',
      '/',
    );
    expect(within(steps).getAllByRole('listitem')).toHaveLength(3);
    expect(within(steps).queryByText(/, done$/)).not.toBeInTheDocument();
  });

  it('opens with the steps as the app last read them, while it reads them again', async () => {
    appQueryClient.setQueryData(
      agentConfigKey('alice'),
      agentConfig({ github_connected: true, repos: [], runtimes: ['claude-code'] }),
    );
    renderProgress(1, {}).unmount();
    vi.mocked(getAgentConfig).mockReturnValue(new Promise(() => {}));
    render(
      <LocaleProvider>
        <FirstRunProvider userId="alice">
          <GettingStartedProgress />
        </FirstRunProvider>
      </LocaleProvider>,
    );
    expect(await screen.findByText('Connect GitHub, done')).toBeInTheDocument();
    expect(screen.queryByText('Choose repositories, done')).not.toBeInTheDocument();
  });
});
