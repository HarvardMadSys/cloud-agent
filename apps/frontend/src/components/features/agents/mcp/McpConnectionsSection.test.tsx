// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { McpConnectionsSection } from './McpConnectionsSection';
import type { McpConnectionApi, McpConnectionsApi } from '@/lib/api/mcp';
import { APIError } from '@/lib/utils/errors';

vi.mock('@/lib/api/mcp', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/mcp')>();
  return {
    ...actual,
    listMcpConnections: vi.fn(),
    testMcpConnection: vi.fn(),
    disconnectMcpConnection: vi.fn(),
    authorizeMcpConnection: vi.fn(),
    enableMcpOAuth: vi.fn(),
    setMcpConnectionEnabled: vi.fn(),
    createMcpConnection: vi.fn(),
    previewMcpImport: vi.fn(),
    saveMcpImport: vi.fn(),
  };
});

import {
  authorizeMcpConnection,
  disconnectMcpConnection,
  listMcpConnections,
  testMcpConnection,
  enableMcpOAuth,
  setMcpConnectionEnabled,
  previewMcpImport,
  saveMcpImport,
} from '@/lib/api/mcp';
import { expectWaiting, held, press } from '@/test/heldRequest';
import { mcpConnection, mcpImportDraft } from '@/test/mcp';
import { answerConfirmations, sayNo } from '@/test/dialogs';

const mockedList = listMcpConnections as unknown as ReturnType<typeof vi.fn>;
const mockedTest = testMcpConnection as unknown as ReturnType<typeof vi.fn>;
const mockedDisconnect = disconnectMcpConnection as unknown as ReturnType<typeof vi.fn>;
const mockedAuthorize = authorizeMcpConnection as unknown as ReturnType<typeof vi.fn>;

const connection = mcpConnection({
  id: 3,
  label: 'Team wiki',
  url: 'https://wiki.example.com/mcp',
  status: 'error',
  error_kind: 'needs_authorization',
  error_detail: 'the server rejected the credential',
  account_label: 'wiki-bot',
  has_credential: false,
  server_name: 'wiki',
  server_version: '2.1.0',
  tool_count: 4,
  resource_count: 1,
  prompt_count: 2,
});

const api: McpConnectionsApi = { connections: [connection], templates: [] };

let confirm: ReturnType<typeof answerConfirmations>;

