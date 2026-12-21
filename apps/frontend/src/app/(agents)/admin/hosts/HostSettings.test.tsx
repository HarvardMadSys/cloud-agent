// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { HostSettingDefinition } from '@/lib/api/admin';

import { GlobalSettingsCard, ServerDefaultsNote, ServerSettingsPanel } from './HostSettings';
import { runnerHost } from '@/test/runnerHost';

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

const host = runnerHost({
  settings_desired: { terminal_hard_ttl_s: 28800 },
  settings_applied: { terminal_hard_ttl_s: 28800 },
});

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

describe('sandbox setting help', () => {
  it('follows each summary with a link to the guide section that explains it', () => {
    render(
      <GlobalSettingsCard
        title="Sandbox defaults"
        definitions={[
          {
            ...definition('sandbox_cpu_millicores', 'Container CPU'),
            guide: 'operations.md#sandbox-settings',
          },
          definition('agent_timeout_s', 'Turn time limit'),
        ]}
        values={{}}
        servers={[]}
        busy={false}
        onChange={vi.fn()}
      />,
    );

    expect(screen.getByText('Description of Container CPU.')).toBeVisible();
    expect(
      screen.getByRole('link', { name: 'Learn more about Container CPU (opens in a new tab)' }),
    ).toHaveAttribute(
      'href',
      'https://doc.agent.hybridinference.org/operations.html#sandbox-settings',
    );
    // A setting no guide explains shows its summary alone.
    expect(screen.getByText('Description of Turn time limit.')).toBeVisible();
    expect(screen.getAllByRole('link', { name: /^Learn more/ })).toHaveLength(1);
  });
});

describe('ServerDefaultsNote', () => {
  it('links to each Settings tab whose values every server shares', () => {
    render(<ServerDefaultsNote />);
    for (const [name, tab] of [
      ['sandbox defaults', 'sandbox'],
      ['agent versions', 'versions'],
      ['compute setup', 'compute'],
    ]) {
      expect(screen.getByRole('link', { name })).toHaveAttribute(
        'href',
        `/admin/settings?tab=${tab}`,
      );
    }
  });
});
