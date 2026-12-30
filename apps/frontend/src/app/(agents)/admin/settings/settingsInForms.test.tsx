// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/adminConfiguration';
import * as compute from '@/lib/api/compute';
import type { CloudLabAutoscalingSnapshot, ComputeCatalog } from '@/lib/api/compute';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { providerFields, renewalPolicy } from '@/test/compute';
import { SETTINGS_PAGES, settingsServer } from '@/test/settings';

import { emptyAdminAnswers } from '../adminKept';
import { catalogueOf, hrefIn } from './catalogue';
import { moveInSettings } from './moveInSettings';
import ServerSetupPage from './servers/setup/page';
import { IN_FORMS } from './settingsInForms';
import { SettingsPages } from './SettingsPages';

vi.mock('next/navigation', async () => (await import('@/test/windowNavigation')).windowNavigation);
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-a',
}));
vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: vi.fn(),
  getRecentSaves: vi.fn(),
}));
const notRead = vi.hoisted(() => async () => Promise.reject(new Error('not part of this test')));
vi.mock('@/lib/api/adminSettings', () => ({ getAgentAdminSettings: notRead }));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: notRead,
  listAdminAuditLog: notRead,
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getChameleonDefaults: vi.fn(),
  getCloudLabAutoscaling: vi.fn(),
  getCloudLabDefaults: vi.fn(),
  getCloudLabPreferredNodes: vi.fn(),
  getComputeAutomaticSetup: vi.fn(),
  getComputeConnections: vi.fn(),
  getComputeProviders: vi.fn(),
  getComputeServers: vi.fn(),
  getComputeSetups: vi.fn(),
}));

const provider = (id: string, label: string) => ({
  ...providerFields,
  id,
  label,
  modes: ['provision' as const],
  capabilities: {},
  fields: [],
  connection_fields: [],
});
const catalog: ComputeCatalog = {
  revision: 0,
  ssh_connection_id: 'key',
  providers: [provider('cloudlab', 'CloudLab'), provider('chameleon', 'Chameleon')],
  deployment_profiles: [{ id: 'one', label: 'One' }],
  secret_store_configured: true,
};
const connection = {
  id: 'key',
  name: 'Lab key',
  provider_id: 'existing_ssh',
  configuration: {},
  status: 'verified',
  revision: 1,
  blocked_reasons: [],
};
const cloudLab = {
  project: 'lab',
  duration: 16,
  node_types: ['c6620'],
  profile_project: 'lab',
  profile_name: 'server',
  node_type_binding: 'phystype',
  ssh_username: 'operator',
};
const chameleon = {
  duration: 24,
  node_types: ['compute_zen3'],
  image: 'CC-Ubuntu24.04',
  flavor: 'baremetal',
  network: 'sharednet1',
  public_network: 'public',
  ssh_username: 'cc',
};
const policyOf = (provider_id: 'cloudlab' | 'chameleon', enabled = true) =>
  ({
    policy: {
      enabled,
      provider_id,
      revision: 1,
      min_hosts: 0,
      max_hosts: 0,
      connection_id: null,
      configuration: {},
      deployment_profiles: [],
      sandbox_storage_path: null,
      scale_down_enabled: false,
      scale_up_sustain_seconds: 60,
      scale_down_idle_seconds: 600,
      cooldown_seconds: 60,
      renewal_policy: renewalPolicy(),
    },
    runtime: { last_decision: {}, slot_status: [] },
    members: [],
    profile_reservations: [],
  }) as unknown as CloudLabAutoscalingSnapshot;

beforeEach(() => {
  emptyAdminAnswers();
  appQueryClient.clear();
  const server = settingsServer();
  vi.mocked(api.getConfiguration).mockImplementation(async () => server.read());
  vi.mocked(api.getRecentSaves).mockResolvedValue(server.history());
  vi.mocked(compute.getComputeProviders).mockResolvedValue(catalog);
  vi.mocked(compute.getComputeConnections).mockResolvedValue({
    connections: [connection],
  } as never);
  vi.mocked(compute.getComputeServers).mockResolvedValue({
    allocations: [],
    hosts: [],
    active_host: null,
    observed_at: '2026-12-30T00:00:00Z',
  });
  vi.mocked(compute.getCloudLabDefaults).mockResolvedValue({ defaults: cloudLab } as never);
  vi.mocked(compute.getChameleonDefaults).mockResolvedValue({ defaults: chameleon } as never);
  vi.mocked(compute.getCloudLabPreferredNodes).mockReturnValue(new Promise(() => {}));
  vi.mocked(compute.getCloudLabAutoscaling).mockResolvedValue(policyOf('cloudlab'));
  vi.mocked(compute.getComputeAutomaticSetup).mockResolvedValue({
    revision: 0,
    available: true,
    deployment_sha: 'c'.repeat(40),
    blocked_reasons: [],
  });
  vi.mocked(compute.getComputeSetups).mockResolvedValue({ setups: [] });
});
afterEach(() => {
  cleanup();
  window.history.replaceState(null, '', '/');
  vi.resetAllMocks();
});

