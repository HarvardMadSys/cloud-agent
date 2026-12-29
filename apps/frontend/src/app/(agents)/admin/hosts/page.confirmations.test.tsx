// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  forgetAgentRunnerHost,
  getAgentRunnerHosts,
  removeAgentRunnerHost,
  type AgentRunnerHostPool,
} from '@/lib/api/admin';
import { APIError } from '@/lib/utils/errors';
import { sayNo, sayYesTwice } from '@/test/dialogs';
import AdminHostsPage from './page';

// Setup notices have their own tests; this page uses a configured deployment.
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({
    revision: 1,
    definitions: [],
    values: {},
    secret_configured: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));

vi.mock('@/components/providers', () => ({
  useAuth: () => ({
    state: {
      user: {
        user_name: 'Ada',
        role: 'admin',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    },
  }),
}));

vi.mock('@/lib/api/admin', async () => ({
  ...(await vi.importActual<typeof import('@/lib/api/admin')>('@/lib/api/admin')),
  getAgentRunnerHosts: vi.fn(),
  forgetAgentRunnerHost: vi.fn(),
  removeAgentRunnerHost: vi.fn(),
}));

vi.mock('./ComputeResources', () => ({
  default: (props: {
    footer?: ReactNode;
    serverGroups?: { members: { host: string }[] }[];
    renderHostControls: (hosts: string[]) => ReactNode;
  }) => (
    <section aria-label="Servers">
      {props.renderHostControls(
        (props.serverGroups ?? []).flatMap((server) => server.members.map(({ host }) => host)),
      )}
      {props.footer}
    </section>
  ),
}));

function pool(over: Record<string, unknown>): AgentRunnerHostPool {
  return {
    hosts: [
      {
        host: 'runner-a',
        active: false,
        first_seen_at: '2026-08-01T00:00:00Z',
        last_seen_at: '2026-08-05T00:00:00Z',
        seconds_since_seen: 12,
        status: 'online',
        enrolled: true,
        labels: {},
        capabilities: ['kata'],
        slots_total: 4,
        slots_used: 0,
        slots_desired: null,
        settings_desired: {},
        launch_error: '',
        runner_version: '1.2.3',
        sandbox_manager_url: 'http://runner-a:8092',
        last_heartbeat_at: '2026-08-05T00:00:00Z',
        sandbox_runtime: 'io.containerd.kata.v2',
        sandbox_image_digest: '',
        runtime_versions: {},
        runtime_versions_available: {},
        capacity_epoch: null,
        capacity: null,
        ...over,
      },
    ],
    active_host: null,
    runtime_versions: {},
    execution_profile: 'untrusted-kata-v1',
    observed_at: '2026-09-11T12:34:31Z',
    host_settings: {},
    host_setting_definitions: [],
  } as unknown as AgentRunnerHostPool;
}

const remove = vi.mocked(removeAgentRunnerHost);
const forget = vi.mocked(forgetAgentRunnerHost);

beforeEach(() => {
  vi.resetAllMocks();
});
afterEach(cleanup);

interface Case {
  name: string;
  host: Record<string, unknown>;
  button: string;
  title: string;
  asks: string;
  /** How often the action's own request went out before the question, and what a yes sends. */
  before?: number;
  sent: typeof remove | typeof forget;
  arguments: unknown[];
}

const CASES: Case[] = [
  {
    name: 'removing a server whose sandboxes cannot move',
    host: {},
    button: 'Remove from pool',
    title: 'Remove server',
    asks:
      'Add another server first, then remove this one: chats whose sandbox has a checkpoint go on there. If you ' +
      'remove it now, they wait until another server joins, also when this one is enrolled again, and the other ' +
      'chats wait until it returns. Remove anyway?',
    before: 1,
    sent: remove,
    arguments: ['runner-a', false, true],
  },
  {
    name: 'removing a busy server now',
    host: { status: 'draining', removal_pending: true, slots_used: 2, sandboxes_left: 1 },
    button: 'Remove now',
    title: 'Remove server now',
    asks:
      'runner-a is still running 2 turns or environment runs and holds 1 sandbox not yet moved. Removing it now ' +
      'ends the turns: their leases expire now, and the work is requeued once, or a chat whose turn may already have ' +
      'run is marked lost. Environment tests and prebuilds fail. Sandboxes not yet moved stay on it. Remove now?',
    sent: remove,
    arguments: ['runner-a', true],
  },
  {
    name: 'forgetting a removed server',
    host: { status: 'disabled' },
    button: 'Forget runner-a',
    title: 'Forget server',
    asks:
      'Forget the management record for runner-a? This leaves the machine and its files intact. Retained sandboxes, ' +
      'running work, placement references, or managed cloud resources block this action.',
    sent: forget,
    arguments: ['runner-a'],
  },
];

async function ask({ host, button, title, asks }: Case) {
  vi.mocked(getAgentRunnerHosts).mockResolvedValue(pool(host));
  forget.mockResolvedValue(pool(host));
  remove.mockImplementation(async (_name, _force, anyway) => {
    if (host.status || anyway) return pool(host);
    throw new APIError('no_move_target', 'No other server can take the sandboxes', 409);
  });
  render(<AdminHostsPage />);
  if (button.startsWith('Forget')) {
    fireEvent.click(await screen.findByText('Unavailable servers and removed Host records'));
  }
  fireEvent.click(await screen.findByRole('button', { name: button }));
  const dialog = await screen.findByRole('dialog', { name: title });
  expect(dialog).toHaveTextContent(asks);
  expect(dialog).toHaveAttribute('lang', 'en');
  expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
}

describe.each(CASES)('$name', (asked) => {
  const before = asked.before ?? 0;

  it('sends nothing after a no', async () => {
    await ask(asked);
    sayNo();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    await act(async () => {});
    expect(asked.sent).toHaveBeenCalledTimes(before);
  });

  it('is sent once after a yes', async () => {
    await ask(asked);
    expect(asked.sent).toHaveBeenCalledTimes(before);
    sayYesTwice();
    await waitFor(() => expect(asked.sent).toHaveBeenCalledTimes(before + 1));
    await act(async () => {});
    expect(asked.sent).toHaveBeenCalledTimes(before + 1);
    expect(asked.sent).toHaveBeenLastCalledWith(...asked.arguments);
  });
});
