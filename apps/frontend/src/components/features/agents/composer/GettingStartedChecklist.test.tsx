// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  getAgentConfig,
  listAgentConversations,
  type AgentConfigApi,
  type AgentConversationApi,
  type AgentJobApi,
} from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import { agentConfig, providedSource } from '@/test/connectionConfig';

import { MODEL_CONNECTIONS_CHANGED } from './modelConnectionEvents';
import { FirstRunProvider, NEW_TASK_PROMPT_ID } from '../firstRun';
import { GettingStartedChecklist } from './GettingStartedChecklist';
import { onGitHubAccessRequest } from '../githubReturn';
import { GettingStarted } from '../sidebar/GettingStarted';

const nav = vi.hoisted(() => ({ pathname: '/', push: vi.fn() }));

vi.mock('next/navigation', () => ({
  usePathname: () => nav.pathname,
  useRouter: () => ({ push: nav.push }),
}));

// The real translator alone: English outside a LocaleProvider, the reader's
// language inside one.
vi.mock('@/components/providers', async () => {
  const { useT } = await import('@/components/providers/LocaleProvider');
  return { useT };
});

vi.mock('@/lib/api/agents', () => ({
  getAgentConfig: vi.fn(),
  listAgentConversations: vi.fn(),
}));

// Leaving for GitHub is a real navigation; the test stands in for the browser.
import { githubAccessUrl, leaveFor } from '../githubAccess';
vi.mock('../githubAccess', () => ({ githubAccessUrl: vi.fn(), leaveFor: vi.fn() }));

function config(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    repos: [],
    runtimes: ['claude-code'],
    github_connected: false,
    github_install_url: '/agents/integrations',
    model_connections_enabled: true,
    model_connection_required: true,
    ...overrides,
  });
}

function newcomer(overrides: Partial<AgentConfigApi> = {}) {
  vi.mocked(listAgentConversations).mockResolvedValue({ conversations: [], next_cursor: null });
  vi.mocked(getAgentConfig).mockResolvedValue(config(overrides));
}

// The new-task page under the app shell: the box, the checklist under it, and
// the sidebar's row beside them. `pageHidden`: a phone's task list covers the page.
function newTaskPage({
  checklist = true,
  extra,
  pageHidden,
}: { checklist?: boolean; extra?: ReactNode; pageHidden?: boolean } = {}) {
  return (
    <FirstRunProvider userId="alice" pageHidden={pageHidden}>
      <textarea id={NEW_TASK_PROMPT_ID} aria-label="task" />
      {checklist ? <GettingStartedChecklist /> : null}
      <aside aria-label="Sidebar">
        <GettingStarted />
      </aside>
      {extra}
    </FirstRunProvider>
  );
}

const checklist = () => screen.findByRole('region', { name: 'Getting started' });

