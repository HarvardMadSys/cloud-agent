// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

// Setup notices have their own tests; this page uses a configured deployment.
// These read the table; ServerDials.test.tsx reads the dials.
vi.mock('../hosts/serversView', () => ({ useServersAsTable: () => [true, () => undefined] }));
vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({
    pages: [],
    documents: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getComputeProviders } from '@/lib/api/compute';
import type { AgentAccessApi } from '@/lib/api/session';
import { chooseOption, openSelect, optionNames } from '@/components/ui/__tests__/select';
import { answerConfirmations } from '@/test/dialogs';
import { APIError } from '@/lib/utils/errors';

import { POOL_REFRESH_MS } from '../hosts/useRunnerPool';
import { clockTime, timeTitle } from '@/components/features/admin/dates';
import AdminServersPage from './page';
import { answerPool, host, mocked, pool, resetCalls, setDocumentHidden } from './poolTestFixtures';

const auth = vi.hoisted(() => ({ role: 'admin', access: undefined as AgentAccessApi | undefined }));
beforeEach(() => {
  auth.access = { allowed: true, permissions: ['agent.use', 'agent.admin'] };
});

const query = vi.hoisted(() => ({ value: '' }));
vi.mock('next/navigation', async (original) => ({
  ...(await original<typeof import('next/navigation')>()),
  useSearchParams: () => new URLSearchParams(query.value),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({
    state: { user: { user_name: 'Ada', role: auth.role, agent_access: auth.access } },
  }),
}));

// Use the real permission check so denied cases cannot pass through a stub.
vi.mock('@/components/providers/AuthProvider', async () => {
  const actual = await vi.importActual<typeof import('@/components/providers/AuthProvider')>(
    '@/components/providers/AuthProvider',
  );
  return { ...actual };
});

// Its figures have their own tests.
vi.mock('../hosts/ServersFigures', () => ({ ServersFigures: () => null }));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

function renderPage() {
  return render(<AdminServersPage />);
}

describe('AdminServersPage', () => {
  beforeEach(() => {
    auth.role = 'admin';
    resetCalls();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    setDocumentHidden(false);
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('keeps placement inside Servers and puts global configuration in Settings', async () => {
    renderPage();
    const server = await screen.findByRole('row', { name: 'runner-a' });
    const servers = screen.getByRole('region', { name: 'Servers' });
    const location = within(servers).getByLabelText('New sandboxes start on');
    expect(screen.queryByRole('heading', { name: 'Global settings' })).not.toBeInTheDocument();
    const actions = screen.getByRole('group', { name: 'Server inventory actions' });
    expect(within(actions).getByRole('link', { name: 'Settings' })).toHaveAttribute(
      'href',
      '/admin/settings/servers',
    );
    expect(screen.queryByText(/settings for every server/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Claude Code')).not.toBeInTheDocument();
    expect(screen.queryByText('Harness version')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Longest turn for all servers')).not.toBeInTheDocument();
    expect(
      location.compareDocumentPosition(server) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    // Enrolment is not offered, on purpose: it binds a credential to a machine
    // so it cannot claim to be another one, and every runner in this pool is
    // ours. The endpoint and its client are untouched for the rare new host.
    expect(screen.queryByRole('button', { name: 'Issue token' })).not.toBeInTheDocument();
    expect(screen.queryByText(/enrol/i)).not.toBeInTheDocument();
  });

  it('opens Operations when its address asks for them, until they are closed', async () => {
    const at = window.location.href;
    window.history.replaceState(null, '', '/admin/servers?operations');
    query.value = 'operations';
    renderPage();
    const drawer = await screen.findByRole('dialog', { name: 'Operations' });
    fireEvent.click(within(drawer).getByRole('button', { name: /^Close/ }));
    await waitFor(() => expect(drawer).not.toBeInTheDocument());
    expect(window.location.search).toBe('');
    expect(screen.getByRole('button', { name: /^Operations/ })).toHaveFocus();
    window.history.replaceState(null, '', at);
    query.value = '';
  });

  it('says when no server can be added for want of the encryption key, and where to make it', async () => {
    const answer = {
      revision: 0,
      secret_store_configured: true,
      ssh_connection_id: null,
      deployment_profiles: [],
      providers: [],
    };
    vi.mocked(getComputeProviders).mockResolvedValue(answer);
    renderPage();
    await screen.findByRole('row', { name: 'runner-a' });
    expect(screen.queryByText(/credential key/)).not.toBeInTheDocument();
    cleanup();
    vi.mocked(getComputeProviders).mockResolvedValue({ ...answer, secret_store_configured: false });
    renderPage();
    expect(
      await screen.findByRole('link', { name: 'Create the server credential key' }),
    ).toHaveAttribute('href', '/admin/servers/add');
  });

  it('admits a free account granted Agent administration', async () => {
    auth.role = 'free';
    renderPage();
    expect(await screen.findByRole('row', { name: 'runner-a' })).toBeInTheDocument();
    expect(mocked.list).toHaveBeenCalledTimes(1);
  });

  it('renders a host whose optional pool fields are all null or empty', async () => {
    // Every optional pool field null or empty: the page must still render this host.
    answerPool(
      pool([
        host({
          host: 'bare-box',
          enrolled: false,
          capabilities: [],
          slots_total: null,
          runner_version: null,
        }),
      ]),
    );
    renderPage();

    expect(await screen.findByText('bare-box')).toBeInTheDocument();
    // No ceiling declared: the quota says so instead of inventing a free count.
    expect(screen.getByText('0 in use')).toBeInTheDocument();
    expect(screen.queryByText(/free/)).not.toBeInTheDocument();
  });

  it('shows several environments of one server as that server, with a menu for the server alone', async () => {
    answerPool(
      pool(
        [
          host({
            host: 'gpu-box',
            labels: { physical_host: 'gpu-box' },
            sandbox_runtime: 'runc',
            slots_total: 3,
          }),
          host({
            host: 'gpu-box-kata',
            labels: { physical_host: 'gpu-box' },
            active: true,
            slots_total: 3,
          }),
          host({ host: 'spark2', status: 'disabled', sandbox_runtime: null }),
        ],
        'gpu-box-kata',
      ),
    );
    renderPage();
    const row = await screen.findByRole('row', { name: 'gpu-box' });
    expect(screen.queryByRole('row', { name: 'gpu-box-kata' })).not.toBeInTheDocument();
    expect(within(row).getByRole('link', { name: 'gpu-box' })).toHaveAttribute(
      'href',
      '/admin/servers/gpu-box-kata',
    );
    expect(screen.queryByText('Execution environment')).not.toBeInTheDocument();
    expect(screen.queryByText('Standard (runc)')).not.toBeInTheDocument();
    expect(screen.queryByText('pinned')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Any host' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Pin' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('New sandboxes start on')).toBeInTheDocument();
    expect(within(row).getByRole('button')).toHaveAccessibleName('Actions for gpu-box');
  });

  it('keeps the multi-server selector visible after choosing any server', async () => {
    const rows = [host({ active: true }), host({ host: 'runner-b' })];
    answerPool(pool(rows, 'runner-a'));
    mocked.pin.mockResolvedValue(pool([host(), host({ host: 'runner-b' })]));
    renderPage();
    const select = await screen.findByLabelText('New sandboxes start on');
    expect(select).toHaveTextContent('runner-a');
    chooseOption(select, 'Any server');
    await waitFor(() => expect(mocked.pin).toHaveBeenCalledWith(null));
    expect(screen.getByLabelText('New sandboxes start on')).toHaveTextContent('Any server');
    expect(await screen.findByRole('status')).toHaveTextContent(
      'New sandboxes start on any server. Existing ones stay on their server.',
    );
  });

  it('selects the exact Host when a physical server has multiple ready environments', async () => {
    const rows = [
      host({ host: 'gpu-kata-a', labels: { physical_host: 'gpu-box' } }),
      host({ host: 'gpu-kata-b', labels: { physical_host: 'gpu-box' } }),
    ];
    answerPool(pool(rows));
    mocked.pin.mockResolvedValue(pool(rows, 'gpu-kata-b'));
    renderPage();
    const select = await screen.findByLabelText('New sandboxes start on');
    await waitFor(() => expect(optionNames(select)).toHaveLength(3));
    chooseOption(select, 'gpu-box / gpu-kata-b');
    await waitFor(() => expect(mocked.pin).toHaveBeenCalledWith('gpu-kata-b'));
    expect(select).toHaveTextContent('gpu-box / gpu-kata-b');
    expect(await screen.findByRole('status')).toHaveTextContent(
      'New sandboxes start on gpu-box. Existing ones stay on their server.',
    );
  });

  it('allows clearing a stale selection even with only one available server', async () => {
    answerPool(pool([host(), host({ host: 'old', status: 'disabled', active: true })], 'old'));
    mocked.pin.mockResolvedValue(pool([host()]));
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Clear unavailable selection' }));
    await waitFor(() => expect(mocked.pin).toHaveBeenCalledWith(null));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(screen.getByLabelText('New sandboxes start on')).toBeInTheDocument();
  });

  it('keeps a fixed server visible if it becomes unavailable', async () => {
    answerPool(
      pool(
        [
          host({ status: 'offline', active: true }),
          host({ host: 'runner-b' }),
          host({ host: 'runner-c' }),
        ],
        'runner-a',
      ),
    );
    renderPage();
    const select = await screen.findByLabelText('New sandboxes start on');
    expect(select).toHaveTextContent('Selected server unavailable');
    const option = within(openSelect(select)).getByRole('option', { name: /unavailable/ });
    expect(option).toHaveAttribute('aria-disabled', 'true');
  });

  it('counts busy servers as placement choices and excludes disabled servers', async () => {
    answerPool(
      pool([
        host({ slots_used: 4 }),
        host({ host: 'runner-b', slots_used: 4 }),
        host({ host: 'disabled', status: 'disabled' }),
      ]),
    );
    renderPage();
    const select = await screen.findByLabelText('New sandboxes start on');
    expect(optionNames(select)).toEqual(['Any server', 'runner-a', 'runner-b']);
  });

  it('forgets only a disabled Host record after explaining the scope', async () => {
    answerPool(pool([host({ host: 'retired', status: 'disabled' })]));
    mocked.forget.mockResolvedValue(pool([]));
    const confirm = answerConfirmations();
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Removed 1' }));
    expect(screen.queryByRole('row', { name: 'retired' })).not.toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Forget' }));
    await waitFor(() => expect(mocked.forget).toHaveBeenCalledWith('retired'));
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('The machine and its files stay'));
    expect(await screen.findByText('No removed servers.')).toBeInTheDocument();
  });

  it('keeps a record visible when retained dependencies block forgetting', async () => {
    answerPool(pool([host({ host: 'retired', status: 'disabled' })]));
    mocked.forget.mockRejectedValue(
      new APIError('resource_bound', 'Retained sandboxes block forgetting.', 409),
    );
    answerConfirmations();
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Removed 1' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Forget' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Retained sandboxes block forgetting.',
    );
    expect(screen.getByRole('button', { name: 'Forget' })).toBeInTheDocument();
  });

  it('warns when the pinned host has gone quiet', async () => {
    answerPool(pool([host({ active: true, seconds_since_seen: 3600 })], 'runner-a'));
    renderPage();

    expect(await screen.findByText(/may not start/)).toHaveTextContent(
      /^runner-a last reported 1h ago\. New tasks may not start\.$/,
    );
  });

  it('keeps the servers when they cannot be read again, and says from when they are', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const observed = '2026-10-10T10:00:00Z';
    mocked.list.mockResolvedValueOnce({ ...pool([host()]), observed_at: observed });
    renderPage();
    await screen.findByRole('row', { name: 'runner-a' });
    expect(screen.queryByText(/Refresh failed/)).not.toBeInTheDocument();
    mocked.list.mockRejectedValue(new Error('gateway down'));
    await act(() => vi.advanceTimersByTimeAsync(POOL_REFRESH_MS));
    const note = await screen.findByText(/Refresh failed/);
    expect(note).toHaveTextContent(
      `Refresh failed — showing the last successful read from ${clockTime(observed)}.`,
    );
    expect(within(note).getByText(clockTime(observed))).toHaveAttribute(
      'title',
      timeTitle(observed),
    );
    expect(screen.getByRole('row', { name: 'runner-a' })).toBeInTheDocument();
  });

  it('does not warn when an unpinned host is quiet — nothing depends on it', async () => {
    answerPool(pool([host({ seconds_since_seen: 3600 })], null));
    renderPage();

    await screen.findByRole('row', { name: 'runner-a' });
    expect(screen.queryByText(/may not start/)).not.toBeInTheDocument();
  });

  it('clears everything and refuses the page when access is revoked mid-session', async () => {
    mocked.list.mockRejectedValueOnce(new APIError('FORBIDDEN', 'revoked', 403));
    renderPage();

    expect(await screen.findByText('Admin access required')).toBeInTheDocument();
    expect(screen.queryByRole('row', { name: 'runner-a' })).not.toBeInTheDocument();
  });
});