beforeEach(() => {
  mockedList.mockResolvedValue(api);
  confirm = answerConfirmations();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

/** Skip the import preview's 400 ms debounce instead of waiting it out. */
async function skipPreviewDebounce() {
  await act(async () => vi.advanceTimersByTimeAsync(400));
}

describe('McpConnectionsSection', () => {
  it('resumes an existing pending connection without adding a second card', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.mocked(previewMcpImport).mockResolvedValue({
      rejected: [],
      saved: [],
      drafts: [mcpImportDraft({ label: connection.label, url: connection.url })],
    });
    vi.mocked(saveMcpImport).mockResolvedValue({
      rejected: [],
      drafts: [],
      saved: [connection],
    });
    const finish = held<{ needs_client_id: boolean; message: string }>();
    mockedAuthorize.mockReturnValue(finish.promise);
    render(<McpConnectionsSection />);
    await screen.findByText(connection.label);
    fireEvent.click(screen.getByRole('button', { name: 'Add server' }));
    fireEvent.click(screen.getByRole('button', { name: 'JSON configuration' }));
    fireEvent.change(screen.getByLabelText('MCP configuration'), {
      target: { value: JSON.stringify({ mcpServers: { wiki: { url: connection.url } } }) },
    });
    await skipPreviewDebounce();
    fireEvent.click(await screen.findByRole('button', { name: 'Add 1 server' }));
    await waitFor(() =>
      expect(mockedAuthorize).toHaveBeenCalledWith(connection.id, undefined, undefined),
    );
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getAllByText(connection.label)).toHaveLength(1);
    await finish.answer({ needs_client_id: true, message: 'Enter client ID' });
  });

  it('names a server the save refused although its preview had offered it', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const drafts = ['docs', 'browser'].map((label) => mcpImportDraft({ label }));
    const known = { name: 'files', reason: 'it runs docker' };
    vi.mocked(previewMcpImport).mockResolvedValue({ rejected: [known], saved: [], drafts });
    vi.mocked(saveMcpImport).mockResolvedValue({
      rejected: [known, { name: 'browser', reason: 'its release could not be looked up' }],
      drafts: [drafts[0]],
      saved: [mcpConnection({ id: 9, label: 'docs' })],
    });
    mockedTest.mockResolvedValue({ ok: false, message: 'no answer', error_kind: 'unreachable' });
    render(<McpConnectionsSection />);
    await screen.findByText(connection.label);
    fireEvent.click(screen.getByRole('button', { name: 'Add server' }));
    fireEvent.click(screen.getByRole('button', { name: 'JSON configuration' }));
    fireEvent.change(screen.getByLabelText('MCP configuration'), { target: { value: '{}' } });
    await skipPreviewDebounce();
    fireEvent.click(await screen.findByRole('button', { name: 'Add 2 servers' }));
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        /^browser: its release could not be looked up docs: no answer/,
      ),
    );
  });

  it('stays on the page for a refusal before it starts a sign-in', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const saved = mcpConnection({ id: 9, label: 'docs', auth_kind: 'none', has_credential: false });
    const drafts = [mcpImportDraft({ label: 'docs' })];
    vi.mocked(previewMcpImport).mockResolvedValue({ rejected: [], saved: [], drafts });
    vi.mocked(saveMcpImport).mockResolvedValue({
      rejected: [{ name: 'browser', reason: 'no release' }],
      drafts,
      saved: [saved],
    });
    mockedTest.mockResolvedValue({
      ok: false,
      message: 'Sign in first',
      error_kind: 'needs_authorization',
    });
    render(<McpConnectionsSection />);
    await screen.findByText(connection.label);
    fireEvent.click(screen.getByRole('button', { name: 'Add server' }));
    fireEvent.click(screen.getByRole('button', { name: 'JSON configuration' }));
    fireEvent.change(screen.getByLabelText('MCP configuration'), { target: { value: '{}' } });
    await skipPreviewDebounce();
    fireEvent.click(await screen.findByRole('button', { name: 'Add 1 server' }));
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(/^browser: no release docs: Sign in/),
    );
    expect(mockedAuthorize).not.toHaveBeenCalled();
  });

  it('refreshes a connected server and reports discovered tools', async () => {
    mockedList.mockResolvedValue({
      ...api,
      connections: [{ ...connection, status: 'active', error_kind: 'none', has_credential: true }],
    });
    mockedTest.mockResolvedValue({
      ok: true,
      error_kind: 'none',
      message: '',
      tool_count: 6,
      resource_count: 1,
      prompt_count: 2,
    });

    render(<McpConnectionsSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Refresh tools' }));

    await waitFor(() => expect(mockedTest).toHaveBeenCalledWith(3));
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Team wiki connected. 6 tools · 1 resource · 2 prompts.',
    );
    expect(mockedList).toHaveBeenCalledTimes(2);
  });

  it('asks the server for a client id before authorizing', async () => {
    mockedAuthorize.mockResolvedValueOnce({
      authorization_url: null,
      needs_client_id: true,
      message: 'this server does not register clients for us',
    });
    mockedAuthorize.mockResolvedValueOnce({
      authorization_url: null,
      needs_client_id: false,
      message: 'authorized',
    });

    render(<McpConnectionsSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Sign in' }));

    expect(
      await screen.findByText('this server does not register clients for us'),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('OAuth client ID'), {
      target: { value: 'client-abc' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }));

    await waitFor(() =>
      expect(mockedAuthorize).toHaveBeenLastCalledWith(3, 'client-abc', undefined),
    );
    expect(await screen.findByRole('status')).toHaveTextContent('authorized');
  });

  it.each([
    'javascript:alert(document.domain)',
    'data:text/html,<script>alert(1)</script>',
    '/authorize',
    '//login.example.com/authorize',
    'https://user@login.example.com/authorize',
  ])('blocks an unsafe sign-in URL before browser navigation: %s', async (authorizationUrl) => {
    const currentUrl = window.location.href;
    mockedAuthorize.mockResolvedValueOnce({
      authorization_url: authorizationUrl,
      needs_client_id: false,
      message: '',
    });

    render(<McpConnectionsSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Sign in' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('unsafe sign-in address');
    expect(window.location.href).toBe(currentUrl);
    expect(mockedList).toHaveBeenCalledTimes(2);
  });

  it.each(['slack', 'google-drive'])(
    'accepts OAuth client credentials and shows the registered callback for %s',
    async (template) => {
      const redirectUri = 'https://agent.example.com/agents/v1/agent/mcp/oauth/callback';
      mockedList.mockResolvedValue({
        ...api,
        connections: [{ ...connection, template }],
      });
      mockedAuthorize.mockResolvedValueOnce({
        authorization_url: null,
        needs_client_id: true,
        redirect_uri: redirectUri,
        message: 'Provide a registered client ID and secret.',
      });
      mockedAuthorize.mockResolvedValueOnce({
        authorization_url: null,
        needs_client_id: false,
        message: 'authorized',
      });

      render(<McpConnectionsSection />);
      fireEvent.click(await screen.findByRole('button', { name: 'Sign in' }));
      const redirect = await screen.findByLabelText('OAuth redirect URI');
      expect(redirect).toHaveValue(redirectUri);
      expect(redirect).toHaveAttribute('readonly');
      const secret = screen.getByLabelText('OAuth client secret');
      expect(secret).toHaveAttribute('type', 'password');
      expect(secret).toHaveAttribute('autocomplete', 'off');
      fireEvent.change(screen.getByLabelText('OAuth client ID'), {
        target: { value: 'registered-client' },
      });
      fireEvent.change(secret, { target: { value: 'private-client-secret' } });
      fireEvent.click(screen.getByRole('button', { name: 'Continue' }));

      await waitFor(() =>
        expect(mockedAuthorize).toHaveBeenLastCalledWith(
          connection.id,
          'registered-client',
          'private-client-secret',
        ),
      );
      expect(await screen.findByRole('status')).toHaveTextContent('authorized');
      expect(screen.queryByLabelText('OAuth client secret')).not.toBeInTheDocument();
      expect(screen.queryByText('private-client-secret')).not.toBeInTheDocument();
    },
  );

  it('starts GitHub browser sign-in without asking for app credentials', async () => {
    mockedList.mockResolvedValue({
      ...api,
      connections: [{ ...connection, template: 'github', label: 'GitHub' }],
    });
    mockedAuthorize.mockResolvedValue({
      authorization_url: 'https://github.com/login/oauth/authorize?client_id=service-app',
      needs_client_id: false,
    });
    render(<McpConnectionsSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Sign in with GitHub' }));
    await waitFor(() => expect(mockedAuthorize).toHaveBeenCalledWith(3, undefined, undefined));
    expect(screen.queryByLabelText('OAuth client ID')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('OAuth client secret')).not.toBeInTheDocument();
  });

  it('disconnects a connection after confirming', async () => {
    mockedDisconnect.mockResolvedValue(undefined);

    render(<McpConnectionsSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Server details: Team wiki' }));
    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));

    await waitFor(() => expect(mockedDisconnect).toHaveBeenCalledWith(3));
    expect(await screen.findByRole('status')).toHaveTextContent('Team wiki disconnected.');
  });

  it('leaves the connection alone after a no', async () => {
    confirm.stop();
    render(<McpConnectionsSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Server details: Team wiki' }));
    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));
    await screen.findByRole('dialog', { name: 'Disconnect MCP server' });
    sayNo();
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(mockedDisconnect).not.toHaveBeenCalled();
  });

  it('says what failed when its error came with no words of its own', async () => {
    mockedDisconnect.mockRejectedValue(new APIError('UNKNOWN_ERROR', '', 500));

    render(<McpConnectionsSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Server details: Team wiki' }));
    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not disconnect the server.');
  });

  it('renders what a connection is, where it runs and what it offers, and leaves it alone when the disconnect confirmation is refused', async () => {
    confirm.mockReturnValue(false);

    render(<McpConnectionsSection />);

    expect(await screen.findByText('Team wiki')).toBeInTheDocument();
    expect(screen.getByText('Sign-in required')).toBeInTheDocument();
    expect(screen.getByText('https://wiki.example.com/mcp')).toBeInTheDocument();
    expect(screen.getByText('the server rejected the credential')).toBeInTheDocument();
    const details = screen.getByRole('button', { name: 'Server details: Team wiki' });
    expect(details).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('wiki 2.1.0')).not.toBeInTheDocument();
    fireEvent.click(details);
    expect(details).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('wiki 2.1.0')).toBeVisible();
    expect(screen.getByText('2025-06-18')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));

    await waitFor(() =>
      expect(confirm).toHaveBeenCalledWith(
        'Disconnect Team wiki? Agents can no longer use it, and its stored credential is cleared.',
      ),
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(mockedDisconnect).not.toHaveBeenCalled();
  });

  it('offers the add dialog when there is nothing connected', async () => {
    mockedList.mockResolvedValue({ connections: [], templates: [] });

    render(<McpConnectionsSection />);

    expect(await screen.findByText('No MCP servers yet.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add server' })).toBeInTheDocument();
  });

  it('discovers tools automatically after returning from sign-in', async () => {
    mockedList.mockResolvedValue({
      ...api,
      connections: [{ ...connection, has_credential: true }],
    });
    mockedTest.mockResolvedValue({ ok: true, tool_count: 4, resource_count: 0, prompt_count: 0 });
    render(
      <McpConnectionsSection
        authorizationResult={{ ok: true, connectionId: '3', message: null }}
      />,
    );
    expect(await screen.findByText('Team wiki connected. 4 tools.')).toBeInTheDocument();
    expect(mockedTest).toHaveBeenCalledTimes(1);
  });

  it('does not show a failed handshake as a success notice', async () => {
    mockedList.mockResolvedValue({
      ...api,
      connections: [{ ...connection, auth_kind: 'none', error_kind: 'unreachable' }],
    });
    mockedTest.mockResolvedValue({ ok: false, message: 'Server is unavailable' });
    render(<McpConnectionsSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Retry connection' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Server is unavailable');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('opts a pasted URL into OAuth only when the user chooses Sign in', async () => {
    const pasted = { ...connection, auth_kind: 'none' as const };
    mockedList.mockResolvedValue({ ...api, connections: [pasted] });
    vi.mocked(enableMcpOAuth).mockResolvedValue({
      ...pasted,
      auth_kind: 'oauth',
      config_revision: 2,
    });
    mockedAuthorize.mockResolvedValue({ needs_client_id: true, message: 'Enter client ID' });
    render(<McpConnectionsSection />);
    await screen.findByText('Team wiki');
    expect(enableMcpOAuth).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    await waitFor(() => expect(enableMcpOAuth).toHaveBeenCalledWith(pasted));
    expect(mockedAuthorize).toHaveBeenCalledWith(3, undefined, undefined);
  });

  it.each([false, true])(
    'connects an imported server and starts required sign-in (OAuth: %s)',
    async (needsOAuth) => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const saved = { ...connection, auth_kind: 'none' as const, status: 'draft' as const };
      mockedList.mockResolvedValueOnce({ connections: [], templates: [] }).mockResolvedValue({
        connections: [{ ...saved, status: 'active', error_kind: 'none', error_detail: null }],
        templates: [],
      });
      vi.mocked(previewMcpImport).mockResolvedValue({
        rejected: [],
        saved: [],
        drafts: [mcpImportDraft({ label: 'Team wiki', url: connection.url })],
      });
      vi.mocked(saveMcpImport).mockResolvedValue({
        rejected: [],
        drafts: [],
        saved: [saved],
      });
      mockedTest.mockResolvedValue(
        needsOAuth
          ? { ok: false, error_kind: 'needs_authorization', message: 'Sign in required' }
          : { ok: true, tool_count: 4, resource_count: 0, prompt_count: 0 },
      );
      mockedAuthorize.mockResolvedValue({ needs_client_id: true, message: 'Enter client ID' });
      vi.mocked(enableMcpOAuth).mockResolvedValue({ ...saved, auth_kind: 'oauth' });
      render(<McpConnectionsSection />);
      await waitFor(() => expect(screen.getByRole('button', { name: 'Add server' })).toBeEnabled());
      fireEvent.click(screen.getByRole('button', { name: 'Add server' }));
      fireEvent.click(screen.getByRole('button', { name: 'JSON configuration' }));
      fireEvent.change(screen.getByLabelText('MCP configuration'), {
        target: { value: '{"mcpServers":{"wiki":{"url":"https://wiki.example.com/mcp"}}}' },
      });
      await skipPreviewDebounce();
      fireEvent.click(await screen.findByRole('button', { name: 'Add 1 server' }));
      if (needsOAuth) {
        await waitFor(() => expect(enableMcpOAuth).toHaveBeenCalledWith(saved));
        expect(mockedAuthorize).toHaveBeenCalledWith(3, undefined, undefined);
      } else {
        expect(await screen.findByText('Team wiki connected. 4 tools.')).toBeInTheDocument();
      }
      expect(mockedTest).toHaveBeenCalledWith(3);
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    },
  );
});