describe('GettingStartedChecklist', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    nav.pathname = '/';
    nav.push.mockReset();
    vi.mocked(getAgentConfig).mockReset();
    vi.mocked(listAgentConversations).mockReset();
    vi.mocked(githubAccessUrl).mockReset();
    vi.mocked(leaveFor).mockReset();
  });

  afterEach(() => cleanup());

  it('lists all four steps under the box, ticking the ones behind the owner', async () => {
    // A model the deployment provides: nothing to connect.
    newcomer({
      model_connection_required: false,
      provided_sources: [providedSource(['house-fast'])],
    });

    render(newTaskPage());

    const section = await checklist();
    expect(section).toHaveTextContent('1/4');
    const items = within(within(section).getByRole('list')).getAllByRole('listitem');
    expect(items).toHaveLength(4);
    // Behind them: ticked, said to be done, and nothing to press.
    expect(within(items[0]).getByText('Connect a model, done')).toHaveClass('sr-only');
    expect(within(items[0]).queryByRole('link')).not.toBeInTheDocument();
    expect(items.slice(1).map((item) => item.textContent)).toEqual([
      '2Connect GitHub',
      '3Grant a repository',
      '4Run your first task',
    ]);
    expect(within(section).getByRole('button', { name: 'Connect GitHub' })).toBeInTheDocument();
    expect(within(section).getByRole('button', { name: 'Grant a repository' })).toBeInTheDocument();
    expect(within(section).getByRole('link', { name: 'Run your first task' })).toHaveAttribute(
      'href',
      '/',
    );
  });

  it('names every step, and opens one GitHub step at a time without leaving', async () => {
    newcomer();

    render(newTaskPage());

    const list = within(await checklist()).getByRole('list');
    // Each step is one control, named for the step: none is announced without a name.
    const controls = [
      within(list).getByRole('link', { name: 'Connect a model' }),
      within(list).getByRole('button', { name: 'Connect GitHub', expanded: false }),
      within(list).getByRole('button', { name: 'Grant a repository', expanded: false }),
      within(list).getByRole('link', { name: 'Run your first task' }),
    ];
    expect([
      ...within(list).queryAllByRole('link'),
      ...within(list).queryAllByRole('button'),
    ]).toHaveLength(controls.length);
    const [, connect, repository] = controls;

    fireEvent.click(connect);
    expect(connect).toHaveAttribute('aria-expanded', 'true');
    expect(within(list).getByRole('button', { name: 'Continue to GitHub' })).toBeInTheDocument();

    fireEvent.click(repository);
    expect(connect).toHaveAttribute('aria-expanded', 'false');
    expect(repository).toHaveAttribute('aria-expanded', 'true');
    expect(within(list).getAllByRole('button', { name: 'Continue to GitHub' })).toHaveLength(1);
    expect(
      within(list).getByRole('button', { name: 'Continue to GitHub' }),
    ).toHaveAccessibleDescription(
      'Choose on GitHub which repositories, your own or an organization’s, Cloud Agent may work on. You can change the choice there at any time.',
    );
    expect(githubAccessUrl).not.toHaveBeenCalled();
    expect(leaveFor).not.toHaveBeenCalled();
  });

  it('ticks the model step itself when a connection is saved', async () => {
    newcomer();
    render(newTaskPage());

    const section = await checklist();
    expect(section).toHaveTextContent('0/4');
    expect(within(section).getByRole('link', { name: 'Connect a model' })).toHaveAttribute(
      'href',
      '/settings/models#settings-connections',
    );

    vi.mocked(getAgentConfig).mockResolvedValue(config({ model_connection_required: false }));
    window.dispatchEvent(new Event(MODEL_CONNECTIONS_CHANGED));

    await waitFor(() => expect(section).toHaveTextContent('1/4'));
    expect(within(section).getByText('Connect a model, done')).toBeInTheDocument();
    expect(within(section).queryByRole('link', { name: 'Connect a model' })).toBeNull();
  });

  it('asks to enable a disabled connection that could run', async () => {
    newcomer({ disabled_model_connections: 1 });

    render(newTaskPage());

    expect(
      within(await checklist()).getByRole('link', { name: 'Enable your model connection' }),
    ).toHaveAttribute('href', '/settings/models#settings-connections');
  });

  it('takes over from the sidebar row while it is on the page', async () => {
    newcomer();
    const view = render(newTaskPage());

    await checklist();
    // One getting-started block on the page, not the same step twice.
    expect(screen.getAllByRole('region', { name: 'Getting started' })).toHaveLength(1);
    expect(
      within(screen.getByRole('complementary', { name: 'Sidebar' })).queryByRole('region'),
    ).toBeNull();

    // Another page: the row is back.
    view.rerender(newTaskPage({ checklist: false }));
    expect(
      within(screen.getByRole('complementary', { name: 'Sidebar' })).getByRole('region', {
        name: 'Getting started',
      }),
    ).toHaveTextContent('0/4');
  });

  it('gives the row back while a phone’s task list covers the page', async () => {
    newcomer();
    const view = render(newTaskPage());
    await checklist();
    const sidebar = screen.getByRole('complementary', { name: 'Sidebar' });
    expect(within(sidebar).queryByRole('region')).toBeNull();

    // The layout hides the page under the open task list but keeps it mounted,
    // checklist included: the row is the only getting-started block in view.
    view.rerender(newTaskPage({ pageHidden: true }));
    expect(within(sidebar).getByRole('region', { name: 'Getting started' })).toHaveTextContent(
      '0/4',
    );

    // The list closed: the checklist is in view again, and the row steps back.
    view.rerender(newTaskPage({ pageHidden: false }));
    expect(within(sidebar).queryByRole('region')).toBeNull();
    expect(screen.getAllByRole('region', { name: 'Getting started' })).toHaveLength(1);
  });

  it('hands the trip to GitHub to the new-task box, which keeps the draft', async () => {
    newcomer({ model_connection_required: false });
    const take = vi.fn();
    const stop = onGitHubAccessRequest(take);
    try {
      render(newTaskPage());
      const section = await checklist();
      fireEvent.click(within(section).getByRole('button', { name: 'Grant a repository' }));
      fireEvent.click(within(section).getByRole('button', { name: 'Continue to GitHub' }));

      expect(take).toHaveBeenCalledWith('manage');
      expect(githubAccessUrl).not.toHaveBeenCalled();
    } finally {
      stop();
    }
  });

  it('hands the new-task box the caret for the first task', async () => {
    newcomer({ model_connection_required: false, github_connected: true, repos: ['o/r'] });

    render(newTaskPage());

    const section = await checklist();
    expect(section).toHaveTextContent('3/4');
    fireEvent.click(within(section).getByRole('link', { name: 'Run your first task' }));
    expect(screen.getByRole('textbox', { name: 'task' })).toHaveFocus();
  });

  it('is put away with the sidebar row by Skip, and both come back on Undo', async () => {
    newcomer();
    const view = render(newTaskPage());

    fireEvent.click(within(await checklist()).getByRole('button', { name: 'Skip' }), {
      detail: 1,
    });
    expect(screen.queryByRole('region', { name: 'Getting started' })).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Hidden. Bring it back in Settings.');
    expect(localStorage.getItem('agents.gettingStarted.skipped.alice')).toBe('1');

    fireEvent.click(screen.getByRole('button', { name: 'Undo' }), { detail: 1 });
    expect(await checklist()).toHaveTextContent('0/4');
    expect(screen.getAllByRole('region', { name: 'Getting started' })).toHaveLength(1);

    // Skipped and on another visit: neither the checklist nor the row.
    fireEvent.click(within(await checklist()).getByRole('button', { name: 'Skip' }), {
      detail: 1,
    });
    view.unmount();
    render(newTaskPage());
    await waitFor(() => expect(listAgentConversations).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole('region', { name: 'Getting started' })).not.toBeInTheDocument();
  });

  it('keeps a keyboard user in place: Skip hands focus to Undo, and Undo back', async () => {
    newcomer();
    render(newTaskPage());
    const skip = within(await checklist()).getByRole('button', { name: 'Skip' });

    skip.focus();
    fireEvent.click(skip, { detail: 0 });
    expect(screen.getByRole('button', { name: 'Undo' })).toHaveFocus();

    fireEvent.click(screen.getByRole('button', { name: 'Undo' }), { detail: 0 });
    expect(within(await checklist()).getByRole('button', { name: 'Skip' })).toHaveFocus();
  });

  it('is not there for someone with a conversation', async () => {
    vi.mocked(listAgentConversations).mockResolvedValue({
      conversations: [
        {
          job: { id: 'ajob_0', thread_id: 'thread_0' } as AgentJobApi,
          title: 'Earlier task',
          archived: true,
          last_activity_at: null,
        } satisfies AgentConversationApi,
      ],
      next_cursor: null,
    });

    render(newTaskPage());

    await waitFor(() => expect(listAgentConversations).toHaveBeenCalled());
    expect(screen.queryByRole('region', { name: 'Getting started' })).not.toBeInTheDocument();
    expect(getAgentConfig).not.toHaveBeenCalled();
  });

  it('shows nothing where there is nothing to set up', async () => {
    newcomer({ model_connections_enabled: false, github_install_url: null });

    render(newTaskPage());

    await waitFor(() => expect(getAgentConfig).toHaveBeenCalled());
    expect(screen.queryByRole('region', { name: 'Getting started' })).not.toBeInTheDocument();
  });

  describe('in Chinese', () => {
    beforeAll(async () => {
      await loadDictionary('zh-CN');
    });

    it('names each step and says which are done', async () => {
      newcomer({
        model_connection_required: false,
        provided_sources: [providedSource(['house-fast'])],
      });
      localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');

      render(<LocaleProvider>{newTaskPage()}</LocaleProvider>);

      const section = await screen.findByRole('region', { name: '新手指引' });
      expect(within(section).getByText('连接模型，已完成')).toBeInTheDocument();
      expect(within(section).getByRole('button', { name: '连接 GitHub' })).toBeInTheDocument();
      expect(within(section).getByRole('button', { name: '跳过' })).toBeInTheDocument();
    });

    it('says in Chinese what the GitHub step allows', async () => {
      newcomer({ model_connection_required: false });
      localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');

      render(<LocaleProvider>{newTaskPage()}</LocaleProvider>);

      const section = await screen.findByRole('region', { name: '新手指引' });
      fireEvent.click(within(section).getByRole('button', { name: '连接 GitHub' }));
      expect(
        within(section).getByRole('button', { name: '前往 GitHub' }),
      ).toHaveAccessibleDescription(
        '在 GitHub 上授权 Cloud Agent 后，Agent 可以以你的身份推送分支、开 PR，且只限每个任务所在的仓库。',
      );
    });
  });
});