/** The page of the application at `href`, as a link opens it. */
async function follow(href: string) {
  window.history.replaceState(null, '', href);
  render(
    href.startsWith('/admin/settings/servers/setup') ? <ServerSetupPage /> : <SettingsPages />,
  );
  await act(async () => {});
}

/** The auto-scaling settings that the control plane is to publish, by the name in the form. */
const AUTOSCALING: [key: string, name: string, only?: 'chameleon'][] = [
  ['enabled', 'Enable CloudLab auto-scaling'],
  ['provider_id', 'Provider'],
  ['connection_id', 'Verified CloudLab account'],
  ['min_hosts', 'Minimum hosts'],
  ['max_hosts', 'Maximum hosts'],
  ['scale_down_enabled', 'Allow guarded scale-down'],
  ['scale_up_sustain_seconds', 'Scale-up sustain (seconds)'],
  ['scale_down_idle_seconds', 'Scale-down idle (seconds)'],
  ['cooldown_seconds', 'Decision cooldown (seconds)'],
  ['renewal_policy.enabled', 'Request renewal automatically'],
  ['renewal_policy.reason', 'Renewal reason'],
  ['renewal_policy.renew_before_seconds', 'Request before expiry (minutes)'],
  ['renewal_policy.extend_to_horizon_seconds', 'Extend ahead of now (minutes)'],
  [
    'renewal_policy.move_out_before_seconds',
    'Move sandboxes to other servers before expiry (minutes, 0 = never)',
  ],
  ['renewal_policy.stop_new_groups_before_seconds', 'Stop new sandboxes before expiry (minutes)'],
  ['renewal_policy.stop_claims_before_seconds', 'Stop all new turns before expiry (minutes)'],
  ['cloudlab.node_types', 'Preferred node types (top to bottom)'],
  ['cloudlab.duration', 'Initial duration (hours)'],
  ['cloudlab.ssh_username', 'CloudLab SSH user'],
  ['cloudlab.project', 'CloudLab project'],
  ['cloudlab.group', 'Project group (optional)'],
  ['cloudlab.profile_project', 'Template project'],
  ['cloudlab.profile_name', 'Template name'],
  ['cloudlab.node_type_binding', 'Node type profile parameter'],
  ['cloudlab.bindings', 'Profile parameters (JSON object)'],
  ['chameleon.node_types', 'Preferred node types (top to bottom)', 'chameleon'],
  ['chameleon.duration', 'Initial duration (hours)', 'chameleon'],
  ['chameleon.ssh_username', 'Chameleon SSH user', 'chameleon'],
  ['chameleon.image', 'Image', 'chameleon'],
  ['chameleon.flavor', 'Flavor', 'chameleon'],
  ['chameleon.network', 'Network', 'chameleon'],
  ['chameleon.public_network', 'Floating IP network', 'chameleon'],
  ['deployment_profiles', 'One'],
  ['sandbox_storage_path', 'Sandbox storage path (optional)'],
  // The form has the settings of the provider that is chosen, and the choice of it.
  ['chameleon.image', 'Provider'],
  ['cloudlab.duration', 'Provider', 'chameleon'],
];

/** What the forms of the servers call each of theirs. */
const NAMES: Record<string, string> = {
  ssh_connection_id: 'SSH key new servers sign in with',
  'server_setup.slots': 'Servers prepared for',
  'server_setup.chat_network_pool': 'Sandbox networks',
  'server_setup.dns_server': 'DNS server',
  'server_setup.protected_cidrs': 'Blocked networks',
  'server_setup.control.username': 'SSH user',
  'server_setup.control.address': 'SSH address',
  'server_setup.control.port': 'SSH port',
  'cloudlab.project': 'CloudLab project',
  'cloudlab.duration': 'Initial duration (hours)',
  'cloudlab.node_types': 'Preferred node types (top to bottom)',
  'cloudlab.profile_project': 'Template project',
  'cloudlab.profile_name': 'Template name',
  'cloudlab.node_type_binding': 'Node type profile parameter',
  'cloudlab.ssh_username': 'CloudLab SSH user',
  'chameleon.duration': 'Chameleon initial duration (hours)',
  'chameleon.node_types': 'Chameleon preferred node types (top to bottom)',
  'chameleon.image': 'Chameleon image',
  'chameleon.flavor': 'Chameleon flavor',
  'chameleon.network': 'Chameleon network',
  'chameleon.public_network': 'Chameleon floating ip network',
  'chameleon.ssh_username': 'Chameleon SSH user',
};

const catalogue = catalogueOf(settingsServer().read(), { names: new Map(), available: null });
const PUBLISHED = catalogue.published.filter(({ document }) => document === 'compute');