it('pauses and resumes account-wide access without disconnecting or losing sign-in', async () => {
  const active = {
    ...connection,
    status: 'active' as const,
    error_kind: 'none' as const,
    error_detail: null,
    has_credential: true,
    enabled: true,
  };
  mockedList.mockResolvedValue({ connections: [active], templates: [] });
  vi.mocked(setMcpConnectionEnabled).mockImplementation(async (_id, enabled) => {
    const next = { ...active, enabled };
    mockedList.mockResolvedValue({ connections: [next], templates: [] });
    return next;
  });
  render(<McpConnectionsSection />);
  fireEvent.click(await screen.findByRole('switch', { name: 'Enable Team wiki' }));
  await waitFor(() => expect(screen.getByRole('switch')).not.toBeChecked());
  expect(screen.getByText('Off')).toBeInTheDocument();
  expect(mockedDisconnect).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('switch'));
  await waitFor(() => expect(screen.getByRole('switch')).toBeChecked());
  expect(mockedAuthorize).not.toHaveBeenCalled();
  expect(screen.getByText('Connected')).toBeInTheDocument();
});

it('says a checked program lists its tools once a chat has used it, and then what it listed', async () => {
  // The server's check of a program reads its command only, so it leaves no server name or tools.
  const program: McpConnectionApi = {
    ...connection,
    transport: 'stdio',
    location: 'sandbox',
    url: null,
    argv: ['npx', '-y', 'wiki-mcp@1.0.0'],
    auth_kind: 'none',
    status: 'active',
    error_kind: 'none',
    error_detail: null,
    server_name: null,
    protocol_version: null,
    tool_count: 0,
    resource_count: 0,
    prompt_count: 0,
  };
  mockedList.mockResolvedValue({
    connections: [
      program,
      { ...program, id: 21, label: 'Used once', server_name: 'used-once', tool_count: 2 },
      { ...program, id: 22, label: 'Lists nothing', server_name: 'lists-nothing' },
    ],
    templates: [],
  });
  render(<McpConnectionsSection />);
  const card = async (name: string) =>
    within((await screen.findByRole('switch', { name: `Enable ${name}` })).closest('li')!);
  expect(
    (await card('Team wiki')).getByText(
      'npx -y wiki-mcp@1.0.0 · its tools appear once a chat has used it',
    ),
  ).toBeInTheDocument();
  expect((await card('Used once')).getByText('2 tools')).toBeInTheDocument();
  expect((await card('Lists nothing')).getByText('No tools discovered')).toBeInTheDocument();
});

