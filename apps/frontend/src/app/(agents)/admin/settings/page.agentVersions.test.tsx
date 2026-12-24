// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentAdminSettings, setAgentAdminSettings } from '@/lib/api/adminSettings';
import { getRuntimeUpgrades, getRuntimeVersions } from '@/lib/api/adminRuntimeUpgrades';
import { UpdateControls } from './AgentVersions';
import AdminSettingsPage from './page';
import { applicationSnapshot } from './settingsTestFixtures';
import { followAddressBar } from '../searchParamsTestFixtures';

vi.mock('next/navigation', async () =>
  (await import('../searchParamsTestFixtures')).navigationMock(),
);
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(),
  setAgentAdminSettings: vi.fn(),
}));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: vi.fn(async () => ({
    hosts: [],
    host_setting_definitions: [],
    runtime_versions: {},
    host_settings: {},
  })),
}));
vi.mock('@/lib/api/adminArchiveSettings', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminArchiveSettings')>()),
  getSandboxArchiveSettings: vi.fn(async () => null),
}));
vi.mock('@/lib/api/adminRuntimeUpgrades', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminRuntimeUpgrades')>()),
  getRuntimeUpgrades: vi.fn(async () => ({ runtimes: [] })),
  getRuntimeVersions: vi.fn(async (runtime: string) => ({
    runtime,
    versions: ['0.150.0'],
    deprecated: null,
    error: null,
  })),
}));

const REGISTRY = 'Agent package registry';

function registrySnapshot() {
  return applicationSnapshot({
    definitions: [
      {
        key: 'runtime_registry_url',
        category: 'Agent versions',
        label: REGISTRY,
        description: 'The npm registry agent versions come from.',
        kind: 'string',
        default: '',
        secret: false,
      },
    ],
    values: { runtime_registry_url: '' },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  followAddressBar();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.history.replaceState(null, '', '/');
});

async function registryField(): Promise<HTMLElement> {
  let field = await screen.findByLabelText(REGISTRY);
  if (!field.matches('input')) {
    const group = field.closest('form')!.parentElement!;
    const edit = within(group).queryByRole('button', { name: /^Edit .* settings$/ });
    if (edit) fireEvent.click(edit);
    field = screen.getByLabelText(REGISTRY);
  }
  return field;
}

describe('the agent package registry', () => {
  it('is edited on the existing Agent versions tab rather than a second one', async () => {
    const current = registrySnapshot();
    vi.mocked(getAgentAdminSettings).mockResolvedValue(current);
    vi.mocked(setAgentAdminSettings).mockResolvedValue({
      ...current,
      revision: 2,
      values: { runtime_registry_url: 'http://verdaccio:4873' },
    });
    window.history.replaceState(null, '', '/admin/settings?tab=versions');
    render(<AdminSettingsPage />);

    const input = await registryField();
    expect(screen.getAllByRole('tab', { name: 'Agent versions' })).toHaveLength(1);
    expect(screen.getByRole('tab', { name: 'Agent versions' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    const panel = screen.getByRole('tabpanel', { name: 'Agent versions' });
    const registry = within(panel).getByRole('form', { name: 'Package registry' });
    expect(registry).toContainElement(input);
    const versions = within(panel).getByRole('heading', { name: 'Default versions' });
    expect(
      versions.compareDocumentPosition(registry) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    fireEvent.change(input, { target: { value: 'http://verdaccio:4873' } });
    fireEvent.submit(input.closest('form')!);
    const review = screen.queryByRole('dialog', { name: 'Review changes' });
    const apply = review && within(review).queryByRole('button', { name: 'Apply changes' });
    if (apply) fireEvent.click(apply);
    await waitFor(() =>
      expect(setAgentAdminSettings).toHaveBeenCalledWith(
        { runtime_registry_url: 'http://verdaccio:4873' },
        1,
        expect.any(AbortSignal),
        undefined,
      ),
    );
    await waitFor(() => expect(getRuntimeUpgrades).toHaveBeenCalledTimes(2));
  });

  it('lists every agent release again from a newly saved registry', async () => {
    const current = registrySnapshot();
    vi.mocked(getAgentAdminSettings).mockResolvedValue(current);
    vi.mocked(setAgentAdminSettings).mockResolvedValue({
      ...current,
      revision: 2,
      values: { runtime_registry_url: 'http://verdaccio:4873' },
    });
    vi.mocked(getRuntimeUpgrades).mockResolvedValue({
      runtimes: [
        {
          runtime: 'codex',
          current_version: '0.145.0',
          default_version: null,
          latest_version: '0.150.0',
          latest_error: null,
          update_available: true,
          upgrade: null,
          source: 'npm',
          publisher: null,
        },
      ],
      registry_waiting_on: [],
    });
    window.history.replaceState(null, '', '/admin/settings?tab=versions');
    render(<AdminSettingsPage />);

    await waitFor(() => expect(getRuntimeVersions).toHaveBeenCalledTimes(1));
    const input = await registryField();
    fireEvent.change(input, { target: { value: 'http://verdaccio:4873' } });
    fireEvent.submit(input.closest('form')!);
    const review = screen.queryByRole('dialog', { name: 'Review changes' });
    const apply = review && within(review).queryByRole('button', { name: 'Apply changes' });
    if (apply) fireEvent.click(apply);
    await waitFor(() => expect(getRuntimeVersions).toHaveBeenCalledTimes(2));
  });

  it('names the servers an update waits for before Update is pressed', async () => {
    vi.mocked(getAgentAdminSettings).mockResolvedValue(registrySnapshot());
    vi.mocked(getRuntimeUpgrades).mockResolvedValue({
      runtimes: [],
      registry_waiting_on: ['runner-a'],
    });
    window.history.replaceState(null, '', '/admin/settings?tab=versions');
    render(<AdminSettingsPage />);

    expect(
      await screen.findByText(
        'Updates wait until every online server uses the saved agent package registry. Not yet: runner-a.',
      ),
    ).toBeInTheDocument();

    const item = {
      runtime: 'codex',
      current_version: '0.145.0',
      default_version: '0.145.0',
      latest_version: '0.150.0',
      latest_error: null,
      update_available: true,
      upgrade: null,
      source: 'npm' as const,
      publisher: null,
    };
    render(
      <UpdateControls item={item} busy={false} waiting onUpdate={vi.fn()} onRollback={vi.fn()} />,
    );
    expect(screen.getByRole('button', { name: 'Update to 0.150.0' })).toBeDisabled();
  });
});
