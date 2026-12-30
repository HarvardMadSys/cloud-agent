// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { StrictMode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import AgentsConnectedPage from './page';

const { navigation, router } = vi.hoisted(() => {
  const navigation = { search: '', replace: vi.fn() };
  return { navigation, router: { replace: navigation.replace, push: vi.fn() } };
});

vi.mock('next/navigation', () => ({
  useRouter: () => router,
  useSearchParams: () => new URLSearchParams(navigation.search),
}));

vi.mock('@/lib/api/agents', () => ({
  connectGitHub: vi.fn(),
  connectGitLab: vi.fn(),
  getAgentIntegrations: vi.fn(),
  getConnectOutcome: vi.fn(),
}));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn() } }));

import toast from 'react-hot-toast';
import {
  GIVE_UP_MS,
  LOST_ANSWER_MS,
  SLOW_ANSWER_MS,
} from '@/components/features/agents/connectReturn';
import {
  connectGitHub,
  connectGitLab,
  getAgentIntegrations,
  getConnectOutcome,
} from '@/lib/api/agents';
import { newsForNimbo, newsShown } from '@/components/features/profile/nimboNews';
import { APIError } from '@/lib/utils/errors';

const mockedConnectGitHub = connectGitHub as unknown as ReturnType<typeof vi.fn>;
const mockedConnectGitLab = connectGitLab as unknown as ReturnType<typeof vi.fn>;

const NOT_SAVED = { saved: false, connections: [], install_url: null };