describe('a link to a setting that has a form of its own', () => {
  it('is tested for every one that is published', () => {
    expect(PUBLISHED.map(({ key }) => key).sort()).toEqual(Object.keys(NAMES).sort());
    const known = new Set(AUTOSCALING.map(([key]) => key));
    const others = catalogue.published.filter(
      ({ document, key }) => IN_FORMS.has(document) && document !== 'compute' && !known.has(key),
    );
    expect(others).toEqual([]);
    expect(SETTINGS_PAGES.map(({ key }) => key)).toContain('auto-scaling');
  });

  it.each(PUBLISHED.map((field) => [field.key, field] as const))(
    'opens the form with %s, at its control',
    async (key, field) => {
      await follow(hrefIn(catalogue, field));
      await waitFor(() => expect(document.activeElement).toHaveAccessibleName(NAMES[key]));
      expect(document.activeElement).toBeEnabled();
      expect(document.activeElement).toBeVisible();
    },
  );

  it.each(AUTOSCALING)(
    'opens the form of auto-scaling at its control of %s, %s',
    async (key, name, chosen) => {
      if (chosen) vi.mocked(compute.getCloudLabAutoscaling).mockResolvedValue(policyOf(chosen));
      await follow(`/admin/settings/auto-scaling#${key}`);
      await waitFor(() => expect(document.activeElement).toHaveAccessibleName(name));
      expect(document.activeElement).toBeVisible();
      // Open, so that it takes edits.
      expect(screen.getByLabelText('Minimum hosts')).toBeEnabled();
    },
  );

  it('leads there again after Cancel, and leaves the focus alone after a read', async () => {
    await follow('/admin/settings/servers#cloudlab.project');
    const form = within(document.getElementById('compute-setting-cloudlab')!);
    const project = form.getByLabelText('CloudLab project');
    await waitFor(() => expect(project).toHaveFocus());
    form.getByLabelText('Template name').focus();
    fireEvent.click(screen.getAllByRole('button', { name: 'Refresh settings' })[0]);
    await act(async () => {});
    expect(form.getByLabelText('Template name')).toHaveFocus();
    fireEvent.click(form.getByRole('button', { name: 'Cancel editing CloudLab defaults' }));
    expect(project).toBeDisabled();
    // A link on the page itself, as in a list of changes.
    const link = document.createElement('a');
    link.href = '/admin/settings/servers#cloudlab.project';
    document.querySelector('nav[aria-label="Settings"]')!.append(link);
    fireEvent.click(link);
    await waitFor(() => expect(project).toHaveFocus());
    expect(project).toBeEnabled();
    link.remove();
  });

  it('does not lead there again when a search is over', async () => {
    await follow('/admin/settings/servers#cloudlab.project');
    const form = within(document.getElementById('compute-setting-cloudlab')!);
    const project = form.getByLabelText('CloudLab project');
    await waitFor(() => expect(project).toHaveFocus());
    const search = screen.getByRole('searchbox', { name: 'Find a setting' });
    search.focus();
    fireEvent.change(search, { target: { value: 'name' } });
    expect(project).not.toBeVisible();
    fireEvent.change(search, { target: { value: '' } });
    await waitFor(() => expect(project).toBeVisible());
    await act(() => new Promise((resolve) => requestAnimationFrame(() => resolve(undefined))));
    expect(search).toHaveFocus();
  });

  it('goes to the name of a control that takes no edits now', async () => {
    vi.mocked(compute.getCloudLabAutoscaling).mockResolvedValue(policyOf('cloudlab', false));
    await follow('/admin/settings/auto-scaling#enabled');
    await waitFor(() =>
      expect(document.activeElement).toHaveTextContent(/^Enable CloudLab auto-scaling$/),
    );
  });

  it('opens the form of Server setup from that page too, each time', async () => {
    await follow('/admin/settings/servers/setup');
    expect(await screen.findByRole('button', { name: 'Prepare' })).toBeEnabled();
    expect(screen.queryByRole('dialog')).toBeNull();
    const dns = '/admin/settings/servers/setup#server_setup.dns_server';
    for (const name of ['DNS server', 'DNS server', 'Blocked networks']) {
      const href = name === 'DNS server' ? dns : dns.replace('dns_server', 'protected_cidrs');
      act(() => expect(moveInSettings(href)).toBe(true));
      expect(window.location.hash).toBe(new URL(href, window.location.href).hash);
      await waitFor(() => expect(screen.getByLabelText(name)).toHaveFocus());
      fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
      expect(screen.queryByRole('dialog')).toBeNull();
    }
    // The page itself, and any other, are for Next.js to open.
    expect(moveInSettings('/admin/settings/servers/setup')).toBe(false);
    expect(moveInSettings('/admin/settings/servers#cloudlab.project')).toBe(false);
  });

  it('opens nothing where servers cannot be prepared yet', async () => {
    vi.mocked(compute.getComputeAutomaticSetup).mockResolvedValue({
      revision: 0,
      available: false,
      deployment_sha: 'c'.repeat(40),
      blocked_reasons: [{ code: 'host_signing_key_missing', message: 'No signing key.' }],
    } as never);
    await follow('/admin/settings/servers/setup#server_setup.dns_server');
    expect(await screen.findByText('No signing key.')).toBeVisible();
    expect(screen.queryByRole('dialog')).toBeNull();
  });
});
