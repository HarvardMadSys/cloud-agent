// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { HostSettingDefinition, HostSettingValues } from '@/lib/api/admin';
import { runnerHost } from '@/test/runnerHost';
import { applyChanges, reviewChanges, startEditing } from '@/test/reviewedSettings';

import type { NamedHost } from '../hosts/HostSettings';
import type { ReviewOutcome } from './ReviewChangesDialog';
import SandboxDefaults from './SandboxDefaults';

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

const turnLimit: HostSettingDefinition = {
  ...definition('agent_timeout_s', 'Turn time limit'),
  unit: 'seconds',
  default: 3600,
  minimum: 60,
  maximum: 86400,
};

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

function advancedSummary(): HTMLElement {
  return screen.getByText('Advanced').closest('summary')!;
}

function renderDefaults({
  shown = [turnLimit],
  values = {},
  servers = [],
  onSave = vi.fn(async () => ({ saved: true })),
}: {
  shown?: HostSettingDefinition[];
  values?: HostSettingValues;
  servers?: NamedHost[];
  onSave?: (...args: unknown[]) => Promise<ReviewOutcome>;
} = {}) {
  const view = (next: { values?: HostSettingValues; servers?: NamedHost[] } = {}) => (
    <SandboxDefaults
      definitions={shown}
      values={next.values ?? values}
      servers={next.servers ?? servers}
      busy={false}
      onSave={onSave}
    />
  );
  const { rerender } = render(view());
  return { onSave, rerender: (next: Parameters<typeof view>[0]) => rerender(view(next)) };
}

