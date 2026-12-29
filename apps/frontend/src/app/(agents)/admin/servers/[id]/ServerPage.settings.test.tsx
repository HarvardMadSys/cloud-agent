// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentRunnerHostPool } from '@/lib/api/admin';

import { openAbout } from '../../aboutTestFixtures';
import { answerPool, host, mocked, pool, resetCalls } from '../poolTestFixtures';
import { openServer } from './serverPageTestFixtures';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => router }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

describe('runtime settings', () => {
  const definitions = [
    {
      key: 'agent_timeout_s',
      env: 'AGENT_TIMEOUT_S',
      label: 'Turn time limit',
      description: 'How long one agent turn may run before the host stops it.',
      unit: 'seconds',
      default: 3600,
      minimum: 60,
      maximum: 86400,
      scope: 'runner',
    },
    {
      key: 'terminal_max_sessions',
      env: 'AGENT_TERMINAL_MAX_SESSIONS',
      label: 'Terminals per server',
      description: 'How many interactive terminals one server may hold open at once.',
      unit: 'count',
      default: 64,
      minimum: 1,
      maximum: 4096,
      scope: 'sandbox_manager',
    },
  ] as AgentRunnerHostPool['host_setting_definitions'];

  function settingsHost(over: Partial<Record<string, unknown>> = {}) {
    return host({
      settings_applied: { agent_timeout_s: 3600, terminal_max_sessions: 64 },
      settings_local: { agent_timeout_s: 3600, terminal_max_sessions: 64 },
      ...over,
    });
  }

  function settingsPool(hosts: unknown[], values: Record<string, number> = {}) {
    return { ...pool(hosts), host_settings: values, host_setting_definitions: definitions };
  }

  beforeEach(() => {
    resetCalls();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('shows what a server uses and where from, and sets a value for it alone', async () => {
    answerPool(
      settingsPool(
        [settingsHost({ settings_applied: { agent_timeout_s: 7200, terminal_max_sessions: 64 } })],
        { agent_timeout_s: 7200 },
      ),
    );
    mocked.serverSettings.mockResolvedValue(
      settingsPool([settingsHost({ settings_desired: { terminal_max_sessions: 8 } })], {
        agent_timeout_s: 7200,
      }),
    );
    openServer('runner-a', 'settings');

    const panel = await screen.findByRole('region', { name: 'Sandbox settings for runner-a' });
    const about = within(openAbout('Sandbox'));
    expect(about.getByRole('link', { name: 'Settings › Sandbox' })).toHaveAttribute(
      'href',
      '/admin/settings?tab=sandbox',
    );
    expect(screen.queryByLabelText('Turn time limit for all servers')).not.toBeInTheDocument();
    const timeout = within(panel)
      .getByRole('rowheader', { name: 'Turn time limit' })
      .closest('tr')!;
    expect(within(timeout).getByText('2 h')).toBeInTheDocument();
    expect(within(timeout).getByText('set for all servers')).toBeInTheDocument();
    const sessions = within(panel)
      .getByRole('rowheader', { name: 'Terminals per server' })
      .closest('tr')!;
    expect(within(sessions).getByText('deployment default')).toBeInTheDocument();

    const input = within(panel).getByLabelText('Terminals per server for runner-a');
    fireEvent.change(input, { target: { value: '8' } });
    fireEvent.submit(input.closest('form')!);

    await waitFor(() =>
      expect(mocked.serverSettings).toHaveBeenCalledWith('runner-a', {
        terminal_max_sessions: 8,
      }),
    );
    expect(
      await within(sessions).findByText('set for this server · applying 8'),
    ).toBeInTheDocument();
  });

  it('sets fractional container CPU for one server and resets it to the global value', async () => {
    const cpuDefinition = {
      key: 'sandbox_cpu_millicores',
      env: 'AGENT_SANDBOX_CPU_MILLICORES',
      label: 'Container CPU',
      description: 'CPU limit for new sandboxes. Existing sandboxes keep their limit.',
      unit: 'millicores',
      default: 2000,
      minimum: 100,
      maximum: 256000,
      scope: 'runner',
    } as const;
    const resourcePool = (settings: Record<string, number>) => ({
      ...settingsPool([
        settingsHost({
          settings_desired: settings,
          settings_applied: { sandbox_cpu_millicores: 2000 },
        }),
      ]),
      host_settings: { sandbox_cpu_millicores: 4000 },
      host_setting_definitions: [cpuDefinition],
    });
    mocked.list.mockResolvedValue(resourcePool({}));
    mocked.serverSettings.mockResolvedValueOnce(resourcePool({ sandbox_cpu_millicores: 1250 }));
    mocked.serverSettings.mockResolvedValueOnce(resourcePool({}));
    openServer('runner-a', 'settings');

    const panel = await screen.findByRole('region', { name: 'Sandbox settings for runner-a' });
    const input = within(panel).getByLabelText('Container CPU for runner-a');
    expect(input).toHaveAttribute('placeholder', '4');
    expect(within(panel).getByLabelText(/^Container CPU .* unit$/)).toHaveTextContent(/^vCPU$/);
    expect(within(panel).getByText('2 vCPU')).toBeInTheDocument();
    fireEvent.change(input, { target: { value: '1.25' } });
    fireEvent.submit(input.closest('form')!);

    await waitFor(() =>
      expect(mocked.serverSettings).toHaveBeenCalledWith('runner-a', {
        sandbox_cpu_millicores: 1250,
      }),
    );
    expect(
      await within(panel).findByText('set for this server · applying 1.25 vCPU'),
    ).toBeInTheDocument();
    fireEvent.click(within(panel).getByRole('button', { name: 'Use default' }));
    await waitFor(() =>
      expect(mocked.serverSettings).toHaveBeenCalledWith('runner-a', {
        sandbox_cpu_millicores: null,
      }),
    );
    expect(
      await within(panel).findByText('set for all servers · applying 4 vCPU'),
    ).toBeInTheDocument();
    expect(within(panel).getByLabelText('Container CPU for runner-a')).toHaveAttribute(
      'placeholder',
      '4',
    );
  });

  it('offers the deployment default after reset even when the host reports an old environment value', async () => {
    answerPool(settingsPool([settingsHost({ settings_local: { agent_timeout_s: 999 } })]));
    openServer('runner-a', 'settings');
    const panel = await screen.findByRole('region', { name: 'Sandbox settings for runner-a' });
    const input = within(panel).getByLabelText('Turn time limit for runner-a');
    expect(input).toHaveAttribute('placeholder', '1');
    expect(within(panel).getByLabelText(/^Turn time limit .* unit$/)).toHaveTextContent(/^h$/);
    const timeout = within(panel)
      .getByRole('rowheader', { name: 'Turn time limit' })
      .closest('tr')!;
    expect(within(timeout).getByText('deployment default')).toBeInTheDocument();
    expect(within(timeout).queryByText(/applying/)).not.toBeInTheDocument();
  });
});