describe('a server at work keeps focus on the control pressed, and ignores a second press', () => {
  const active = {
    ...connection,
    status: 'active' as const,
    error_kind: 'none' as const,
    error_detail: null,
    has_credential: true,
    enabled: true,
  };

  it('on its switch', async () => {
    mockedList.mockResolvedValue({ connections: [active], templates: [] });
    let saved!: () => void;
    vi.mocked(setMcpConnectionEnabled).mockImplementation(async (_id, enabled) => {
      await new Promise<void>((resolve) => {
        saved = resolve;
      });
      const next = { ...active, enabled };
      mockedList.mockResolvedValue({ connections: [next], templates: [] });
      return next;
    });
    render(<McpConnectionsSection />);
    const toggle = await screen.findByRole('switch', { name: 'Enable Team wiki' });
    press(toggle);
    expectWaiting(toggle, setMcpConnectionEnabled);
    await act(async () => saved());
    await waitFor(() => expect(toggle).not.toBeChecked());
    expect(toggle).not.toHaveAttribute('aria-disabled');
    expect(toggle).toHaveFocus();
  });

  it('on Refresh tools', async () => {
    mockedList.mockResolvedValue({ connections: [active], templates: [] });
    const checked = held<unknown>();
    mockedTest.mockReturnValue(checked.promise);
    render(<McpConnectionsSection />);
    const refresh = await screen.findByRole('button', { name: 'Refresh tools' });
    press(refresh);
    expect(refresh).toHaveTextContent('Connecting…');
    expectWaiting(refresh, mockedTest);
    await checked.answer({ ok: true, tool_count: 4, resource_count: 0, prompt_count: 0 });
    await waitFor(() => expect(refresh).toHaveTextContent('Refresh tools'));
    expect(refresh).toHaveAttribute('aria-disabled', 'false');
    expect(refresh).toHaveFocus();
  });
});
