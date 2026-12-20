// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FirstRunProvider, useFirstRun } from '@/components/features/agents/firstRun';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  getAgentConfig,
  listAgentConversations,
  type AgentConversationApi,
  type AgentJobApi,
} from '@/lib/api/agents';
import { GettingStartedProgress, GettingStartedSettings } from './GettingStartedSettings';
import { agentConfig } from '@/test/connectionConfig';

vi.mock('next/navigation', () => ({
  usePathname: () => '/settings/getting-started',
  useRouter: () => ({ push: vi.fn() }),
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

    const section = await screen.findByRole('region', { name: 'Getting started' });
    const first = within(section).getByRole('button', { name: 'Show again' });
    first.focus();
    fireEvent.click(first);

    expect(within(section).getByRole('status')).toHaveTextContent('Shown');
    // Show again disappears, so keyboard focus moves to the confirmation in its place.
    expect(within(section).getByRole('status')).toHaveFocus();
    expect(within(section).queryByRole('button', { name: 'Show again' })).not.toBeInTheDocument();
    expect(window.localStorage.getItem(SKIPPED)).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Skip guide' }));
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    const show = screen.getByRole('button', { name: 'Show again' });
    show.focus();
    fireEvent.click(show);

    expect(screen.getByRole('status')).toHaveFocus();
    expect(window.localStorage.getItem(SKIPPED)).toBeNull();
  });

  it('explains the guide from the help button', async () => {
    window.localStorage.setItem(SKIPPED, '1');
    renderSettings(0);

    const help = await screen.findByRole('button', { name: 'What is getting started?' });
    expect(help).toHaveAccessibleDescription(
      'Takes you from connecting a model to your first task.',
    );
    expect(help).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(help);
    expect(help).toHaveAttribute('aria-expanded', 'true');
  });

  it.each([
    ['a newcomer who has not skipped it', 0, false],
    ['someone with a conversation, even with Skip remembered', 1, true],
  ])('is not offered to %s', async (_case, conversations, skipped) => {
    if (skipped) window.localStorage.setItem(SKIPPED, '1');
    renderSettings(conversations);

    await waitFor(() => expect(listAgentConversations).toHaveBeenCalled());
    await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    expect(screen.queryByRole('region', { name: 'Getting started' })).not.toBeInTheDocument();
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

  // The page listed its steps with no tick at all, so step 1 read as still to
  // do for an owner whose model was connected and who had run tasks.
  it('ticks the model, GitHub and the first task for an owner who has done them', async () => {
    renderProgress(2, {
      model_connection_required: false,
      github_connected: true,
      repos: ['owner/repository'],
    });

    const steps = screen.getByRole('list', { name: 'Getting started' });
    for (const done of [
      'Connect a model, done',
      'Connect GitHub, done',
      'Grant a repository, done',
      'Run your first task, done',
    ]) {
      expect(await within(steps).findByText(done)).toBeInTheDocument();
    }
    expect(within(steps).queryByRole('link')).not.toBeInTheDocument();
    expect(within(steps).queryByRole('button')).not.toBeInTheDocument();
  });

  it('leaves the steps still ahead as ways to take them', async () => {
    renderProgress(0, { model_connection_required: false });

    const steps = screen.getByRole('list', { name: 'Getting started' });
    expect(await within(steps).findByText('Connect a model, done')).toBeInTheDocument();
    expect(within(steps).getByRole('button', { name: 'Connect GitHub' })).toBeInTheDocument();
    expect(within(steps).getByRole('button', { name: 'Grant a repository' })).toBeInTheDocument();
    expect(within(steps).getByRole('link', { name: 'Run your first task' })).toHaveAttribute(
      'href',
      '/',
    );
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

  it('lists every step, none ticked, until the answer is in', () => {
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
    expect(within(steps).getByRole('link', { name: 'Connect a model' })).toHaveAttribute(
      'href',
      '/settings/models#settings-connections',
    );
    expect(within(steps).getAllByRole('listitem')).toHaveLength(4);
    expect(within(steps).queryByText(/, done$/)).not.toBeInTheDocument();
  });
});
