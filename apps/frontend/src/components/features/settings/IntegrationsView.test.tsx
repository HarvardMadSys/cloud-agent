// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider, useLocale } from '@/components/providers/LocaleProvider';
import {
  clearMemories,
  getMemories,
  getMemoryProjects,
  setMemoryEnabled,
  type AgentMemoryScope,
} from '@/lib/api/agentMemory';
import { getInsights, type WorkInsights } from '@/lib/api/insights';
import { getUserProfile } from '@/lib/api/userProfile';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { setPageHidden } from '@/test/pageVisibility';
import { IntegrationsView } from './IntegrationsView';
import {
  keepComposerConfig,
  keptComposerConfig,
} from '@/components/features/agents/composer/keptComposerConfig';
import { KeyboardShortcutsSettingsView } from './KeyboardShortcutsSettingsView';
import { MemorySettingsView } from './MemorySettingsView';
import { ModelsSettingsView } from './ModelsSettingsView';
import { MySettingsView } from './MySettingsView';
import { PluginsSettingsView } from './PluginsSettingsView';
import EnvironmentsPage from '@/app/(agents)/settings/environments/page';
import { SshServersSection } from '@/components/features/agents/ssh/SshServersSection';
import type { AgentIntegrationProviderApi, AgentIntegrationsApi } from '@/lib/api/agents';

vi.mock('@/components/features/agents/environment/EnvironmentManager', () => ({
  EnvironmentManager: () => <div data-testid="environment-manager" />,
}));

vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: { id: 'settings-owner' } } }),
  useSignedInAccount: () => 'settings-owner',
}));

import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn() }));
vi.mock('@/lib/api/userProfile', () => ({ getUserProfile: vi.fn(), saveUserProfile: vi.fn() }));
// The Models page lists personal model connections; this deployment offers none.
vi.mock('@/lib/api/modelConnections', () => ({
  MAX_MODELS: 16,
  listModelConnections: () =>
    Promise.resolve({ configured: true, enabled: false, connections: [] }),
  listKeptModels: () => Promise.resolve([]),
}));
// It lists the owner's kept sign-ins too; this owner has none.
vi.mock('@/lib/api/subscriptionLogins', () => ({
  getSubscriptionState: () => Promise.resolve({ kept: [], snapshots: [] }),
  forgetKeptSignIn: vi.fn(),
}));

vi.mock('@/lib/api/agents', () => ({
  getAgentConfig: vi.fn(),
  getAgentIntegrations: vi.fn(),
  disconnectAgentIntegration: vi.fn(),
  disconnectGitHubAccount: vi.fn(),
}));

vi.mock('@/lib/api/agentMemory', () => ({
  getMemories: vi.fn(),
  addMemory: vi.fn(),
  updateMemory: vi.fn(),
  deleteMemory: vi.fn(),
  restoreMemory: vi.fn(),
  clearMemories: vi.fn(),
  setMemoryEnabled: vi.fn(),
  setNativeImport: vi.fn(),
  getMemoryProjects: vi.fn(),
}));

vi.mock('@/lib/api/insights', () => ({ getInsights: vi.fn() }));

vi.mock('@/lib/api/mcp', () => ({
  listMcpConnections: vi.fn(),
  testMcpConnection: vi.fn(),
  disconnectMcpConnection: vi.fn(),
  authorizeMcpConnection: vi.fn(),
}));

// The SSH section has its own tests; here only which page loads it matters.
vi.mock('@/lib/api/sshServers', () => ({
  listSshServers: vi.fn(async () => ({ configured: true, servers: [] })),
  createSshServer: vi.fn(),
  updateSshServer: vi.fn(),
  scanSshServer: vi.fn(),
  verifySshServer: vi.fn(),
  rotateSshServerKey: vi.fn(),
  deleteSshServer: vi.fn(),
}));

import {
  disconnectAgentIntegration,
  disconnectGitHubAccount,
  getAgentConfig,
  getAgentIntegrations,
} from '@/lib/api/agents';
import { listMcpConnections } from '@/lib/api/mcp';
import { agentConfig } from '@/test/connectionConfig';
import { deferred } from '@/test/deferred';
import { agentMemory, agentMemoryScope } from '@/test/responses';

const mockedGetIntegrations = getAgentIntegrations as unknown as ReturnType<typeof vi.fn>;
const mockedDisconnect = disconnectAgentIntegration as unknown as ReturnType<typeof vi.fn>;
const mockedListMcpConnections = listMcpConnections as unknown as ReturnType<typeof vi.fn>;

const COMPANION = 'data:image/svg+xml;base64,Zml4ZWQ=';

const insights: WorkInsights = {
  avatar: {
    data_url: 'data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=',
    species: 'pikachu',
    style: 'illustrated',
  },
  suggestions: [
    {
      id: 'suggestion-1',
      title: 'Include a validation command',
      reason: 'Recent tasks often require test fixes.',
      action: 'Add the expected test command to future requests.',
      count: 2,
    },
  ],
};

const memory: AgentMemoryScope = agentMemoryScope({
  memories: [
    agentMemory({
      id: 'preference-1',
      content: 'Use small pull requests.',
      origin: 'agent',
      version: 0,
    }),
  ],
});

