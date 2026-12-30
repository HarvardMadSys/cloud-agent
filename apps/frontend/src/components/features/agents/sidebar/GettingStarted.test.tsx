// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import {
  getAgentConfig,
  listAgentConversations,
  type AgentConfigApi,
  type AgentConversationApi,
  type AgentJobApi,
} from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import { agentConfig, offering, providedSource } from '@/test/connectionConfig';

import {
  FirstRunProvider,
  NEW_TASK_PROMPT_ID,
  useFirstRun,
  useGuideOnPage,
} from '@/components/features/agents/composer/firstRun';
import { GettingStarted } from './GettingStarted';
import { UNDO_SKIP_MS } from '@/components/features/agents/composer/GettingStartedSteps';
import { onGitHubAccessRequest } from '../githubReturn';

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
    model_connections_enabled: false,
    ...overrides,
  });
}

function conversation(archived = false): AgentConversationApi {
  return {
    job: { id: 'ajob_0', thread_id: 'thread_0' } as AgentJobApi,
    title: 'Earlier task',
    archived,
    last_activity_at: null,
  };
}

function newcomer(overrides: Partial<AgentConfigApi> = {}) {
  vi.mocked(listAgentConversations).mockResolvedValue({ conversations: [], next_cursor: null });
  vi.mocked(getAgentConfig).mockResolvedValue(config(overrides));
}

/** Somebody with one task, which the deployment's own model ran. */
function oneTask(overrides: Partial<AgentConfigApi> = {}, archived = false) {
  vi.mocked(listAgentConversations).mockResolvedValue({
    conversations: [conversation(archived)],
    next_cursor: null,
  });
  vi.mocked(getAgentConfig).mockResolvedValue(config(overrides));
}

function sidebar(extra?: ReactNode) {
  return render(
    <FirstRunProvider userId="alice">
      {extra}
      <GettingStarted />
    </FirstRunProvider>,
  );
}