describe('AgentsConnectedPage', () => {
  beforeEach(() => {
    newsShown();
    sessionStorage.clear();
    navigation.search = '';
    navigation.replace.mockReset();
    mockedConnectGitHub.mockReset();
    mockedConnectGitLab.mockReset();
    vi.mocked(getAgentIntegrations).mockReset().mockResolvedValue({ providers: [] });
    vi.mocked(getConnectOutcome).mockReset().mockResolvedValue(NOT_SAVED);
    vi.mocked(toast.success).mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  const CALLBACK = 'provider=github&code=github-code&state=signed-state';
  const INSTALL_URL = 'https://github.com/apps/example/installations/new?state=own';
  const noteReturn = (path = '/') =>
    sessionStorage.setItem(
      'agents.github.return',
      JSON.stringify({ value: path, savedAt: Date.now() }),
    );
  const listed = (connected: boolean, accounts: string[] = []) =>
    vi.mocked(getAgentIntegrations).mockResolvedValue({
      providers: [
        {
          provider: 'github',
          connected,
          connect_url: 'https://github.com/login/oauth/authorize?state=again',
          accounts: accounts.map((id) => ({ id, label: 'acme' })),
        },
      ],
    } as never);
  /** The service stored the connection of this very trip. */
  const saved = (found: { connections?: object[]; install_url?: string } = {}) =>
    vi.mocked(getConnectOutcome).mockResolvedValue({
      saved: true,
      connections: [{ installation_id: 77 }],
      install_url: null,
      ...found,
    } as never);
  const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

  it('goes back once the connection is saved, when its answer does not come', async () => {
    vi.useFakeTimers();
    noteReturn();
    navigation.search = CALLBACK;
    mockedConnectGitHub.mockReturnValue(new Promise(() => {}));

    render(<AgentsConnectedPage />);
    await wait(SLOW_ANSWER_MS);
    expect(navigation.replace).not.toHaveBeenCalled();
    saved();
    await wait(5_000);

    expect(navigation.replace).toHaveBeenCalledExactlyOnceWith('/');
    expect(toast.success).toHaveBeenCalledExactlyOnceWith('GitHub connected.');
    expect(newsForNimbo()).toEqual({ kind: 'github' });
  });

  it('takes a slow answer that comes while it asks what was saved', async () => {
    vi.useFakeTimers();
    noteReturn();
    navigation.search = CALLBACK;
    let answer!: (value: unknown) => void;
    mockedConnectGitHub.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    vi.mocked(getConnectOutcome).mockReturnValue(new Promise(() => {}));

    render(<AgentsConnectedPage />);
    await wait(SLOW_ANSWER_MS);
    await act(async () => answer({ connections: [{}], repos: [], install_url: null }));

    expect(navigation.replace).toHaveBeenCalledExactlyOnceWith('/');
  });

  it('gives up on a connection nothing confirms, and can start it again', async () => {
    vi.useFakeTimers();
    noteReturn();
    navigation.search = CALLBACK;
    mockedConnectGitHub.mockReturnValue(new Promise(() => {}));

    render(<AgentsConnectedPage />);
    await wait(GIVE_UP_MS + 5_000);

    expect(screen.getByRole('alert')).toHaveTextContent('Could not complete the connection.');
    const again = screen.getByRole('button', { name: 'Try again' });
    expect(again).toBeEnabled();
    // Trying again comes back through this page, which then returns to the task.
    expect(sessionStorage.getItem('agents.github.return')).not.toBeNull();

    vi.mocked(getAgentIntegrations).mockReturnValue(new Promise(() => {}));
    fireEvent.click(again);
    expect(again).toHaveAttribute('aria-busy', 'true');
  });

  it.each([
    ['the answer was lost', new APIError('NETWORK_ERROR', 'Failed to fetch')],
    ['the page was opened again meanwhile', new APIError('oauth_state_invalid', 'Expired', 400)],
  ])('goes back when the connection was saved although %s', async (_name, refusal) => {
    noteReturn();
    navigation.search = CALLBACK;
    mockedConnectGitHub.mockRejectedValue(refusal);
    saved();

    render(<AgentsConnectedPage />);

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/'));
    expect(getConnectOutcome).toHaveBeenCalledWith('github', 'signed-state', expect.anything());
  });

  it('still offers the App’s installation when the answer that named it was lost', async () => {
    navigation.search = CALLBACK;
    mockedConnectGitHub.mockRejectedValue(new APIError('NETWORK_ERROR', 'Failed to fetch'));
    saved({ connections: [], install_url: INSTALL_URL });

    render(<AgentsConnectedPage />);

    expect(await screen.findByRole('link', { name: 'Install GitHub App' })).toHaveAttribute(
      'href',
      INSTALL_URL,
    );
    expect(navigation.replace).not.toHaveBeenCalled();
  });

  describe('for an owner who was connected before', () => {
    beforeEach(() => {
      vi.useFakeTimers();
      navigation.search = CALLBACK;
      listed(true, ['77']);
    });
    const failed = () => {
      expect(screen.getByRole('alert')).toBeInTheDocument();
      expect(navigation.replace).not.toHaveBeenCalled();
      expect(toast.success).not.toHaveBeenCalled();
    };

    it('says so when the authorization had expired', async () => {
      mockedConnectGitHub.mockRejectedValue(new APIError('oauth_state_invalid', 'Expired', 400));
      render(<AgentsConnectedPage />);
      await wait(0);
      failed();
    });

    it('says so when a slow connect fails in the end', async () => {
      let refuse!: (cause: unknown) => void;
      mockedConnectGitHub.mockReturnValue(new Promise((_resolve, reject) => (refuse = reject)));
      render(<AgentsConnectedPage />);
      await wait(SLOW_ANSWER_MS + 2_000);
      expect(navigation.replace).not.toHaveBeenCalled();
      await act(async () =>
        refuse(new APIError('source_control_connect_failed', 'GitHub refused the code.', 400)),
      );
      failed();
    });

    it('says so again when the page of a failed connect is reloaded', async () => {
      mockedConnectGitHub.mockRejectedValueOnce(
        new APIError('source_control_connect_failed', 'GitHub refused the code.', 400),
      );
      render(<AgentsConnectedPage />);
      await wait(0);
      cleanup();
      mockedConnectGitHub.mockRejectedValue(new APIError('oauth_state_invalid', 'Expired', 400));
      render(<AgentsConnectedPage />);
      await wait(LOST_ANSWER_MS + 5_000);
      failed();
    });
  });

  it('reports a refusal at once, without asking what was saved', async () => {
    navigation.search = CALLBACK;
    mockedConnectGitHub.mockRejectedValue(
      new APIError('source_control_connect_failed', 'GitHub refused the code.', 400),
    );

    render(<AgentsConnectedPage />);

    expect(await screen.findByText('GitHub refused the code.')).toBeInTheDocument();
    expect(getConnectOutcome).not.toHaveBeenCalled();
  });

  it('sends the code once when the page is drawn again meanwhile', async () => {
    navigation.search = CALLBACK;
    noteReturn();
    let answer!: (value: unknown) => void;
    mockedConnectGitHub.mockReturnValue(new Promise((resolve) => (answer = resolve)));

    render(<AgentsConnectedPage />);
    cleanup();
    render(<AgentsConnectedPage />);
    await act(async () => answer({ connections: [{}], repos: [], install_url: null }));

    expect(mockedConnectGitHub).toHaveBeenCalledTimes(1);
    expect(navigation.replace).toHaveBeenCalledExactlyOnceWith('/');
  });

  it('does not ask to install again an owner who has just installed on an organization', async () => {
    noteReturn();
    navigation.search = `${CALLBACK}&installation_id=77&setup_action=install`;
    mockedConnectGitHub.mockResolvedValue({
      connections: [{ installation_id: 77, account_login: 'acme' }],
      repos: [],
      install_url: INSTALL_URL,
    });

    render(<AgentsConnectedPage />);

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/'));
  });

  it('does not ask to install after repositories of an installation were changed', async () => {
    noteReturn();
    navigation.search = `${CALLBACK}&installation_id=77&setup_action=update`;
    mockedConnectGitHub.mockResolvedValue({
      connections: [{ installation_id: 77 }],
      repos: [],
      install_url: INSTALL_URL,
    });

    render(<AgentsConnectedPage />);

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/'));
  });

  it('says when GitHub does not list the new installation yet', async () => {
    navigation.search = `${CALLBACK}&installation_id=88&setup_action=install`;
    mockedConnectGitHub.mockResolvedValue({
      connections: [{ installation_id: 77 }],
      repos: [],
      install_url: INSTALL_URL,
    });

    render(<AgentsConnectedPage />);

    expect(await screen.findByRole('button', { name: 'Check again' })).toBeInTheDocument();
    expect(navigation.replace).not.toHaveBeenCalled();
  });

  it.each([CALLBACK, 'provider=github'])(
    'says that an organization has to approve the App (%s)',
    async (query) => {
      noteReturn();
      navigation.search = `${query}&setup_action=request`;
      mockedConnectGitHub.mockResolvedValue({
        connections: [],
        repos: [],
        install_url: INSTALL_URL,
      });

      render(<AgentsConnectedPage />);

      expect(await screen.findByText('Waiting for approval')).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
      expect(navigation.replace).toHaveBeenCalledWith('/');
      expect(toast.success).not.toHaveBeenCalled();
      expect(newsForNimbo()).toBeNull();
    },
  );

  it('goes back after a changed installation, which brings no code', async () => {
    noteReturn();
    navigation.search = 'provider=github&installation_id=77&setup_action=update';
    listed(true, ['77']);

    render(<AgentsConnectedPage />);

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith('/'));
    expect(mockedConnectGitHub).not.toHaveBeenCalled();
  });

  it('offers a plain link when the way back does not arrive', async () => {
    vi.useFakeTimers();
    navigation.search = CALLBACK;
    mockedConnectGitHub.mockResolvedValue({ connections: [{}], repos: [], install_url: null });

    render(<AgentsConnectedPage />);
    await wait(0);
    expect(screen.getByRole('status')).toHaveTextContent('GitHub connected.');
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    await wait(3_000);

    expect(screen.getByRole('link', { name: 'Continue' })).toHaveAttribute(
      'href',
      '/settings/integrations?connected=github',
    );
  });

  it('completes GitLab OAuth with the returned state', async () => {
    navigation.search = 'provider=gitlab&code=gitlab-code&state=signed-state';
    mockedConnectGitLab.mockResolvedValue({ provider: 'gitlab', connected: true });

    render(<AgentsConnectedPage />);

    await waitFor(() =>
      expect(mockedConnectGitLab).toHaveBeenCalledWith('gitlab-code', 'signed-state'),
    );
    expect(navigation.replace).toHaveBeenCalledWith('/settings/integrations?connected=gitlab');
  });

  it('submits a single-use OAuth state only once in React Strict Mode, reading a callback that names no provider as GitHub', async () => {
    navigation.search = 'code=github-code&state=signed-state';
    mockedConnectGitHub.mockResolvedValue({ connections: [{}], repos: [], install_url: null });

    render(
      <StrictMode>
        <AgentsConnectedPage />
      </StrictMode>,
    );

    await waitFor(() =>
      expect(navigation.replace).toHaveBeenCalledWith('/settings/integrations?connected=github'),
    );
    expect(mockedConnectGitHub).toHaveBeenCalledTimes(1);
    expect(mockedConnectGitHub).toHaveBeenCalledWith('github-code', 'signed-state');
  });

  it('offers App installation after OAuth finds no accessible installation, keeping the way back', async () => {
    sessionStorage.setItem(
      'agents.github.return',
      JSON.stringify({ value: '/', savedAt: Date.now() }),
    );
    navigation.search = 'provider=github&code=github-code&state=signed-state';
    mockedConnectGitHub.mockResolvedValue({
      connections: [],
      repos: [],
      install_url: 'https://github.com/apps/freeinference/installations/new?state=fresh-state',
    });

    render(<AgentsConnectedPage />);

    const install = await screen.findByRole('link', { name: 'Install GitHub App' });
    expect(install).toHaveAttribute(
      'href',
      'https://github.com/apps/freeinference/installations/new?state=fresh-state',
    );
    expect(navigation.replace).not.toHaveBeenCalled();
    // Installing comes back through this page, which then returns to the task.
    expect(sessionStorage.getItem('agents.github.return')).not.toBeNull();
  });

  it('goes back to the task the owner left for GitHub, once', async () => {
    sessionStorage.setItem(
      'agents.github.return',
      JSON.stringify({ value: '/?repo=owner%2Frepository', savedAt: Date.now() }),
    );
    navigation.search = 'provider=github&code=github-code&state=signed-state';
    mockedConnectGitHub.mockResolvedValue({ connections: [{}], repos: [], install_url: null });

    render(<AgentsConnectedPage />);

    await waitFor(() =>
      expect(navigation.replace).toHaveBeenCalledWith('/?repo=owner%2Frepository'),
    );
    expect(sessionStorage.getItem('agents.github.return')).toBeNull();
  });

  it('never follows a return path that leaves the app', async () => {
    sessionStorage.setItem(
      'agents.github.return',
      JSON.stringify({ value: '//evil.example/steal', savedAt: Date.now() }),
    );
    navigation.search = 'provider=github&code=github-code&state=signed-state';
    mockedConnectGitHub.mockResolvedValue({ connections: [{}], repos: [], install_url: null });

    render(<AgentsConnectedPage />);

    await waitFor(() =>
      expect(navigation.replace).toHaveBeenCalledWith('/settings/integrations?connected=github'),
    );
  });

  it('asks to install on the owner’s own account when only an organization has the App', async () => {
    sessionStorage.setItem(
      'agents.github.return',
      JSON.stringify({ value: '/?repo=acme%2Fservice', savedAt: Date.now() }),
    );
    navigation.search = 'provider=github&code=github-code&state=signed-state';
    mockedConnectGitHub.mockResolvedValue({
      connections: [{ installation_id: 77, account_login: 'acme' }],
      repos: ['acme/service'],
      install_url: 'https://github.com/apps/freeinference/installations/new?state=own',
    });

    render(<AgentsConnectedPage />);

    expect(await screen.findByText('Use your own repositories too')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Install on my account' })).toHaveAttribute(
      'href',
      'https://github.com/apps/freeinference/installations/new?state=own',
    );
    expect(navigation.replace).not.toHaveBeenCalled();

    // Not now is a real answer: back to where the owner came from, connected.
    fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
    expect(navigation.replace).toHaveBeenCalledWith('/?repo=acme%2Fservice');
  });

  it('lets the owner skip installing, back to Integrations when they came from there', async () => {
    navigation.search = 'provider=github&code=github-code&state=signed-state';
    mockedConnectGitHub.mockResolvedValue({
      connections: [],
      repos: [],
      install_url: 'https://github.com/apps/freeinference/installations/new?state=fresh-state',
    });

    render(<AgentsConnectedPage />);

    fireEvent.click(await screen.findByRole('button', { name: 'Not now' }));
    expect(navigation.replace).toHaveBeenCalledWith('/settings/integrations?connected=github');
  });

  // Back from GitHub's install page, or a refresh, opens the same callback
  // again. Its code worked once; sending it again was refused and showed an
  // error for a connection that had succeeded.
  it('does not send a callback this tab already completed', async () => {
    navigation.search = 'provider=github&code=github-code&state=signed-state';
    mockedConnectGitHub.mockResolvedValue({
      connections: [{ installation_id: 77, account_login: 'acme' }],
      repos: ['acme/service'],
      install_url: 'https://github.com/apps/freeinference/installations/new?state=own',
    });

    render(<AgentsConnectedPage />);
    expect(await screen.findByText('Use your own repositories too')).toBeInTheDocument();
    cleanup();

    render(<AgentsConnectedPage />);

    await waitFor(() =>
      expect(navigation.replace).toHaveBeenCalledWith('/settings/integrations?connected=github'),
    );
    expect(mockedConnectGitHub).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/Could not connect/)).not.toBeInTheDocument();
  });

  it('sends a callback again when the first attempt failed', async () => {
    navigation.search = 'provider=github&code=github-code&state=signed-state';
    mockedConnectGitHub
      .mockRejectedValueOnce(new Error('GitHub is unavailable'))
      .mockResolvedValue({ connections: [{}], repos: [], install_url: null });

    render(<AgentsConnectedPage />);
    expect(await screen.findByText('GitHub is unavailable')).toBeInTheDocument();
    cleanup();

    render(<AgentsConnectedPage />);

    await waitFor(() =>
      expect(navigation.replace).toHaveBeenCalledWith('/settings/integrations?connected=github'),
    );
    expect(mockedConnectGitHub).toHaveBeenCalledTimes(2);
  });

  it('words a provider error itself instead of repeating the link', async () => {
    // Anyone can write this URL, description included.
    navigation.search = new URLSearchParams({
      provider: 'github',
      error: 'access_denied',
      error_description: 'Your GitHub account is locked. Call +1 555 0100 to unlock it.',
    }).toString();

    render(<AgentsConnectedPage />);

    expect(
      await screen.findByText('Access was cancelled or denied (access_denied).'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Call \+1 555 0100/)).not.toBeInTheDocument();
    expect(mockedConnectGitHub).not.toHaveBeenCalled();
  });

  it('quotes an unknown provider error as unverified detail', async () => {
    navigation.search = new URLSearchParams({
      provider: 'gitlab',
      error_description: 'Your session expired; sign in at evil.example',
    }).toString();

    render(<AgentsConnectedPage />);

    expect(
      await screen.findByText(
        'GitLab did not complete the authorization. Unverified detail from the redirect: ' +
          '“Your session expired; sign in at evil.example”',
      ),
    ).toBeInTheDocument();
    expect(mockedConnectGitLab).not.toHaveBeenCalled();
  });

  it('does not exchange a code without connection state', async () => {
    navigation.search = 'provider=gitlab&code=gitlab-code';

    render(<AgentsConnectedPage />);

    expect(
      await screen.findByText('GitLab did not return the connection state.'),
    ).toBeInTheDocument();
    expect(mockedConnectGitLab).not.toHaveBeenCalled();
  });
});