const integrations: AgentIntegrationsApi = {
  providers: [
    {
      provider: 'github',
      configured: true,
      connected: true,
      connect_url: 'https://github.com/apps/example/installations/new?state=signed',
      manage_url: null,
      capabilities: ['repository:read', 'pull_request:write'],
      accounts: [{ id: 'gh-42', label: 'HarvardMadSys', web_url: null }],
      repositories: [
        { id: '1', name: 'HarvardMadSys/a', web_url: null },
        { id: '2', name: 'HarvardMadSys/b', web_url: null },
      ],
      error: null,
      error_code: null,
      reconnect_reason: null,
      repositories_reading: false,
      withheld: [],
      load_status: 'ready',
    },
    {
      provider: 'gitlab',
      configured: true,
      connected: false,
      connect_url: 'https://gitlab.com/oauth/authorize?state=signed',
      manage_url: null,
      capabilities: ['repository:read'],
      accounts: [],
      repositories: [],
      error: null,
      error_code: null,
      reconnect_reason: null,
      repositories_reading: false,
      withheld: [],
      load_status: 'ready',
    },
  ],
};

function unloadedGithub(
  overrides: Partial<AgentIntegrationProviderApi> = {},
): AgentIntegrationProviderApi {
  return {
    provider: 'github',
    configured: false,
    connected: false,
    connect_url: null,
    manage_url: null,
    capabilities: [],
    accounts: [],
    repositories: [],
    error: null,
    error_code: null,
    reconnect_reason: null,
    repositories_reading: false,
    withheld: [],
    load_status: 'unavailable',
    ...overrides,
  };
}