describe('GettingStarted', () => {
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

  it('shows someone with one task the next step, and goes to GitHub for it', async () => {
    oneTask();
    vi.mocked(githubAccessUrl).mockResolvedValue('https://github.test/login/oauth/authorize');

    sidebar();

    const section = await screen.findByRole('region', { name: 'Getting started' });
    expect(section).toHaveTextContent('1/3');
    expect(screen.queryByText('Choose repositories')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Connect GitHub' }));
    fireEvent.click(screen.getByRole('button', { name: 'Continue to GitHub' }));

    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://github.test/login/oauth/authorize'),
    );
    expect(githubAccessUrl).toHaveBeenCalledWith('connect');
    expect(JSON.parse(sessionStorage.getItem('agents.github.return')!).value).toBe('/');
  });

  it('opens a GitHub step in place, saying what it allows, before anything leaves', async () => {
    oneTask();
    vi.mocked(githubAccessUrl).mockResolvedValue('https://github.test/login/oauth/authorize');

    sidebar();

    const step = await screen.findByRole('button', { name: 'Connect GitHub', expanded: false });
    expect(screen.queryByRole('button', { name: 'Continue to GitHub' })).not.toBeInTheDocument();

    fireEvent.click(step);

    expect(githubAccessUrl).not.toHaveBeenCalled();
    expect(leaveFor).not.toHaveBeenCalled();
    expect(sessionStorage.getItem('agents.github.return')).toBeNull();
    expect(step).toHaveAttribute('aria-expanded', 'true');
    const panel = document.getElementById(step.getAttribute('aria-controls') ?? '');
    expect(panel).not.toBeNull();
    const about =
      'Authorize Cloud Agent on GitHub so that agents can push branches and open pull requests as you, only in the repository each task works on.';
    expect(panel).toHaveTextContent(about);
    expect(
      within(panel!).getByRole('button', { name: 'Continue to GitHub' }),
    ).toHaveAccessibleDescription(about);

    fireEvent.click(step);
    expect(step).toHaveAttribute('aria-expanded', 'false');
    expect(step).not.toHaveAttribute('aria-controls');
    expect(screen.queryByRole('button', { name: 'Continue to GitHub' })).not.toBeInTheDocument();
    expect(githubAccessUrl).not.toHaveBeenCalled();
  });

  it('names the deployment as it is configured', async () => {
    oneTask({ github_connected: true, repos: [] });
    const site = {
      ...NEUTRAL_SITE_CONFIG,
      branding: { ...NEUTRAL_SITE_CONFIG.branding, appName: 'Example Agents' },
    };

    render(
      <SiteConfigProvider config={site}>
        <FirstRunProvider userId="alice">
          <GettingStarted />
        </FirstRunProvider>
      </SiteConfigProvider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Choose repositories' }));

    expect(
      screen.getByText(
        'Choose on GitHub which repositories, your own or an organization’s, Example Agents may work on. You can change the choice there at any time.',
      ),
    ).toBeInTheDocument();
  });

  it('keeps focus on Continue to GitHub while GitHub is opening', async () => {
    oneTask();
    vi.mocked(githubAccessUrl).mockReturnValue(new Promise(() => {}));

    sidebar();
    fireEvent.click(await screen.findByRole('button', { name: 'Connect GitHub' }));
    const go = screen.getByRole('button', { name: 'Continue to GitHub' });
    go.focus();
    fireEvent.click(go);

    // The same button, marked rather than disabled, so the browser keeps it focused.
    expect(go).toHaveAccessibleName('Opening GitHub…');
    expect(go).toHaveAttribute('aria-disabled', 'true');
    expect(go).toBeEnabled();
    expect(go).toHaveFocus();
    fireEvent.click(go);
    expect(githubAccessUrl).toHaveBeenCalledTimes(1);
  });

  it('remembers the trip when the step is closed and opened again', async () => {
    oneTask();
    vi.mocked(githubAccessUrl).mockReturnValue(new Promise(() => {}));

    sidebar();
    const step = await screen.findByRole('button', { name: 'Connect GitHub' });
    fireEvent.click(step);
    fireEvent.click(screen.getByRole('button', { name: 'Continue to GitHub' }));
    fireEvent.click(step);
    fireEvent.click(step);

    const again = screen.getByRole('button', { name: 'Opening GitHub…' });
    expect(again).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(again);
    expect(githubAccessUrl).toHaveBeenCalledTimes(1);
  });

  it('closes an open GitHub step when the next step comes', async () => {
    oneTask();
    const view = sidebar();
    fireEvent.click(await screen.findByRole('button', { name: 'Connect GitHub' }));
    expect(screen.getByRole('button', { name: 'Continue to GitHub' })).toBeInTheDocument();

    vi.mocked(getAgentConfig).mockResolvedValue(config({ github_connected: true }));
    nav.pathname = '/connected';
    view.rerender(
      <FirstRunProvider userId="alice">
        <GettingStarted />
      </FirstRunProvider>,
    );

    expect(
      await screen.findByRole('button', { name: 'Choose repositories', expanded: false }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Continue to GitHub' })).not.toBeInTheDocument();
  });

  it('hands the trip to the new-task box when one is on screen', async () => {
    oneTask();
    const take = vi.fn();
    const stop = onGitHubAccessRequest(take);
    try {
      sidebar();
      fireEvent.click(await screen.findByRole('button', { name: 'Connect GitHub' }));
      fireEvent.click(screen.getByRole('button', { name: 'Continue to GitHub' }));

      expect(take).toHaveBeenCalledWith('connect');
      expect(githubAccessUrl).not.toHaveBeenCalled();
    } finally {
      stop();
    }
  });

  it('asks for repository access once GitHub is connected', async () => {
    oneTask({ github_connected: true, repos: [] });
    vi.mocked(githubAccessUrl).mockResolvedValue(
      'https://github.test/apps/agent/installations/new',
    );

    sidebar();

    expect(await screen.findByRole('region', { name: 'Getting started' })).toHaveTextContent('2/3');
    fireEvent.click(screen.getByRole('button', { name: 'Choose repositories' }));
    fireEvent.click(screen.getByRole('button', { name: 'Continue to GitHub' }));
    await waitFor(() => expect(githubAccessUrl).toHaveBeenCalledWith('manage'));
  });

  it('starts with the first task for a newcomer, handing the new-task box the caret', async () => {
    newcomer({ github_connected: true, repos: ['owner/repository'] });

    sidebar(<textarea id={NEW_TASK_PROMPT_ID} aria-label="task" />);

    expect(await screen.findByRole('region', { name: 'Getting started' })).toHaveTextContent('2/3');
    const step = screen.getByRole('link', { name: 'Run your first task' });
    expect(step).toHaveAttribute('href', '/');
    fireEvent.click(step);
    expect(screen.getByRole('textbox', { name: 'task' })).toHaveFocus();
  });

  it('starts with the model connection, and goes to its settings for it', async () => {
    newcomer({ model_connections_enabled: true, model_connection_required: true });

    sidebar();

    expect(await screen.findByRole('region', { name: 'Getting started' })).toHaveTextContent('0/4');
    expect(screen.getByRole('link', { name: 'Connect a model' })).toHaveAttribute(
      'href',
      '/settings/models#settings-connections',
    );
    expect(screen.queryByText('Run your first task')).not.toBeInTheDocument();
  });

  it.each([[1, 'Enable your model connection']])(
    'with %i runnable disabled connections, says "%s" and goes to model connections',
    async (disabled, label) => {
      newcomer({
        model_connections_enabled: true,
        model_connection_required: true,
        disabled_model_connections: disabled,
      });

      sidebar();

      expect(await screen.findByRole('region', { name: 'Getting started' })).toHaveTextContent(
        '0/4',
      );
      expect(screen.getByRole('link', { name: label })).toHaveAttribute(
        'href',
        '/settings/models#settings-connections',
      );
      expect(screen.getAllByRole('link')).toHaveLength(1);
    },
  );

  describe('in Chinese', () => {
    beforeAll(async () => {
      await loadDictionary('zh-CN');
    });

    it.each([[1, '启用模型连接']])(
      'with %i runnable disabled connections, says %s',
      async (disabled, label) => {
        newcomer({
          model_connections_enabled: true,
          model_connection_required: true,
          disabled_model_connections: disabled,
        });
        localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');

        render(
          <LocaleProvider>
            <FirstRunProvider userId="alice">
              <GettingStarted />
            </FirstRunProvider>
          </LocaleProvider>,
        );

        expect(await screen.findByRole('region', { name: '新手指引' })).toBeInTheDocument();
        expect(screen.getByRole('link', { name: label })).toHaveAttribute(
          'href',
          '/settings/models#settings-connections',
        );
      },
    );
  });

  it('has no model step for someone the deployment gives a model', async () => {
    newcomer({
      model_connections_enabled: true,
      model_connection_required: false,
      model_connections: [],
      provided_sources: [providedSource(['house-fast'])],
    });

    sidebar();

    expect(await screen.findByRole('region', { name: 'Getting started' })).toHaveTextContent('0/3');
    expect(screen.queryByRole('link', { name: 'Connect a model' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Run your first task' })).toBeInTheDocument();
  });

  it('goes from the model to the first task where there is no GitHub to connect', async () => {
    newcomer({ ...offering(['mine']), github_install_url: null });

    sidebar();

    expect(await screen.findByRole('region', { name: 'Getting started' })).toHaveTextContent('1/2');
    expect(screen.getByRole('link', { name: 'Run your first task' })).toHaveAttribute('href', '/');
  });

  it('counts an archived task as the first one', async () => {
    oneTask({}, true);

    sidebar();

    expect(await screen.findByRole('button', { name: 'Connect GitHub' })).toBeInTheDocument();
  });

  it('stays away for someone with a second task', async () => {
    vi.mocked(listAgentConversations).mockResolvedValue({
      conversations: [conversation(), conversation(true)],
      next_cursor: null,
    });

    sidebar();

    await waitFor(() => expect(listAgentConversations).toHaveBeenCalled());
    expect(screen.queryByRole('region', { name: 'Getting started' })).not.toBeInTheDocument();
    expect(getAgentConfig).not.toHaveBeenCalled();
  });

  it('leaves the step to a page that says it, but not under a phone’s open task list', async () => {
    oneTask();
    function Page({ shown }: { shown: boolean }) {
      useGuideOnPage(shown);
      return null;
    }
    const app = (shown: boolean, pageHidden = false) => (
      <FirstRunProvider userId="alice" pageHidden={pageHidden}>
        <Page shown={shown} />
        <GettingStarted />
      </FirstRunProvider>
    );
    const row = () => screen.queryByRole('region', { name: 'Getting started' });
    const view = render(app(false));
    await waitFor(() => expect(row()).toBeInTheDocument());

    view.rerender(app(true));
    expect(row()).not.toBeInTheDocument();
    view.rerender(app(true, true));
    expect(row()).toBeInTheDocument();
  });

  it('is put away by Skip, says where it went, and stays away', async () => {
    newcomer();
    const view = sidebar();

    fireEvent.click(await screen.findByRole('button', { name: 'Skip' }), { detail: 1 });
    expect(screen.queryByRole('region', { name: 'Getting started' })).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Hidden. Bring it back in Settings.');

    view.unmount();
    sidebar();
    await waitFor(() => expect(listAgentConversations).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole('region', { name: 'Getting started' })).not.toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('comes straight back on Undo', async () => {
    newcomer();
    const view = sidebar();

    fireEvent.click(await screen.findByRole('button', { name: 'Skip' }), { detail: 1 });
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }), { detail: 1 });

    expect(screen.getByRole('region', { name: 'Getting started' })).toHaveTextContent('0/3');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();

    view.unmount();
    sidebar();
    expect(await screen.findByRole('region', { name: 'Getting started' })).toBeInTheDocument();
  });

  it('lets the note go after a few seconds, but not while it is pointed at', async () => {
    newcomer();
    sidebar();
    const skip = await screen.findByRole('button', { name: 'Skip' });

    vi.useFakeTimers();
    try {
      fireEvent.click(skip, { detail: 1 });
      const note = screen.getByRole('status');

      fireEvent.mouseEnter(note);
      act(() => vi.advanceTimersByTime(UNDO_SKIP_MS * 2));
      expect(note).toBeInTheDocument();

      fireEvent.mouseLeave(note);
      act(() => vi.advanceTimersByTime(UNDO_SKIP_MS - 1));
      expect(note).toBeInTheDocument();
      act(() => vi.advanceTimersByTime(1));
      expect(note).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
    expect(screen.queryByRole('region', { name: 'Getting started' })).not.toBeInTheDocument();
  });

  it('keeps a keyboard user in place: Skip hands focus to Undo, and Undo back', async () => {
    newcomer();
    sidebar();
    const skip = await screen.findByRole('button', { name: 'Skip' });

    // A press from the keyboard carries no click count.
    skip.focus();
    fireEvent.click(skip, { detail: 0 });
    const undo = screen.getByRole('button', { name: 'Undo' });
    expect(undo).toHaveFocus();

    fireEvent.click(undo, { detail: 0 });
    expect(screen.getByRole('button', { name: 'Skip' })).toHaveFocus();
  });

  it('drops the note when the row is brought back from Settings', async () => {
    newcomer();
    function Settings() {
      const { show } = useFirstRun();
      return (
        <button type="button" onClick={show}>
          Show again
        </button>
      );
    }
    sidebar(<Settings />);

    fireEvent.click(await screen.findByRole('button', { name: 'Skip' }), { detail: 1 });
    fireEvent.click(screen.getByRole('button', { name: 'Show again' }));

    expect(screen.getByRole('region', { name: 'Getting started' })).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('offers no step while GitHub is temporarily unavailable, when no task can start', async () => {
    newcomer({ github_load_status: 'unavailable' });

    sidebar();

    await waitFor(() => expect(getAgentConfig).toHaveBeenCalled());
    expect(screen.queryByRole('region', { name: 'Getting started' })).not.toBeInTheDocument();
  });

  it('ends with the first task when the deployment has no GitHub App', async () => {
    oneTask({ github_install_url: null });

    sidebar();

    await waitFor(() => expect(getAgentConfig).toHaveBeenCalled());
    expect(screen.queryByRole('region', { name: 'Getting started' })).not.toBeInTheDocument();
  });

  it('shows nothing outside the app shell', async () => {
    newcomer();

    render(<GettingStarted />);

    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(screen.queryByRole('region', { name: 'Getting started' })).not.toBeInTheDocument();
    expect(listAgentConversations).not.toHaveBeenCalled();
  });
});
