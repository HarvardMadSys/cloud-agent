// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type { ComputeCatalog, ComputeConnection } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { reviewAndApply, startEditing } from '@/test/reviewedSettings';
import { connectionFields, providerFields } from '@/test/compute';

import ComputeSettings from './ComputeSettings';

const pending = () => new Promise<never>(() => {});
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getComputeProviders: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeServers: vi.fn(),
  getCloudLabAutoscaling: vi.fn(),
  getCloudLabDefaults: vi.fn(),
  getChameleonDefaults: vi.fn(),
  saveChameleonDefaults: vi.fn(),
  getCloudLabPreferredNodes: vi.fn(),
  setComputeSshKey: vi.fn(),
}));

const sshProvider: ComputeCatalog['providers'][number] = {
  ...providerFields,
  id: 'existing_ssh',
  label: 'Existing SSH server',
  modes: ['attach'],
  capabilities: {},
  fields: [],
  connection_fields: [{ key: 'known_hosts', label: 'Verified host keys', type: 'textarea' }],
  secret_label: 'SSH private key',
};

function cloud(id: string, label: string): ComputeCatalog['providers'][number] {
  return {
    ...providerFields,
    id,
    label,
    modes: ['provision'],
    capabilities: {},
    fields: [],
    connection_fields: [],
  };
}

const catalog: ComputeCatalog = {
  revision: 0,
  ssh_connection_id: null,
  providers: [sshProvider, cloud('cloudlab', 'CloudLab'), cloud('chameleon', 'Chameleon')],
  deployment_profiles: [],
  secret_store_configured: true,
};

function renderTab(selected = true, onAccessDenied = vi.fn()) {
  const tab = (shown: boolean) => (
    <ComputeSettings
      selected={shown}
      onAccessDenied={onAccessDenied}
      hosted={<p>Hosted compute services</p>}
    />
  );
  const view = render(tab(selected));
  return { ...view, show: (shown: boolean) => view.rerender(tab(shown)), onAccessDenied };
}

beforeEach(() => {
  vi.mocked(api.getComputeProviders).mockResolvedValue(catalog);
  vi.mocked(api.getComputeConnections).mockResolvedValue({ connections: [] });
  vi.mocked(api.getComputeServers).mockResolvedValue({
    allocations: [],
    hosts: [],
    active_host: null,
    observed_at: '2026-12-13T00:00:00Z',
  });
  vi.mocked(api.getCloudLabAutoscaling).mockRejectedValue(new Error('Not read here.'));
  vi.mocked(api.getCloudLabDefaults).mockImplementation(pending);
  vi.mocked(api.getChameleonDefaults).mockImplementation(pending);
  vi.mocked(api.getCloudLabPreferredNodes).mockImplementation(pending);
});

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

describe('Settings → Compute', () => {
  it('reads nothing until it is shown, then sets up every part of servers in one place', async () => {
    const { show } = renderTab(false);
    expect(screen.getByText('Hosted compute services')).toBeInTheDocument();
    expect(api.getComputeProviders).not.toHaveBeenCalled();
    expect(api.getCloudLabDefaults).not.toHaveBeenCalled();

    show(true);
    const servers = await screen.findByRole('region', { name: 'New servers' });
    const autoscaling = screen.getByRole('region', { name: 'Auto-scaling' });
    const hosted = screen.getByText('Hosted compute services');
    for (const [before, after] of [
      [servers, autoscaling],
      [autoscaling, hosted],
    ]) {
      expect(before.compareDocumentPosition(after) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    // Nothing is counted before it is read.
    expect(await within(servers).findByText('Not prepared')).toBeVisible();
    for (const [id, name, page] of [
      ['accounts', 'Cloud accounts', 'cloud-accounts'],
      ['keys', 'SSH keys', 'ssh-keys'],
      ['setup', 'Server setup', 'setup'],
    ]) {
      const link = within(servers).getByRole('link', { name: `Manage ${name}` });
      expect(link).toHaveAttribute('href', `/admin/settings/servers/${page}`);
      // Where links from elsewhere land.
      expect(document.getElementById(`compute-setting-${id}`)).toContainElement(link);
    }
    expect(api.getCloudLabDefaults).toHaveBeenCalledOnce();

    show(false);
    show(true);
    expect(api.getComputeProviders).toHaveBeenCalledOnce();
  });

  it('names the accounts and the keys, and counts what is prepared', async () => {
    const saved = (id: string, provider_id: string): ComputeConnection => ({
      ...connectionFields,
      id,
      name: id,
      provider_id,
      configuration: {},
      status: 'verified',
      masked_summary: '',
      revision: 1,
      blocked_reasons: [],
    });
    vi.mocked(api.getComputeProviders).mockResolvedValue({
      ...catalog,
      deployment_profiles: [
        { id: 'one', label: 'One' },
        { id: 'two', label: 'Two' },
      ],
    });
    vi.mocked(api.getComputeConnections).mockResolvedValue({
      connections: [
        saved('lab', 'cloudlab'),
        saved('tacc', 'chameleon'),
        saved('key', 'existing_ssh'),
      ],
    });
    renderTab();
    await waitFor(() =>
      expect(document.getElementById('compute-setting-accounts')).toHaveTextContent('lab, tacc'),
    );
    expect(document.getElementById('compute-setting-keys')).toHaveTextContent('SSH keyskeyManage');
    expect(document.getElementById('compute-setting-setup')).toHaveTextContent('2 prepared');
  });

  it('reads the catalog again once Chameleon defaults are saved, for the forms that start from it', async () => {
    const defaults = {
      duration: 24,
      node_types: ['compute_zen3'],
      image: 'CC-Ubuntu24.04',
      flavor: 'baremetal',
      network: 'sharednet1',
      public_network: 'public',
      ssh_username: 'cc',
      ssh_connection_id: '',
    };
    vi.mocked(api.getChameleonDefaults).mockResolvedValue({ defaults });
    vi.mocked(api.saveChameleonDefaults).mockImplementation(async (sent) => ({ defaults: sent }));
    renderTab();
    await screen.findByRole('heading', { name: 'Chameleon defaults' });
    const section = within(document.getElementById('compute-setting-chameleon')!);
    const image = await section.findByDisplayValue('CC-Ubuntu24.04');
    startEditing('Chameleon defaults');
    fireEvent.change(image, { target: { value: 'CC-Ubuntu22.04' } });
    expect(api.getComputeProviders).toHaveBeenCalledOnce();

    reviewAndApply('Chameleon defaults');

    await waitFor(() => expect(api.getComputeProviders).toHaveBeenCalledTimes(2));
  });

  it('hands a refused read to the page', async () => {
    const refusal = new APIError('FORBIDDEN', 'Forbidden', 403);
    vi.mocked(api.getComputeProviders).mockRejectedValue(refusal);
    const { onAccessDenied } = renderTab();
    await waitFor(() => expect(onAccessDenied).toHaveBeenCalledWith(refusal));
    expect(screen.queryByText('Not prepared')).not.toBeInTheDocument();
  });
});