beforeEach(() => {
  vi.mocked(getUserProfile).mockResolvedValue({
    email: 'owner@example.com',
    first_name: '',
    last_name: '',
    image_data_url: null,
    revision: 0,
    companion: 'pikachu',
    companion_chosen: false,
    companion_data_url: COMPANION,
  });
  localStorage.clear();
  document.documentElement.lang = 'en';
  vi.mocked(getAgentConfig).mockResolvedValue(
    agentConfig({
      repos: [],
      runtimes: ['codex'],
      github_connected: true,
      github_install_url: null,
    }),
  );
  vi.mocked(listSkills).mockResolvedValue([]);
  mockedListMcpConnections.mockResolvedValue({ connections: [], templates: [] });
  vi.mocked(getInsights).mockResolvedValue(insights);
  vi.mocked(getMemories).mockResolvedValue(memory);
  vi.mocked(getMemoryProjects).mockResolvedValue([]);
  vi.mocked(setMemoryEnabled).mockResolvedValue({ ...memory, enabled: false });
  vi.mocked(clearMemories).mockResolvedValue(undefined);
});

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe('IntegrationsView', () => {
  it('shows environment management even while the capability request is unavailable', async () => {
    vi.mocked(getAgentConfig).mockRejectedValue(new Error('Config unavailable'));
    mockedGetIntegrations.mockResolvedValue(integrations);
    render(<EnvironmentsPage />);
    expect(screen.getByTestId('environment-manager')).toBeInTheDocument();
  });
  it('shows connected source-control accounts independently of other settings', async () => {
    mockedGetIntegrations.mockResolvedValue(integrations);
    render(<IntegrationsView connectedProvider="github" />);
    expect(screen.getByRole('heading', { level: 1, name: 'Integrations' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Keyboard shortcuts' })).not.toBeInTheDocument();
    expect(
      await screen.findByText('Connected as HarvardMadSys · 2 repositories'),
    ).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('GitHub connected.');
    expect(screen.queryByRole('link', { name: /Connect/ })).not.toBeInTheDocument();
    expect(screen.getAllByText('Coming soon')).toHaveLength(1);
    expect(getUserProfile).not.toHaveBeenCalled();
    expect(getMemories).not.toHaveBeenCalled();
    expect(listSkills).not.toHaveBeenCalled();
    expect(listMcpConnections).not.toHaveBeenCalled();
  });
  it('keeps profile and notifications in My Settings', async () => {
    render(<MySettingsView />);
    expect(screen.getByRole('heading', { level: 1, name: 'General' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Profile' })).toBeInTheDocument();
    expect(screen.queryByText('Integrations & MCP')).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Notifications' })).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'Agent questions' })).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'Finished runs' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Keyboard shortcuts' })).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Memory' })).not.toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: 'Theme' })).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: 'Display language' })).not.toBeInTheDocument();
    expect(mockedGetIntegrations).not.toHaveBeenCalled();
    expect(listSkills).not.toHaveBeenCalled();
    expect(listMcpConnections).not.toHaveBeenCalled();
    await waitFor(() => expect(getUserProfile).toHaveBeenCalled());
    expect(getMemories).not.toHaveBeenCalled();
  });

  it('gives memory a page of its own that loads only memory', async () => {
    render(<MemorySettingsView />);
    expect(screen.getByRole('heading', { level: 1, name: 'Memory' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Memory' })).toBeInTheDocument();
    expect(screen.getByRole('tabpanel', { name: 'User memory' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Project memory' }));
    expect(screen.getByRole('combobox', { name: 'Project' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Profile' })).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Keyboard shortcuts' })).not.toBeInTheDocument();
    await waitFor(() => expect(getMemories).toHaveBeenCalled());
    expect(getUserProfile).not.toHaveBeenCalled();
    expect(mockedGetIntegrations).not.toHaveBeenCalled();
    expect(listSkills).not.toHaveBeenCalled();
    expect(listMcpConnections).not.toHaveBeenCalled();
  });

  it('gives keyboard shortcuts a page of their own that loads nothing', () => {
    render(<KeyboardShortcutsSettingsView />);
    expect(
      screen.getByRole('heading', { level: 1, name: 'Keyboard shortcuts' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Navigation' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Built-in shortcuts' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reset to defaults' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Memory' })).not.toBeInTheDocument();
    expect(getUserProfile).not.toHaveBeenCalled();
    expect(getMemories).not.toHaveBeenCalled();
    expect(mockedGetIntegrations).not.toHaveBeenCalled();
  });
  it('gives SSH connections a page of their own that loads only SSH servers', async () => {
    vi.mocked(listSshServers).mockResolvedValue({ configured: true, servers: [] });
    render(<SshServersSection />);
    expect(screen.getByRole('heading', { level: 1, name: 'SSH connections' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'SSH connections' })).toBeInTheDocument();
    await waitFor(() => expect(listSshServers).toHaveBeenCalled());
    expect(await screen.findByRole('button', { name: 'Add server' })).toBeEnabled();
    expect(mockedGetIntegrations).not.toHaveBeenCalled();
    expect(getUserProfile).not.toHaveBeenCalled();
    expect(listMcpConnections).not.toHaveBeenCalled();
  });

  it('groups skills with MCP servers and loads only their data', async () => {
    render(<PluginsSettingsView />);
    expect(screen.getByRole('heading', { level: 1, name: 'Plugins & MCPs' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 2, name: 'MCP servers' })).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Add server' })).toBeInTheDocument();
    expect(listSkills).toHaveBeenCalled();
    expect(mockedGetIntegrations).not.toHaveBeenCalled();
    expect(getUserProfile).not.toHaveBeenCalled();
    expect(getMemories).not.toHaveBeenCalled();
  });

  it("shows the account's fixed companion in Profile, independent of memory and insights", async () => {
    mockedGetIntegrations.mockResolvedValue(integrations);
    render(
      <>
        <MySettingsView />
        <MemorySettingsView />
      </>,
    );
    const image = await within(screen.getByRole('region', { name: 'Profile' })).findByRole('img', {
      name: 'Your Pokémon companion avatar',
    });
    expect(image).toHaveAttribute('src', COMPANION);
    fireEvent.click(screen.getByRole('tab', { name: 'Project memory' }));
    expect(screen.getByRole('tabpanel', { name: 'Project memory' })).toBeVisible();
    fireEvent.click(screen.getByRole('tab', { name: 'User memory' }));
    const section = screen.getByRole('tabpanel', { name: 'User memory' });
    fireEvent.click(await within(section).findByRole('switch', { name: 'Use memory' }));
    await waitFor(() => expect(setMemoryEnabled).toHaveBeenCalled());
    expect(image).toHaveAttribute('src', COMPANION);
    expect(getInsights).not.toHaveBeenCalled();
  });

  it('keeps the uploaded photo over the companion', async () => {
    const photo = 'data:image/png;base64,cGhvdG8=';
    vi.mocked(getUserProfile).mockResolvedValue({
      email: 'owner@example.com',
      first_name: '',
      last_name: '',
      image_data_url: photo,
      revision: 1,
      companion: 'pikachu',
      companion_chosen: false,
      companion_data_url: COMPANION,
    });
    mockedGetIntegrations.mockResolvedValue(integrations);
    render(<MySettingsView />);
    const profileSection = screen.getByRole('region', { name: 'Profile' });
    const image = await within(profileSection).findByRole('img', { name: 'Your profile image' });
    expect(image).toHaveAttribute('src', photo);
    expect(
      within(profileSection).queryByRole('img', { name: 'Your Pokémon companion avatar' }),
    ).not.toBeInTheDocument();
  });

  it('manages memories on the Memory page while suggestions live on the homepage', async () => {
    mockedGetIntegrations.mockResolvedValue(integrations);
    render(<MemorySettingsView />);

    const section = screen.getByRole('tabpanel', { name: 'User memory' });
    expect(await within(section).findByText(memory.memories[0].content)).toBeInTheDocument();
    expect(within(section).getByText('Saved by an agent')).toBeInTheDocument();
    expect(within(section).queryByRole('button', { name: 'Consolidate' })).not.toBeInTheDocument();
    expect(within(section).queryByRole('img')).not.toBeInTheDocument();
    expect(within(section).queryByText(insights.suggestions[0].title)).not.toBeInTheDocument();
    const toggle = within(section).getByRole('switch', { name: 'Use memory' });
    vi.mocked(setMemoryEnabled).mockResolvedValueOnce({ ...memory, enabled: false });
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).not.toBeChecked());
    expect(setMemoryEnabled).toHaveBeenCalledWith(null, false, expect.any(AbortSignal));
    expect(within(section).getByText(/tasks do not see these memories/)).toBeInTheDocument();

    fireEvent.click(within(section).getByRole('button', { name: 'Clear' }));
    expect(clearMemories).not.toHaveBeenCalled();
    vi.mocked(getMemories).mockResolvedValueOnce({ ...memory, memories: [] });
    fireEvent.click(within(section).getByRole('button', { name: 'Yes, clear' }));
    await within(section).findByText(/No memories yet/);
    expect(clearMemories).toHaveBeenCalledWith(null, expect.any(AbortSignal));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('translates My Settings, Memory and Keyboard shortcuts into Chinese', async () => {
    await loadDictionary('zh-CN');
    mockedGetIntegrations.mockResolvedValue(integrations);
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <MySettingsView />
        <MemorySettingsView />
        <KeyboardShortcutsSettingsView />
      </LocaleProvider>,
    );

    expect(await screen.findByRole('heading', { level: 1, name: '通用' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: '个人资料' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1, name: '记忆' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: '记忆' })).toBeInTheDocument();
    const section = screen.getByRole('tabpanel', { name: '用户记忆' });
    await within(section).findByRole('switch', { name: '启用记忆' });
    expect(within(section).queryByRole('img')).not.toBeInTheDocument();
    expect(within(section).getByRole('switch', { name: '启用记忆' })).toBeChecked();
    expect(within(section).queryByRole('heading', { name: '建议' })).not.toBeInTheDocument();
    expect(screen.getByRole('tab', { name: '项目记忆' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1, name: '键盘快捷键' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: '导航' })).toBeInTheDocument();
  });

  it('marks providers that need operator configuration', async () => {
    mockedGetIntegrations.mockResolvedValue({ providers: [] });

    render(<IntegrationsView />);

    expect(await screen.findAllByText('Admin setup required')).toHaveLength(1);
    expect(screen.getAllByText('Coming soon')).toHaveLength(1);
  });

  it('keeps a connected account on screen, and removable, while the App is unavailable', async () => {
    mockedGetIntegrations.mockResolvedValue({
      providers: [
        unloadedGithub({ connected: true, accounts: integrations.providers[0].accounts }),
        integrations.providers[1],
      ],
    });

    render(<IntegrationsView />);

    // The accounts are the row's description, the state the words beside it.
    expect(await screen.findByText('HarvardMadSys')).toBeInTheDocument();
    expect(screen.getByText('Temporarily unavailable')).toBeInTheDocument();
    expect(screen.queryByText(/Connected/)).not.toBeInTheDocument();
    expect(screen.queryByText('Reauthorize GitHub')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Manage GitHub' }));
    expect(screen.getByRole('menuitem', { name: 'Disconnect GitHub' })).toBeInTheDocument();
  });

  it('looks again while GitHub is unavailable, and stops once it is back', async () => {
    vi.useFakeTimers();
    try {
      mockedGetIntegrations
        .mockResolvedValueOnce({ providers: [unloadedGithub(), integrations.providers[1]] })
        .mockResolvedValue(integrations);
      await act(async () => {
        render(<IntegrationsView />);
      });
      // "Admin setup required" sent operators to check configuration that was already correct
      // (#47).
      expect(screen.getByText('Temporarily unavailable')).toBeInTheDocument();
      expect(screen.queryByText('Admin setup required')).not.toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000);
      });

      expect(screen.getByText('Connected as HarvardMadSys · 2 repositories')).toBeInTheDocument();
      const calls = mockedGetIntegrations.mock.calls.length;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(90_000);
      });
      expect(mockedGetIntegrations).toHaveBeenCalledTimes(calls);
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not look again for GitHub while the page is hidden', async () => {
    vi.useFakeTimers();
    try {
      mockedGetIntegrations.mockResolvedValue({
        providers: [unloadedGithub(), integrations.providers[1]],
      });
      await act(async () => {
        render(<IntegrationsView />);
      });
      const calls = mockedGetIntegrations.mock.calls.length;
      act(() => setPageHidden(true));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(120_000);
      });
      expect(mockedGetIntegrations).toHaveBeenCalledTimes(calls);
      await act(async () => setPageHidden(false));
      expect(mockedGetIntegrations).toHaveBeenCalledTimes(calls + 1);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000);
      });
      expect(mockedGetIntegrations).toHaveBeenCalledTimes(calls + 2);
    } finally {
      setPageHidden(false);
      vi.useRealTimers();
    }
  });

  it('never lets an older re-check undo a disconnect made after it was sent', async () => {
    // A re-check sent before a disconnect can answer after the reload that followed it.
    vi.useFakeTimers();
    try {
      const connectedWhileDown: AgentIntegrationsApi = {
        providers: [
          unloadedGithub({ connected: true, accounts: integrations.providers[0].accounts }),
          integrations.providers[1],
        ],
      };
      const held = deferred<AgentIntegrationsApi>();
      mockedGetIntegrations
        .mockResolvedValueOnce(connectedWhileDown)
        .mockImplementationOnce(() => held.promise)
        .mockResolvedValue({ providers: [unloadedGithub(), integrations.providers[1]] });
      vi.mocked(disconnectGitHubAccount).mockResolvedValue({
        providers: [unloadedGithub(), integrations.providers[1]],
      });
      await act(async () => {
        render(<IntegrationsView />);
      });
      expect(screen.getByText('HarvardMadSys')).toBeInTheDocument();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000); // the re-check goes out, unanswered
      });
      fireEvent.click(screen.getByRole('button', { name: 'Manage GitHub' }));
      fireEvent.click(screen.getByRole('menuitem', { name: 'Disconnect GitHub' }));
      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(screen.queryByText('HarvardMadSys')).not.toBeInTheDocument();

      await act(async () => {
        held.resolve(connectedWhileDown);
        await vi.advanceTimersByTimeAsync(0);
      });

      expect(screen.queryByText('HarvardMadSys')).not.toBeInTheDocument();
      expect(screen.getByText('Temporarily unavailable')).toBeInTheDocument();
      expect(screen.queryByLabelText('Loading GitHub')).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not keep asking about a GitLab that failed to load', async () => {
    vi.useFakeTimers();
    try {
      mockedGetIntegrations.mockResolvedValue({
        providers: [
          integrations.providers[0],
          {
            ...integrations.providers[1],
            configured: false,
            connect_url: null,
            load_status: 'unavailable',
          },
        ],
      });
      await act(async () => {
        render(<IntegrationsView />);
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(90_000);
      });

      expect(mockedGetIntegrations).toHaveBeenCalledTimes(1);
      expect(screen.getByText('Coming soon')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not trust the callback query string as connection status', async () => {
    mockedGetIntegrations.mockResolvedValue({
      providers: integrations.providers.map((provider) => ({
        ...provider,
        connected: false,
        accounts: [],
        repositories: [],
      })),
    });

    render(<IntegrationsView connectedProvider="github" />);

    await screen.findByRole('link', { name: /Connect/ });
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('still lets a user disconnect a stored account after provider setup is removed', async () => {
    mockedGetIntegrations.mockResolvedValue({
      providers: [{ ...integrations.providers[0], configured: false, connect_url: null }],
    });

    render(<IntegrationsView />);

    await screen.findByText('Connected as HarvardMadSys · 2 repositories');
    expect(screen.getByRole('button', { name: 'Manage GitHub' })).toBeInTheDocument();
    expect(screen.queryAllByText('Admin setup required')).toHaveLength(0);
  });

  it('offers a repository configuration link for a connected installation', async () => {
    mockedGetIntegrations.mockResolvedValue({
      providers: [
        {
          ...integrations.providers[0],
          manage_url: 'https://github.com/apps/example/installations/new?state=manage',
        },
        integrations.providers[1],
      ],
    });

    render(<IntegrationsView />);

    await screen.findByText('Connected as HarvardMadSys · 2 repositories');

    expect(screen.getByRole('link', { name: 'Configure repositories' })).toHaveAttribute(
      'href',
      'https://github.com/apps/example/installations/new?state=manage',
    );
  });

  it('opens the Manage menu with arrows, closes it on Escape, and returns focus', async () => {
    mockedGetIntegrations.mockResolvedValue(integrations);
    render(<IntegrationsView />);
    await screen.findByText('Connected as HarvardMadSys · 2 repositories');
    const trigger = screen.getByRole('button', { name: 'Manage GitHub' });
    fireEvent.keyDown(trigger, { key: 'ArrowDown' });
    const menu = screen.getByRole('menu', { name: 'Manage GitHub' });
    expect(within(menu).getByRole('menuitem', { name: 'Disconnect GitHub' })).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'Escape' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();

    fireEvent.click(trigger);
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('disconnects GitHub as a whole and shows the state the service answers', async () => {
    mockedGetIntegrations.mockResolvedValue(integrations);
    vi.mocked(disconnectGitHubAccount).mockResolvedValue({
      providers: [
        { ...integrations.providers[0], connected: false, accounts: [], repositories: [] },
        integrations.providers[1],
      ],
    });

    keepComposerConfig('settings-owner', { config: agentConfig(), sentAt: Date.now() });
    render(<IntegrationsView />);
    await screen.findByText('Connected as HarvardMadSys · 2 repositories');
    fireEvent.click(screen.getByRole('button', { name: 'Manage GitHub' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Disconnect GitHub' }));
    expect(keptComposerConfig('settings-owner')).not.toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));

    expect(await screen.findByRole('status')).toHaveTextContent('GitHub disconnected.');
    // The next New task must not open on repositories the account has just given up.
    expect(keptComposerConfig('settings-owner')).toBeNull();
    expect(screen.queryByText(/Connected as/)).not.toBeInTheDocument();
    expect(mockedDisconnect).not.toHaveBeenCalled();
    expect(mockedGetIntegrations).toHaveBeenCalledTimes(1);
  });

  it('ends the skeleton of a reload that a disconnect overtook', async () => {
    // The disconnect's answer is the page's state: the reload sent before it is dropped, and its
    // skeleton goes too.
    const held = deferred<AgentIntegrationsApi>();
    mockedGetIntegrations
      .mockResolvedValueOnce(integrations)
      .mockRejectedValueOnce(new Error('GitHub did not answer in time.'))
      .mockReturnValueOnce(held.promise);
    vi.mocked(disconnectGitHubAccount).mockResolvedValue({
      providers: [
        { ...integrations.providers[0], connected: false, accounts: [], repositories: [] },
        integrations.providers[1],
      ],
    });
    const first = render(<IntegrationsView />);
    await screen.findByText('Connected as HarvardMadSys · 2 repositories');
    first.unmount();
    // The next visit shows the last answer, and offers Retry once its own read has failed.
    render(<IntegrationsView />);
    fireEvent.click(screen.getByRole('button', { name: 'Manage GitHub' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Disconnect GitHub' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
    expect(screen.getByLabelText('Loading GitHub')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));
    expect(await screen.findByRole('status')).toHaveTextContent('GitHub disconnected.');
    await act(async () => held.resolve(integrations));

    expect(screen.queryByLabelText('Loading GitHub')).not.toBeInTheDocument();
    expect(screen.queryByText('Loading connection status…')).not.toBeInTheDocument();
    expect(screen.queryByText(/Connected as/)).not.toBeInTheDocument();
  });

  it('opens with the last answer, but not with links that may have run out', async () => {
    mockedGetIntegrations.mockResolvedValueOnce(integrations);
    const first = render(<IntegrationsView />);
    await screen.findByText('Connected as HarvardMadSys · 2 repositories');
    first.unmount();

    mockedGetIntegrations.mockReturnValueOnce(new Promise(() => undefined));
    const second = render(<IntegrationsView />);
    expect(screen.getByText('Connected as HarvardMadSys · 2 repositories')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Manage GitHub' })).toBeInTheDocument();
    second.unmount();

    vi.useFakeTimers({ toFake: ['Date'], now: Date.now() + 9 * 60_000 });
    try {
      const held = deferred<AgentIntegrationsApi>();
      mockedGetIntegrations.mockReturnValueOnce(held.promise);
      render(<IntegrationsView />);
      expect(screen.getByText('Connected as HarvardMadSys · 2 repositories')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Manage GitHub' })).not.toBeInTheDocument();
      await act(async () => held.resolve(integrations));
      expect(screen.getByRole('button', { name: 'Manage GitHub' })).toBeInTheDocument();
      cleanup();

      // Where they cannot be read again either, only Retry is offered.
      vi.setSystemTime(Date.now() + 9 * 60_000);
      mockedGetIntegrations.mockRejectedValueOnce(new Error('GitHub did not answer in time.'));
      render(<IntegrationsView />);
      await act(async () => undefined);
      expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Manage GitHub' })).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('tries a failed disconnect again from its confirmation, not by reading the page again', async () => {
    mockedGetIntegrations.mockResolvedValue(integrations);
    vi.mocked(disconnectGitHubAccount)
      .mockRejectedValueOnce(new Error('GitHub did not answer in time.'))
      .mockResolvedValueOnce({
        providers: [
          { ...integrations.providers[0], connected: false, accounts: [], repositories: [] },
          integrations.providers[1],
        ],
      });
    render(<IntegrationsView />);
    await screen.findByText('Connected as HarvardMadSys · 2 repositories');
    fireEvent.click(screen.getByRole('button', { name: 'Manage GitHub' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Disconnect GitHub' }));
    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('GitHub did not answer in time.');
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
    expect(screen.getByText(/^Disconnect GitHub\?/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));
    expect(await screen.findByRole('status')).toHaveTextContent('GitHub disconnected.');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(disconnectGitHubAccount).toHaveBeenCalledTimes(2);
    expect(mockedGetIntegrations).toHaveBeenCalledTimes(1);
  });

  it('asks before disconnecting GitHub or a GitLab account', async () => {
    const gitlab = {
      ...integrations.providers[1],
      connected: true,
      accounts: [{ id: 'gl-7', label: 'murphy' }],
    };
    mockedGetIntegrations.mockResolvedValue({ providers: [integrations.providers[0], gitlab] });
    mockedDisconnect.mockResolvedValue(undefined);

    render(<IntegrationsView />);
    await screen.findByText('Connected as HarvardMadSys · 2 repositories');
    const githubMenu = screen.getByRole('button', { name: 'Manage GitHub' });
    const gitlabMenu = screen.getByRole('button', { name: 'Manage GitLab' });
    fireEvent.click(githubMenu);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Disconnect GitHub' }));
    expect(screen.getByText(/^Disconnect GitHub\?/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByText(/^Disconnect GitHub\?/)).not.toBeInTheDocument();
    expect(disconnectGitHubAccount).not.toHaveBeenCalled();

    fireEvent.click(gitlabMenu);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Disconnect murphy' }));
    expect(screen.getByText(/^Disconnect murphy\?/)).toBeInTheDocument();
    expect(mockedDisconnect).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));

    expect(await screen.findByRole('status')).toHaveTextContent('murphy disconnected.');
    expect(mockedDisconnect).toHaveBeenCalledExactlyOnceWith('gitlab', 'gl-7');
    expect(disconnectGitHubAccount).not.toHaveBeenCalled();
    expect(screen.queryByText(/^Disconnect murphy\?/)).not.toBeInTheDocument();
  });

  it('says that GitHub cannot be reached, and looks again until it is', async () => {
    vi.useFakeTimers();
    try {
      mockedGetIntegrations
        .mockResolvedValueOnce({
          providers: [
            {
              ...integrations.providers[0],
              repositories: [],
              error: 'GitHub repositories are temporarily unavailable.',
              error_code: 'unreachable',
            },
            integrations.providers[1],
          ],
        })
        .mockResolvedValue(integrations);
      await act(async () => {
        render(<IntegrationsView />);
      });
      expect(
        screen.getByText(
          'Connected as HarvardMadSys · GitHub cannot be reached, some repositories may be missing',
        ),
      ).toBeInTheDocument();
      expect(screen.getByText('Temporarily unavailable')).toBeInTheDocument();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000);
      });
      expect(screen.getByText('Connected as HarvardMadSys · 2 repositories')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('names the organizations that withhold repositories, and what to do', async () => {
    mockedGetIntegrations.mockResolvedValue({
      providers: [
        {
          ...integrations.providers[0],
          withheld: [
            {
              organization: 'acme',
              reason: 'single_sign_on',
              sign_on_url: 'https://github.com/orgs/acme/sso',
            },
            { organization: 'globex', reason: 'ip_allow_list', sign_on_url: null },
            { organization: 'initech', reason: 'app_suspended', sign_on_url: null },
          ],
        },
        integrations.providers[1],
      ],
    });
    render(<IntegrationsView />);
    expect(await screen.findByText(/^acme opens its repositories only after/)).toBeVisible();
    expect(screen.getByRole('link', { name: 'Sign in to acme' })).toHaveAttribute(
      'href',
      'https://github.com/orgs/acme/sso',
    );
    expect(screen.getByRole('link', { name: 'Reauthorize GitHub' })).toHaveAttribute(
      'href',
      'https://github.com/apps/example/installations/new?state=signed',
    );
    expect(screen.getByText(/^globex opens its repositories only to addresses/)).toBeVisible();
    expect(screen.getByText(/^The GitHub App is suspended for initech/)).toBeVisible();
    expect(screen.queryByText(/cannot be reached/)).toBeNull();
  });

  it('tells of an organization that GitHub does not name', async () => {
    mockedGetIntegrations.mockResolvedValue({
      providers: [
        {
          ...integrations.providers[0],
          withheld: [{ organization: null, reason: 'single_sign_on', sign_on_url: null }],
        },
        integrations.providers[1],
      ],
    });
    render(<IntegrationsView />);
    expect(
      await screen.findByText(/^An organization that requires its single sign-on is left out/),
    ).toBeVisible();
    expect(screen.queryByRole('link', { name: /^Sign in to/ })).toBeNull();
    expect(screen.getByRole('link', { name: 'Reauthorize GitHub' })).toBeVisible();
  });

  it('shows a provider that an older service describes without the field', async () => {
    const { withheld: _withheld, ...older } = integrations.providers[0];
    mockedGetIntegrations.mockResolvedValue({
      providers: [older as AgentIntegrationProviderApi, integrations.providers[1]],
    });
    render(<IntegrationsView />);
    expect(
      await screen.findByText('Connected as HarvardMadSys · 2 repositories'),
    ).toBeInTheDocument();
  });

  it('says that the repositories are still being read, and looks again soon', async () => {
    vi.useFakeTimers();
    try {
      const reading = {
        providers: [
          { ...integrations.providers[0], repositories: [], repositories_reading: true },
          integrations.providers[1],
        ],
      };
      mockedGetIntegrations.mockResolvedValueOnce(reading).mockResolvedValueOnce(reading);
      mockedGetIntegrations.mockResolvedValue(integrations);
      await act(async () => {
        render(<IntegrationsView />);
      });
      const row = 'Connected as HarvardMadSys · still reading your repositories…';
      expect(screen.getByText(row)).toBeInTheDocument();
      expect(screen.queryByText('Temporarily unavailable')).toBeNull();
      await act(async () => vi.advanceTimersByTimeAsync(10_000));
      expect(screen.getByText(row)).toBeInTheDocument();
      await act(async () => vi.advanceTimersByTimeAsync(10_000));
      expect(screen.getByText('Connected as HarvardMadSys · 2 repositories')).toBeInTheDocument();
      await act(async () => vi.advanceTimersByTimeAsync(60_000));
      expect(mockedGetIntegrations).toHaveBeenCalledTimes(3);
    } finally {
      vi.useRealTimers();
    }
  });

  it('offers to reauthorize a GitLab whose access has ended', async () => {
    mockedGetIntegrations.mockResolvedValue({
      providers: [
        {
          ...integrations.providers[1],
          connected: true,
          connect_url: 'https://gitlab.com/oauth/authorize?state=again',
          accounts: [{ id: 'gl-7', label: 'murphy' }],
          error: 'GitLab access has ended. Reauthorize GitLab.',
          error_code: 'reconnect',
        },
      ],
    });
    render(<IntegrationsView />);
    expect(await screen.findByText('Access to GitLab has ended.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Reauthorize GitLab' })).toHaveAttribute(
      'href',
      'https://gitlab.com/oauth/authorize?state=again',
    );
  });

  it('says why GitHub has to be reauthorized once this site uses another address for it', async () => {
    mockedGetIntegrations.mockResolvedValue({
      providers: [
        {
          ...integrations.providers[0],
          connected: true,
          connect_url: 'https://github.com/login/oauth/authorize?state=again',
          accounts: [{ id: '7', label: 'murphy' }],
          error: 'The address of GitHub changed on this site. Reauthorize GitHub.',
          error_code: 'reconnect',
          reconnect_reason: 'address_changed',
        },
      ],
    });
    render(<IntegrationsView />);
    expect(
      await screen.findByText('This site uses another address for GitHub now.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Reauthorize GitHub' })).toBeInTheDocument();
  });

  it('says that GitHub keeps the authorization that was made at another address', async () => {
    const github = { ...integrations.providers[0], connected: true };
    mockedGetIntegrations.mockResolvedValue({
      providers: [{ ...github, error_code: 'reconnect', reconnect_reason: 'address_changed' }],
    });
    vi.mocked(disconnectGitHubAccount).mockResolvedValue({
      providers: [{ ...github, connected: false, accounts: [], repositories: [] }],
    });
    render(<IntegrationsView />);
    fireEvent.click(await screen.findByRole('button', { name: 'Manage GitHub' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Disconnect GitHub' }));
    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));
    expect(await screen.findByRole('status')).toHaveTextContent(
      'GitHub disconnected here. GitHub still lists the authorization: remove it in your settings there.',
    );
  });

  it('keeps a connected GitLab account manageable', async () => {
    // "Coming soon" replaces the invitation to connect, not the way out of a connection.
    mockedGetIntegrations.mockResolvedValue({
      providers: [
        {
          ...integrations.providers[1],
          connected: true,
          accounts: [{ id: 'gl-7', label: 'murphy' }],
        },
      ],
    });

    render(<IntegrationsView />);

    expect(await screen.findByRole('button', { name: 'Manage GitLab' })).toBeInTheDocument();
    expect(screen.queryAllByText('Coming soon')).toHaveLength(0);
  });
});

describe('IntegrationsView in Chinese', () => {
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  function renderInChinese(view: React.ReactNode) {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    return render(<LocaleProvider>{view}</LocaleProvider>);
  }

  function LanguageMenu() {
    const { setLocale } = useLocale();
    return (
      <>
        <button type="button" onClick={() => setLocale('zh-CN')}>
          简体中文
        </button>
        <button type="button" onClick={() => setLocale('en')}>
          English
        </button>
      </>
    );
  }

  function renderSwitchable(view: React.ReactNode) {
    return render(
      <LocaleProvider>
        <LanguageMenu />
        {view}
      </LocaleProvider>,
    );
  }

  it('names the providers, their state and their actions in Chinese', async () => {
    mockedGetIntegrations.mockResolvedValue({
      providers: [
        {
          ...integrations.providers[0],
          accounts: [
            { id: 'gh-42', label: 'HarvardMadSys' },
            { id: 'gh-43', label: 'realtmxi' },
          ],
          manage_url: 'https://github.com/apps/example/installations/new?state=manage',
        },
        integrations.providers[1],
      ],
    });
    renderInChinese(<IntegrationsView connectedProvider="github" />);

    expect(
      await screen.findByText('已连接：HarvardMadSys、realtmxi · 2 个仓库'),
    ).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 2, name: '代码托管' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('已连接 GitHub。');
    expect(screen.getByText('暂不支持在 GitLab 上运行任务和合并请求。')).toBeInTheDocument();
    expect(screen.getByText('即将推出')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '配置仓库' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '管理 GitHub' }));
    expect(screen.getByRole('menu', { name: '管理 GitHub' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('menuitem', { name: '断开 GitHub' }));
    expect(screen.getByText('断开 GitHub？重新连接之前，Agent 将无法使用它。')).toBeVisible();
  });

  it('says in Chinese that a provider cannot be reached or has to be authorized again', async () => {
    const [github, gitlab] = integrations.providers;
    mockedGetIntegrations.mockResolvedValue({
      providers: [
        { ...github, error: 'GitHub is unavailable.', error_code: 'unreachable' },
        { ...gitlab, connected: true, error: 'GitLab access ended.', error_code: 'reconnect' },
      ],
    });
    renderInChinese(<IntegrationsView />);
    expect(
      await screen.findByText(
        '已连接：HarvardMadSys · 2 个仓库 · 无法连接 GitHub，部分仓库可能没有列出',
      ),
    ).toBeInTheDocument();
    expect(screen.getByText('GitLab 的授权已失效。')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '重新授权 GitLab' })).toBeInTheDocument();
  });

  it('changes language in place, without asking the service again', async () => {
    mockedGetIntegrations.mockResolvedValue(integrations);
    renderSwitchable(<IntegrationsView />);
    await screen.findByText('Connected as HarvardMadSys · 2 repositories');

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));

    expect(screen.getByText('已连接：HarvardMadSys · 2 个仓库')).toBeInTheDocument();
    expect(screen.queryByLabelText('正在加载 GitHub')).not.toBeInTheDocument();
    expect(mockedGetIntegrations).toHaveBeenCalledTimes(1);
  });

  it("keeps an error on screen through a change of language, and the service's words as sent", async () => {
    mockedGetIntegrations.mockRejectedValueOnce('offline');
    renderSwitchable(<IntegrationsView />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load integrations.');

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(screen.getByRole('alert')).toHaveTextContent('无法加载集成。');
    expect(mockedGetIntegrations).toHaveBeenCalledTimes(1);

    mockedGetIntegrations.mockRejectedValueOnce(new Error('GitHub did not answer in time.'));
    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    expect(await screen.findByText('GitHub did not answer in time.')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'English' }));
    expect(screen.getByRole('alert')).toHaveTextContent('GitHub did not answer in time.');
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(mockedGetIntegrations).toHaveBeenCalledTimes(2);
  });
});

it('the Models page offers model connections, and neither page has a default-model pin', async () => {
  const { unmount } = render(<ModelsSettingsView />);
  expect(screen.getByRole('heading', { level: 1, name: 'Models' })).toBeInTheDocument();
  await screen.findByRole('region', { name: 'Personal model connections' });
  expect(screen.queryByRole('region', { name: 'Default model' })).not.toBeInTheDocument();
  unmount();
  render(<MySettingsView />);
  expect(screen.getByRole('region', { name: 'Profile' })).toBeInTheDocument();
  expect(screen.getByRole('region', { name: 'Notifications' })).toBeInTheDocument();
  expect(
    screen.queryByRole('region', { name: 'Personal model connections' }),
  ).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: 'Default model' })).not.toBeInTheDocument();
});