describe('sandbox setting organization', () => {
  it('shows every related setting under topic headings, with tuning limits under Advanced', () => {
    renderDefaults({ shown: definitions });

    // Resources, session limits and settings not yet placed, future ones included, stay in view.
    for (const setting of definitions.filter(({ key }) => !ADVANCED.includes(key))) {
      const value = screen.getByLabelText(setting.label);
      expect(value).toBeVisible();
      expect(value).toHaveTextContent('Deployment default (8)');
      expect(value.closest('details')).toBeNull();
    }
    expect(screen.getByRole('heading', { name: 'Session resources' })).toBeVisible();
    expect(advancedSummary()).toHaveTextContent('Advanced4 settings');
    for (const key of ADVANCED) expect(screen.getByLabelText(key)).not.toBeVisible();

    fireEvent.click(advancedSummary());
    for (const setting of definitions) {
      expect(screen.getByLabelText(setting.label)).toBeVisible();
    }
    expect(screen.getByRole('heading', { name: 'Terminal and storage limits' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Terminal limits' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Workspace limits' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Storage admission' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Turn handoff' })).toBeVisible();
  });

  it('follows each summary with a link to the guide section that explains it', () => {
    renderDefaults({
      shown: [
        {
          ...definition('sandbox_cpu_millicores', 'Container CPU'),
          guide: 'operations.md#sandbox-settings',
        },
        definition('agent_timeout_s', 'Turn time limit'),
      ],
    });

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

describe('editing the defaults', () => {
  it('is read-only until Edit, and saves a change only after its review', async () => {
    const { onSave } = renderDefaults();
    expect(screen.getByLabelText('Turn time limit')).toHaveTextContent('Deployment default (1 h)');
    expect(screen.queryByLabelText('Turn time limit for all servers')).not.toBeInTheDocument();

    startEditing('Session resources');
    const amount = screen.getByLabelText('Turn time limit for all servers');
    expect(amount).toHaveValue(null);
    expect(screen.getByText('Empty: the deployment default, 1 h.')).toBeInTheDocument();
    expect(screen.getByText('No changes yet')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Review Session resources changes' })).toBeDisabled();

    fireEvent.change(amount, { target: { value: '2' } });
    expect(screen.getByLabelText('Turn time limit for all servers unit')).toHaveTextContent('h');
    expect(screen.getByText('1 unsaved change')).toBeInTheDocument();
    const dialog = reviewChanges('Session resources');
    expect(dialog).toHaveTextContent('1 change');
    expect(dialog).toHaveTextContent(
      /Turn time limitCurrent valueDeployment default \(1 h\)New value2 h/,
    );
    expect(onSave).not.toHaveBeenCalled();

    applyChanges(dialog);
    await waitFor(() =>
      expect(onSave).toHaveBeenCalledWith({ agent_timeout_s: 7200 }, 'Session resources'),
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.queryByLabelText('Turn time limit for all servers')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Edit Session resources' })).toHaveFocus();
  });

  it('restores the deployment default through the same review', async () => {
    const { onSave } = renderDefaults({ values: { agent_timeout_s: 7200 } });
    expect(screen.getByLabelText('Turn time limit')).toHaveTextContent('2 h');
    startEditing('Session resources');
    expect(screen.getByLabelText('Turn time limit for all servers')).toHaveValue(2);

    fireEvent.click(screen.getByRole('button', { name: 'Use deployment default' }));
    expect(screen.getByLabelText('Turn time limit for all servers')).toHaveValue(null);
    const dialog = reviewChanges('Session resources');
    expect(dialog).toHaveTextContent(
      /Turn time limitCurrent value2 hDefault valueDeployment default \(1 h\)/,
    );
    applyChanges(dialog);
    await waitFor(() =>
      expect(onSave).toHaveBeenCalledWith({ agent_timeout_s: null }, 'Session resources'),
    );
  });

  it('says why a value cannot be saved before any review opens', () => {
    const { onSave } = renderDefaults();
    startEditing('Session resources');
    const amount = screen.getByLabelText('Turn time limit for all servers');
    fireEvent.change(amount, { target: { value: '30' } });
    fireEvent.click(screen.getByRole('button', { name: 'Review Session resources changes' }));

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a value from 1 min to 1 d.');
    expect(amount).toHaveFocus();
    expect(onSave).not.toHaveBeenCalled();
  });

  it('keeps the draft when the save is refused, and Cancel discards it', async () => {
    const { onSave } = renderDefaults({
      onSave: vi.fn(async () => ({ saved: false, refusal: 'Turn time limit is too long.' })),
    });
    startEditing('Session resources');
    fireEvent.change(screen.getByLabelText('Turn time limit for all servers'), {
      target: { value: '2' },
    });
    const dialog = reviewChanges('Session resources');
    applyChanges(dialog);
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Turn time limit is too long.',
    );
    expect(onSave).toHaveBeenCalledOnce();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Back to editing' }));
    expect(screen.getByLabelText('Turn time limit for all servers')).toHaveValue(2);
    expect(screen.getByRole('button', { name: 'Review Session resources changes' })).toBeEnabled();

    fireEvent.click(screen.getByRole('button', { name: 'Cancel editing Session resources' }));
    expect(screen.getByLabelText('Turn time limit')).toHaveTextContent('Deployment default (1 h)');
    startEditing('Session resources');
    expect(screen.getByLabelText('Turn time limit for all servers')).toHaveValue(null);
  });

  it('does not apply a review once another administrator saved a value it shows', async () => {
    const { onSave, rerender } = renderDefaults();
    startEditing('Session resources');
    fireEvent.change(screen.getByLabelText('Turn time limit for all servers'), {
      target: { value: '2' },
    });
    const dialog = reviewChanges('Session resources');
    const apply = within(dialog).getByRole('button', { name: 'Apply changes' });

    // The page reads the values again every 30 seconds. The same values, or
    // another setting's, leave the review as it was.
    rerender({ values: {} });
    rerender({ values: { sandbox_disk_mib: 4096 } });
    expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument();
    expect(apply).toBeEnabled();

    // Another administrator saved the turn time limit meanwhile.
    rerender({ values: { agent_timeout_s: 5400 } });
    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      'Settings changed after this review.',
    );
    expect(dialog).toHaveTextContent(/Current valueDeployment default \(1 h\)New value2 h/);
    expect(apply).toBeDisabled();
    fireEvent.click(apply);
    expect(onSave).not.toHaveBeenCalled();

    // Back to editing keeps the draft; the next review shows the value saved now.
    fireEvent.click(within(dialog).getByRole('button', { name: 'Back to editing' }));
    expect(screen.getByLabelText('Turn time limit for all servers')).toHaveValue(2);
    const again = reviewChanges('Session resources');
    expect(again).toHaveTextContent(/Current value90 minNew value2 h/);
    expect(within(again).queryByRole('alert')).not.toBeInTheDocument();
    applyChanges(again);
    await waitFor(() =>
      expect(onSave).toHaveBeenCalledExactlyOnceWith(
        { agent_timeout_s: 7200 },
        'Session resources',
      ),
    );
  });

  it('preserves a draft and its unit when polling rerenders, and warns what a shorter value closes', async () => {
    const servers = (secondsSinceSeen: number): NamedHost[] => [
      { name: 'runner-a', host: { ...host, seconds_since_seen: secondsSinceSeen } },
    ];
    const { onSave, rerender } = renderDefaults({
      shown: [terminalLifetime],
      values: { terminal_hard_ttl_s: 28800 },
      servers: servers(1),
    });
    const label = 'Terminal max lifetime for all servers';

    // Every server's terminal limits are tuning, under the Settings page's Advanced section.
    fireEvent.click(advancedSummary());
    startEditing('Terminal and storage limits');
    fireEvent.change(screen.getByLabelText(label), { target: { value: '2' } });
    expect(screen.getByLabelText(`${label} unit`)).toHaveTextContent('h');
    expect(screen.getByText('Open terminals older than 2 h will close.')).toBeVisible();
    // An unsaved amount keeps the section open.
    fireEvent.click(advancedSummary());
    expect(advancedSummary()).toHaveTextContent('Unsaved changes');
    rerender({ servers: servers(2) });

    const amount = screen.getByLabelText(label);
    expect(amount).toBeVisible();
    expect(amount).toHaveValue(2);
    expect(screen.getByLabelText(`${label} unit`)).toHaveTextContent('h');
    const dialog = reviewChanges('Terminal and storage limits');
    expect(dialog).toHaveTextContent(/Terminal max lifetimeCurrent value8 hNew value2 h/);
    expect(dialog).toHaveTextContent('Open terminals older than 2 h will close.');
    applyChanges(dialog);
    await waitFor(() =>
      expect(onSave).toHaveBeenCalledWith(
        { terminal_hard_ttl_s: 7200 },
        'Terminal and storage limits',
      ),
    );
  });
});
