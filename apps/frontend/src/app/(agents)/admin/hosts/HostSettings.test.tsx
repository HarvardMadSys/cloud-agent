// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentRunnerHost, HostSettingDefinition } from '@/lib/api/admin';

import { GlobalSettingsCard, ServerSettingsPanel } from './HostSettings';

afterEach(cleanup);

function definition(key: string, label = key): HostSettingDefinition {
  return {
    key,
    label,
    env: key.toUpperCase(),
    description: `Description of ${label}.`,
    unit: 'count',
    default: 8,
    minimum: 1,
    maximum: 128,
    scope: 'runner',
  };
}

const definitions = [
  definition('sandbox_cpu_millicores'),
  definition('sandbox_memory_mib'),
  definition('sandbox_disk_mib'),
  definition('agent_timeout_s'),
  definition('source_import_max_mib'),
  definition('chat_idle_timeout_s'),
  definition('shared_resident_capacity'),
  definition('terminal_buffer_max_events'),
  definition('workspace_command_output_max_mib'),
  definition('storage_min_available_mib'),
  definition('lease_ttl_s'),
  definition('future_setting'),
];
const ADVANCED = [
  'terminal_buffer_max_events',
  'workspace_command_output_max_mib',
  'storage_min_available_mib',
  'lease_ttl_s',
];

function advancedSummary(): HTMLElement {
  return screen.getByText('Advanced').closest('summary')!;
}

const terminalLifetime: HostSettingDefinition = {
  ...definition('terminal_hard_ttl_s', 'Terminal max lifetime'),
  unit: 'seconds',
  default: 28800,
  minimum: 60,
  maximum: 86400,
  scope: 'sandbox_manager',
};

const host: AgentRunnerHost = {
  host: 'runner-a',
  active: false,
  last_worker_id: null,
  first_seen_at: '2026-09-11T12:00:00Z',
  last_seen_at: '2026-09-11T12:00:00Z',
  seconds_since_seen: 1,
  status: 'online',
  drain_fence_epoch: '0',
  enrolled: true,
  labels: {},
  capabilities: [],
  slots_total: 3,
  slots_used: 0,
  slots_desired: null,
  runner_version: null,
  sandbox_manager_url: null,
  last_heartbeat_at: null,
  sandbox_runtime: null,
  sandbox_image_digest: null,
  runtime_versions: null,
  runtime_versions_available: null,
  capacity_epoch: null,
  capacity: null,
  settings_desired: { terminal_hard_ttl_s: 28800 },
  settings_applied: { terminal_hard_ttl_s: 28800 },
  settings_local: null,
  untrusted_without_disk_quota: false,
};

describe('sandbox setting organization', () => {
  it('shows every related setting under topic headings, with tuning limits under Advanced', () => {
    render(
      <GlobalSettingsCard
        title="Sandbox defaults"
        definitions={definitions}
        values={{}}
        servers={[]}
        busy={false}
        onChange={vi.fn()}
      />,
    );

    // Resources, session limits and settings not yet placed, future ones included, stay in view.
    for (const setting of definitions.filter(({ key }) => !ADVANCED.includes(key))) {
      const field = screen.getByLabelText(`${setting.label} for all servers`);
      expect(field).toBeVisible();
      expect(field.closest('details')).toBeNull();
    }
    expect(screen.getByRole('heading', { name: 'Session resources' })).toBeVisible();
    expect(advancedSummary()).toHaveTextContent('Advanced4 settings');
    for (const key of ADVANCED) {
      expect(screen.getByLabelText(`${key} for all servers`)).not.toBeVisible();
    }

    fireEvent.click(advancedSummary());
    for (const setting of definitions) {
      expect(screen.getByLabelText(`${setting.label} for all servers`)).toBeVisible();
    }
    expect(screen.getByRole('heading', { name: 'Terminal and storage limits' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Terminal limits' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Workspace limits' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Storage admission' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Turn handoff' })).toBeVisible();
  });

  it('shows every setting of one server without a collapsed section', () => {
    render(
      <ServerSettingsPanel
        name="runner-a"
        host={host}
        definitions={definitions}
        globalValues={{}}
        busy={false}
        onChange={vi.fn()}
      />,
    );

    for (const setting of definitions) {
      expect(screen.getByLabelText(`${setting.label} for runner-a`)).toBeVisible();
    }
    expect(screen.getByRole('heading', { name: 'Turn handoff' })).toBeVisible();
    expect(document.querySelector('details')).toBeNull();
  });

  it.each(['global', 'server'] as const)(
    'preserves a %s draft and its unit when polling rerenders',
    (scope) => {
      const onChange = vi.fn();
      const view = (secondsSinceSeen: number) =>
        scope === 'global' ? (
          <GlobalSettingsCard
            title="Sandbox defaults"
            definitions={[terminalLifetime]}
            values={{ terminal_hard_ttl_s: 28800 }}
            servers={[
              { name: 'runner-a', host: { ...host, seconds_since_seen: secondsSinceSeen } },
            ]}
            busy={false}
            onChange={onChange}
          />
        ) : (
          <ServerSettingsPanel
            name="runner-a"
            host={{ ...host, seconds_since_seen: secondsSinceSeen }}
            definitions={[terminalLifetime]}
            globalValues={{}}
            busy={false}
            onChange={onChange}
          />
        );
      const { rerender } = render(view(1));
      const label = `Terminal max lifetime for ${scope === 'global' ? 'all servers' : 'runner-a'}`;

      // Every server's terminal limits are tuning, under the Settings page's Advanced section.
      if (scope === 'global') fireEvent.click(advancedSummary());
      expect(screen.getByLabelText(label)).toBeVisible();
      fireEvent.change(screen.getByLabelText(label), { target: { value: '2' } });
      expect(screen.getByLabelText(`${label} unit`)).toHaveTextContent('h');
      expect(screen.getByText('Open terminals older than 2 h will close.')).toBeVisible();
      if (scope === 'global') {
        // An unsaved amount keeps the section open.
        fireEvent.click(advancedSummary());
        expect(advancedSummary()).toHaveTextContent('Unsaved changes');
      }
      rerender(view(2));

      const amount = screen.getByLabelText(label);
      expect(amount).toBeVisible();
      expect(amount).toHaveValue(2);
      expect(screen.getByLabelText(`${label} unit`)).toHaveTextContent('h');
      fireEvent.submit(amount.closest('form')!);
      expect(onChange).toHaveBeenCalledWith('terminal_hard_ttl_s', 7200);
    },
  );
});
