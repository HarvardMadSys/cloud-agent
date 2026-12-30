// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type {
  CloudLabAutoscalingSnapshot,
  CloudLabPreferredNodesSnapshot,
  ComputeCatalog,
  ComputeConnection,
} from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { connectionFields, providerFields, renewalPolicy } from '@/test/compute';
import { applyChanges, startEditing } from '@/test/reviewedSettings';

import { STALLED_READ_MS } from '@/lib/usePoll';
import { openAbout } from '../aboutTestFixtures';
import CloudLabAutoscaling from './CloudLabAutoscaling';
import { chooseOption } from '@/components/ui/__tests__/select';
import { deferred } from '@/test/deferred';
import { fakePollTimers } from '@/test/pollTimers';
import { setPageHidden } from '@/test/pageVisibility';

vi.mock('@/lib/api/compute', () => ({
  getCloudLabAutoscaling: vi.fn(),
  getCloudLabPreferredNodes: vi.fn(),
  updateCloudLabAutoscaling: vi.fn(),
}));

const catalog: ComputeCatalog = {
  revision: 0,
  secret_store_configured: true,
  ssh_connection_id: 'ssh-key',
  providers: [
    {
      ...providerFields,
      id: 'cloudlab',
      label: 'CloudLab',
      modes: ['provision'],
      capabilities: {},
      connection_fields: [],
      fields: [
        {
          key: 'node_types',
          label: 'Preferred node types (top to bottom)',
          type: 'string_list',
          default: ['r6615', 'c6620', 'r650', 'r6525', 'c6525-100g', 'c6525-25g'],
        },
        {
          key: 'node_type_binding',
          label: 'Node type profile parameter',
          type: 'text',
          default: 'phystype',
        },
      ],
    },
  ],
  deployment_profiles: [
    { id: 'profile-a', label: 'Host A' },
    { id: 'profile-b', label: 'Host B' },
    { id: 'profile-spare', label: 'Rotation spare' },
  ],
};

const connections: ComputeConnection[] = [
  {
    ...connectionFields,
    id: 'cloudlab-account',
    name: 'FAST CloudLab',
    provider_id: 'cloudlab',
    configuration: {},
    status: 'verified',
    masked_summary: 'CloudLab account configured',
    revision: 1,
    blocked_reasons: [],
  },
  {
    ...connectionFields,
    id: 'ssh-key',
    name: 'CloudLab SSH key',
    provider_id: 'existing_ssh',
    configuration: {},
    status: 'verified',
    masked_summary: 'SSH key configured',
    revision: 1,
    blocked_reasons: [],
  },
];

const preferredNodes: CloudLabPreferredNodesSnapshot = {
  nodes: [
    {
      node_type: 'c6620',
      site: 'Utah',
      available: 54,
      total: 132,
      introduced_year: 2025,
      physical_cores: 28,
      logical_threads: 56,
      memory_gib: 128,
    },
    {
      node_type: 'c6525-25g',
      site: 'Utah',
      available: 0,
      total: 144,
      introduced_year: 2021,
      physical_cores: 16,
      logical_threads: 32,
      memory_gib: 128,
    },
  ],
  observed_at: '2026-10-11T12:00:00Z',
  source: 'CloudLab public hardware inventory',
  filters: {
    total_greater_than: 20,
    minimum_introduced_year: 2021,
    minimum_physical_cores: 16,
    minimum_memory_gib: 128,
    general_purpose_only: true,
  },
};

const chameleonCatalog: ComputeCatalog = {
  ...catalog,
  providers: [
    ...catalog.providers,
    {
      ...providerFields,
      id: 'chameleon',
      label: 'Chameleon',
      modes: ['attach', 'provision'],
      capabilities: {},
      connection_fields: [],
      fields: [
        { key: 'duration', label: 'Duration (hours)', type: 'number', default: 24 },
        {
          key: 'node_types',
          label: 'Node types (top to bottom)',
          type: 'string_list',
          default: ['compute_zen3', 'compute_icelake_r650'],
        },
        { key: 'image', label: 'Image', type: 'text', default: 'CC-Ubuntu24.04' },
      ],
    },
  ],
};

const chameleonConnections: ComputeConnection[] = [
  ...connections,
  {
    ...connectionFields,
    id: 'chameleon-account',
    name: 'TACC lease account',
    provider_id: 'chameleon',
    configuration: {},
    status: 'verified',
    masked_summary: 'Application credential configured',
    revision: 1,
    blocked_reasons: [],
  },
];

function autoscaling(over: Partial<CloudLabAutoscalingSnapshot> = {}): CloudLabAutoscalingSnapshot {
  return {
    policy: {
      revision: 3,
      enabled: false,
      provider_id: 'cloudlab',
      min_hosts: 1,
      max_hosts: 2,
      connection_id: 'cloudlab-account',
      configuration: {
        project: 'FAST25',
        group: 'research',
        profile_project: 'CloudLab',
        profile_name: 'cloud-agent',
        duration: 8,
        bindings: { phystype: 'm510' },
        node_types: ['r6615', 'c6620', 'r650', 'r6525', 'c6525-100g', 'c6525-25g'],
        node_type_binding: 'phystype',
        ssh_username: 'operator',
        host_key_source: 'registration',
      },
      deployment_profiles: ['profile-a', 'profile-b', 'profile-spare'],
      sandbox_storage_path: '/mnt/cloud-agent',
      renewal_policy: renewalPolicy({
        enabled: true,
        reason: 'Keep the staging pool available',
        node_types: ['m510'],
      }),
      scale_up_sustain_seconds: 120,
      scale_down_idle_seconds: 3600,
      cooldown_seconds: 600,
      scale_down_enabled: false,
    },
    runtime: {
      generation: 8,
      pressure_since: '2026-10-11T12:00:00Z',
      idle_since: null,
      cooldown_until: null,
      last_decision: { action: 'hold', reason: 'cooldown' },
      last_decision_at: '2026-10-11T12:01:00Z',
      blocker_code: null,
      blocker_message: null,
      updated_at: '2026-10-11T12:01:00Z',
      observed_at: '2026-10-11T12:01:00Z',
      queue_pressure: 2,
      slot_status: [
        {
          allocation_id: 'allocation-a',
          host: 'host-a',
          desired_slots: 6,
          applied_slots: 6,
          blocker_code: null,
        },
      ],
    },
    members: [
      {
        allocation_id: 'allocation-a',
        deployment_profile: 'profile-a',
        state: 'active',
        created_at: '2026-10-11T11:00:00Z',
        updated_at: '2026-10-11T12:01:00Z',
        host: 'host-a',
        slots_total: 6,
        slots_desired: 6,
        latest_operation_id: 'operation-a',
        latest_operation_kind: 'acquire',
        latest_operation_state: 'succeeded',
        latest_operation_message: 'Host is ready.',
        latest_acquire_operation_id: 'operation-a',
        latest_acquire_state: 'succeeded',
        latest_acquire_message: 'Host is ready.',
      },
    ],
    observed_at: '2026-10-10T12:00:00Z',
    profile_reservations: [
      {
        deployment_profile: 'profile-a',
        allocation_id: 'allocation-a',
        created_at: '2026-10-11T11:00:00Z',
        updated_at: '2026-10-11T12:01:00Z',
      },
    ],
    ...over,
  };
}

const CARD = 'Auto-scaling';

/** Renders the form and opens it with Edit once the policy is read: it is read-only until then. */
async function renderEditing(form: ReactElement) {
  const view = render(form);
  await screen.findByRole('button', { name: `Edit ${CARD}` });
  startEditing(CARD);
  return view;
}

const reviewButton = () => screen.getByRole('button', { name: `Review ${CARD} changes` });

/** Review changes, then Apply changes if the draft passes its checks and the review opens. */
function save() {
  fireEvent.click(reviewButton());
  const review = screen.queryByRole('dialog', { name: 'Review changes' });
  if (review) applyChanges(review);
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue(autoscaling());
  vi.mocked(api.getCloudLabPreferredNodes).mockResolvedValue(preferredNodes);
  vi.mocked(api.updateCloudLabAutoscaling).mockImplementation(async (request) => {
    const current = autoscaling();
    return {
      ...current,
      policy: { ...request.policy, revision: request.expected_revision + 1 },
    };
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('CloudLab auto-scaling panel', () => {
  it('shows durable pool status, manual-allocation boundaries, and the fixed slot result', async () => {
    render(<CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />);

    expect(await screen.findByText(/2 waiting/)).toBeInTheDocument();
    expect(openAbout('Auto-scaling')).toHaveTextContent(
      'It never touches servers you add yourself. Turning it off stops new decisions and releases no server.',
    );
    expect(screen.getByText(/hold · cooldown/)).toBeInTheDocument();
    expect(screen.getByText(/6 applied \/ 6 desired/)).toBeInTheDocument();
    expect(screen.getByText(/Registered by each node at first boot/)).toBeInTheDocument();
    expect(openAbout('Current status')).toHaveTextContent(
      /latest capacity report\. Each runs 3 turns for every 8 logical cores.* One too small for 2 turns gets no limit\./,
    );
    expect(openAbout('Request renewal automatically')).toHaveTextContent(
      'is not moved to a new node when its renewal is refused',
    );
  });

  it('saves the preferred list in order independently of current free inventory', async () => {
    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );

    const preferences = await screen.findByLabelText('Preferred node types (top to bottom)');
    fireEvent.change(preferences, {
      target: { value: 'c6525-25g, r650\nr6615\nc6525-25g' },
    });
    save();

    await waitFor(() => expect(api.updateCloudLabAutoscaling).toHaveBeenCalledTimes(1));
    expect(
      vi.mocked(api.updateCloudLabAutoscaling).mock.calls[0][0].policy.configuration,
    ).toMatchObject({
      node_types: ['c6525-25g', 'r650', 'r6615'],
      node_type_binding: 'phystype',
    });
  });

  it('lists modern nodes with more than 20 total, including no free nodes, pins one with the configured profile parameter without dropping other bindings, and restores ordered preferences', async () => {
    const current = autoscaling();
    current.policy.configuration.node_type_binding = 'hardware';
    current.policy.configuration.bindings = {
      hardware: 'r650',
      phystype: 'legacy',
      dataMount: '/mydata',
    };
    vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue(current);

    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );

    expect(await screen.findByText('c6620 · 54 free of 132')).toBeInTheDocument();
    expect(screen.getByText('c6525-25g · 0 free of 144')).toBeInTheDocument();
    expect(openAbout('Preferred node inventory')).toHaveTextContent('more than 20 nodes in total');
    expect(screen.getByLabelText('Preferred node types (top to bottom)')).toHaveValue(
      'r6615\nc6620\nr650\nr6525\nc6525-100g\nc6525-25g',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Use c6620' }));
    const bindings = screen.getByLabelText(
      'Profile parameters (JSON object)',
    ) as HTMLTextAreaElement;
    expect(JSON.parse(bindings.value)).toEqual({
      hardware: 'c6620',
      phystype: 'legacy',
      dataMount: '/mydata',
    });
    expect(screen.getByRole('button', { name: 'Use c6620' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    // The pinned binding is what is saved.
    save();
    await waitFor(() => expect(api.updateCloudLabAutoscaling).toHaveBeenCalledTimes(1));
    expect(
      vi.mocked(api.updateCloudLabAutoscaling).mock.calls[0][0].policy.configuration.bindings,
    ).toEqual({ hardware: 'c6620', phystype: 'legacy', dataMount: '/mydata' });
    expect(await screen.findByRole('status')).toHaveTextContent('settings saved');

    // Saved, the form is read-only again until Edit.
    expect(screen.getByRole('button', { name: 'Use ordered preferences' })).toBeDisabled();
    startEditing(CARD);
    fireEvent.click(screen.getByRole('button', { name: 'Use ordered preferences' }));
    expect(JSON.parse(bindings.value)).toEqual({ phystype: 'legacy', dataMount: '/mydata' });
    expect(screen.getByRole('button', { name: 'Use c6620' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
    save();

    await waitFor(() => expect(api.updateCloudLabAutoscaling).toHaveBeenCalledTimes(2));
    expect(
      vi.mocked(api.updateCloudLabAutoscaling).mock.calls[1][0].policy.configuration,
    ).toMatchObject({
      node_types: ['r6615', 'c6620', 'r650', 'r6525', 'c6525-100g', 'c6525-25g'],
      node_type_binding: 'hardware',
      bindings: { phystype: 'legacy', dataMount: '/mydata' },
    });
  });

  it('uses catalog preferences for a policy without node types without marking the form edited', async () => {
    const current = autoscaling();
    delete current.policy.configuration.node_types;
    delete current.policy.configuration.node_type_binding;
    vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue(current);
    const customized: ComputeCatalog = {
      ...catalog,
      providers: catalog.providers.map((provider) => ({
        ...provider,
        fields: provider.fields.map((field) => ({
          ...field,
          default: field.key === 'node_types' ? ['r650', 'c6620'] : 'hardware',
        })),
      })),
    };

    await renderEditing(
      <CloudLabAutoscaling catalog={customized} connections={connections} activeHost={null} />,
    );

    expect(await screen.findByLabelText('Preferred node types (top to bottom)')).toHaveValue(
      'r650\nc6620',
    );
    expect(screen.getByLabelText('Node type profile parameter')).toHaveValue('hardware');
    expect(reviewButton()).toBeDisabled();

    fireEvent.change(screen.getByLabelText('CloudLab project'), {
      target: { value: 'UPDATED-PROJECT' },
    });
    save();

    await waitFor(() => expect(api.updateCloudLabAutoscaling).toHaveBeenCalledTimes(1));
    expect(
      vi.mocked(api.updateCloudLabAutoscaling).mock.calls[0][0].policy.configuration,
    ).toMatchObject({ node_types: ['r650', 'c6620'], node_type_binding: 'hardware' });
  });

  it('takes refreshed catalog preferences into a form nobody has edited', async () => {
    const current = autoscaling();
    delete current.policy.configuration.node_types;
    vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue(current);
    const preferring = (nodeTypes: string[]): ComputeCatalog => ({
      ...catalog,
      providers: catalog.providers.map((provider) => ({
        ...provider,
        fields: provider.fields.map((field) =>
          field.key === 'node_types' ? { ...field, default: nodeTypes } : field,
        ),
      })),
    });
    const form = (nodeTypes: string[]) => (
      <CloudLabAutoscaling
        catalog={preferring(nodeTypes)}
        connections={connections}
        activeHost={null}
      />
    );
    const view = await renderEditing(form(['r650']));
    const preferences = () => screen.getByLabelText('Preferred node types (top to bottom)');
    await waitFor(() => expect(preferences()).toHaveValue('r650'));

    // Saving defaults in Settings → Servers reads the catalog again.
    view.rerender(form(['c6620', 'r650']));

    await waitFor(() => expect(preferences()).toHaveValue('c6620\nr650'));
    expect(reviewButton()).toBeDisabled();
  });

  it('preserves an explicitly empty preferred list instead of replacing it with catalog defaults', async () => {
    const current = autoscaling();
    current.policy.configuration.node_types = [];
    vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue(current);

    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );

    expect(await screen.findByLabelText('Preferred node types (top to bottom)')).toHaveValue('');
    fireEvent.change(screen.getByLabelText('CloudLab project'), {
      target: { value: 'UPDATED-PROJECT' },
    });
    save();

    await waitFor(() => expect(api.updateCloudLabAutoscaling).toHaveBeenCalledTimes(1));
    expect(
      vi.mocked(api.updateCloudLabAutoscaling).mock.calls[0][0].policy.configuration.node_types,
    ).toEqual([]);
  });

  it('keeps policy editing available when live node availability fails', async () => {
    vi.mocked(api.getCloudLabPreferredNodes).mockRejectedValue(
      new APIError(
        'cloudlab_availability_unavailable',
        'CloudLab node availability is temporarily unavailable.',
        503,
      ),
    );

    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );

    expect(
      await screen.findByText(/Preferred-node availability is temporarily unavailable/),
    ).toBeInTheDocument();
    const project = screen.getByLabelText('CloudLab project');
    fireEvent.change(project, { target: { value: 'EDITED-WITHOUT-AVAILABILITY' } });
    save();

    await waitFor(() => expect(api.updateCloudLabAutoscaling).toHaveBeenCalledTimes(1));
    expect(api.getCloudLabAutoscaling).toHaveBeenCalledTimes(1);
  });

  it('saves an unrelated disabled-policy edit from revision zero without inventing provider configuration', async () => {
    const empty = autoscaling();
    empty.policy = {
      ...empty.policy,
      revision: 0,
      enabled: false,
      min_hosts: 0,
      max_hosts: 0,
      connection_id: null,
      configuration: {},
      deployment_profiles: [],
      sandbox_storage_path: null,
      renewal_policy: {
        ...empty.policy.renewal_policy,
        enabled: false,
        reason: '',
        rotation_enabled: false,
        node_types: [],
      },
    };
    empty.members = [];
    empty.profile_reservations = [];
    empty.runtime = {
      ...empty.runtime,
      pressure_since: null,
      queue_pressure: 0,
      slot_status: [],
    };
    vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue(empty);

    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );

    const sustain = await screen.findByLabelText('Scale-up sustain (seconds)');
    const storagePath = screen.getByLabelText('Sandbox storage path (optional)');
    expect(storagePath).not.toBeRequired();
    fireEvent.change(storagePath, { target: { value: '   ' } });
    fireEvent.change(sustain, { target: { value: '180' } });
    expect(reviewButton()).toBeEnabled();
    save();

    await waitFor(() => expect(api.updateCloudLabAutoscaling).toHaveBeenCalledTimes(1));
    const request = vi.mocked(api.updateCloudLabAutoscaling).mock.calls[0][0];
    expect(request).toMatchObject({
      expected_revision: 0,
      policy: {
        enabled: false,
        max_hosts: 0,
        connection_id: null,
        configuration: {},
        deployment_profiles: [],
        sandbox_storage_path: null,
        scale_up_sustain_seconds: 180,
      },
    });
  });

  it('serializes a cleared optional storage path as null', async () => {
    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );

    const storagePath = await screen.findByLabelText('Sandbox storage path (optional)');
    fireEvent.change(storagePath, { target: { value: '   ' } });
    expect(reviewButton()).toBeEnabled();
    save();

    await waitFor(() => expect(api.updateCloudLabAutoscaling).toHaveBeenCalledTimes(1));
    expect(
      vi.mocked(api.updateCloudLabAutoscaling).mock.calls[0][0].policy.sandbox_storage_path,
    ).toBeNull();
  });

  it('configures automatic renewal in minutes and keeps node rotation disabled', async () => {
    const withoutRenewal = autoscaling();
    withoutRenewal.policy.renewal_policy = {
      ...withoutRenewal.policy.renewal_policy,
      enabled: false,
      reason: '',
      rotation_enabled: false,
    };
    vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue(withoutRenewal);

    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );

    const enabled = await screen.findByRole('checkbox', {
      name: /Request renewal automatically/,
    });
    expect(enabled).not.toBeChecked();
    expect(screen.queryByLabelText(/Move to a new node/)).not.toBeInTheDocument();
    fireEvent.click(enabled);
    expect(reviewButton()).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Enter a reason before enabling automatic lease renewal.',
    );

    fireEvent.change(screen.getByLabelText('Renewal reason'), {
      target: { value: 'Keep the staging pool ready' },
    });
    fireEvent.change(screen.getByLabelText('Request before expiry (minutes)'), {
      target: { value: '120' },
    });
    fireEvent.change(screen.getByLabelText('Extend ahead of now (minutes)'), {
      target: { value: '360' },
    });
    fireEvent.change(screen.getByLabelText('Stop new sandboxes before expiry (minutes)'), {
      target: { value: '60' },
    });
    fireEvent.change(screen.getByLabelText('Stop all new turns before expiry (minutes)'), {
      target: { value: '30' },
    });
    const moveOut = screen.getByLabelText(
      'Move sandboxes to other servers before expiry (minutes, 0 = never)',
    );
    // The policy's default: two hours.
    expect(moveOut).toHaveValue(120);
    fireEvent.change(moveOut, { target: { value: '90' } });
    save();

    await waitFor(() => expect(api.updateCloudLabAutoscaling).toHaveBeenCalledTimes(1));
    expect(
      vi.mocked(api.updateCloudLabAutoscaling).mock.calls[0][0].policy.renewal_policy,
    ).toMatchObject({
      enabled: true,
      reason: 'Keep the staging pool ready',
      renew_before_seconds: 7200,
      extend_to_horizon_seconds: 21600,
      stop_new_groups_before_seconds: 3600,
      stop_claims_before_seconds: 1800,
      move_out_before_seconds: 5400,
      rotation_enabled: false,
    });
  });

  it('blocks unordered lease-renewal timing', async () => {
    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );

    const horizon = await screen.findByLabelText('Extend ahead of now (minutes)');
    fireEvent.change(horizon, { target: { value: '60' } });

    expect(screen.getByRole('alert')).toHaveTextContent(
      'horizon > renewal lead > stop new sandboxes, with stop new turns no longer than stop new sandboxes',
    );
    expect(reviewButton()).toBeDisabled();
    expect(api.updateCloudLabAutoscaling).not.toHaveBeenCalled();
  });

  it('prevents enablement while placement is pinned or profile capacity is insufficient', async () => {
    const withoutCapacity = autoscaling();
    withoutCapacity.policy.deployment_profiles = ['profile-a'];
    vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue(withoutCapacity);

    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost="host-a" />,
    );

    const enabled = await screen.findByRole('checkbox', {
      name: /Enable CloudLab auto-scaling/,
    });
    expect(enabled).toBeDisabled();
    expect(screen.getByText(/Set New sandbox location to Any server/)).toBeInTheDocument();
    expect(screen.getByText(/Select at least 2 available deployment profiles/)).toBeInTheDocument();
  });

  it('pauses an enabled pool without node types with degraded credentials without adding inherited defaults', async () => {
    const active = autoscaling();
    active.policy.enabled = true;
    delete active.policy.configuration.node_types;
    delete active.policy.configuration.node_type_binding;
    vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue(active);
    const degradedConnections = connections.map((connection) =>
      connection.id === 'cloudlab-account'
        ? { ...connection, status: 'unverified' as const }
        : connection,
    );

    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={degradedConnections} activeHost={null} />,
    );

    const enabled = await screen.findByRole('checkbox', {
      name: /Enable CloudLab auto-scaling/,
    });
    expect(enabled).toBeChecked();
    expect(screen.getByLabelText('Preferred node types (top to bottom)')).toHaveValue(
      'r6615\nc6620\nr650\nr6525\nc6525-100g\nc6525-25g',
    );
    fireEvent.click(enabled);
    expect(reviewButton()).toBeEnabled();
    save();

    await waitFor(() => expect(api.updateCloudLabAutoscaling).toHaveBeenCalledTimes(1));
    const { revision, ...policy } = active.policy;
    expect(vi.mocked(api.updateCloudLabAutoscaling).mock.calls[0][0]).toEqual({
      expected_revision: revision,
      policy: { ...policy, enabled: false },
    });
    expect(screen.getByLabelText('Preferred node types (top to bottom)')).toHaveValue(
      'r6615\nc6620\nr650\nr6525\nc6525-100g\nc6525-25g',
    );
  });

  it('requires verified credentials when preferences are edited while pausing a pool without node types', async () => {
    const active = autoscaling();
    active.policy.enabled = true;
    delete active.policy.configuration.node_types;
    delete active.policy.configuration.node_type_binding;
    vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue(active);
    const degradedConnections = connections.map((connection) =>
      connection.id === 'cloudlab-account'
        ? { ...connection, status: 'unverified' as const }
        : connection,
    );

    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={degradedConnections} activeHost={null} />,
    );

    fireEvent.change(await screen.findByLabelText('Preferred node types (top to bottom)'), {
      target: { value: 'c6620\nr650' },
    });
    fireEvent.click(screen.getByRole('checkbox', { name: /Enable CloudLab auto-scaling/ }));

    const review = reviewButton();
    expect(review).toBeDisabled();
    expect(screen.getByText('Select a verified CloudLab account connection.')).toBeInTheDocument();
    fireEvent.click(review);
    expect(api.updateCloudLabAutoscaling).not.toHaveBeenCalled();
  });

  it('saves a revisioned reference-only policy and forces host-key registration', async () => {
    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );

    fireEvent.change(await screen.findByLabelText('Project group (optional)'), {
      target: { value: 'systems' },
    });
    fireEvent.click(screen.getByRole('checkbox', { name: /Enable CloudLab auto-scaling/ }));
    expect(screen.getByText('2 unsaved changes')).toBeInTheDocument();
    fireEvent.click(reviewButton());
    const review = screen.getByRole('dialog', { name: 'Review changes' });
    expect(review).toHaveTextContent('2 changes');
    expect(review).toHaveTextContent(/Auto-scalingCurrent valueOffNew valueOn/);
    expect(review).toHaveTextContent(/Project groupCurrent valueresearchNew valuesystems/);
    expect(api.updateCloudLabAutoscaling).not.toHaveBeenCalled();
    applyChanges(review);

    await waitFor(() => expect(api.updateCloudLabAutoscaling).toHaveBeenCalledTimes(1));
    const request = vi.mocked(api.updateCloudLabAutoscaling).mock.calls[0][0];
    expect(request.expected_revision).toBe(3);
    expect(request.policy).toMatchObject({
      enabled: true,
      connection_id: 'cloudlab-account',
      deployment_profiles: ['profile-a', 'profile-b', 'profile-spare'],
      configuration: {
        group: 'systems',
        host_key_source: 'registration',
        bindings: { phystype: 'm510' },
      },
    });
    expect(JSON.stringify(request)).not.toContain('private');
    expect(await screen.findByRole('status')).toHaveTextContent('settings saved');
  });

  it('preserves a draft on revision conflict and offers an explicit refresh', async () => {
    vi.mocked(api.updateCloudLabAutoscaling).mockRejectedValue(
      new APIError('revision_conflict', 'Settings changed in another tab.', 409),
    );
    const latest = autoscaling();
    latest.policy = {
      ...latest.policy,
      revision: 4,
      configuration: { ...latest.policy.configuration, project: 'SERVER-VALUE' },
    };
    vi.mocked(api.getCloudLabAutoscaling)
      .mockResolvedValueOnce(autoscaling())
      .mockResolvedValueOnce(latest);

    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );
    const project = await screen.findByLabelText('CloudLab project');
    fireEvent.change(project, { target: { value: 'MY-DRAFT' } });
    save();

    // The review says why; back to editing, the draft is kept.
    const review = screen.getByRole('dialog', { name: 'Review changes' });
    expect(await within(review).findByRole('alert')).toHaveTextContent('another tab');
    fireEvent.click(within(review).getByRole('button', { name: 'Back to editing' }));
    expect(screen.getByRole('alert')).toHaveTextContent('another tab');
    expect(project).toHaveValue('MY-DRAFT');
    expect(screen.getByText(/Your draft is preserved/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Refresh from server' }));
    await waitFor(() => expect(project).toHaveValue('SERVER-VALUE'));
    expect(screen.getByText('Revision 4')).toBeInTheDocument();
  });
  it('treats revision-zero bindings as provider configuration and serializes them', async () => {
    const empty = autoscaling();
    empty.policy = {
      ...empty.policy,
      revision: 0,
      enabled: false,
      min_hosts: 0,
      max_hosts: 0,
      connection_id: null,
      configuration: {},
      deployment_profiles: [],
      sandbox_storage_path: null,
      renewal_policy: {
        ...empty.policy.renewal_policy,
        enabled: false,
        reason: '',
        rotation_enabled: false,
        node_types: [],
      },
    };
    empty.members = [];
    empty.profile_reservations = [];
    vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue(empty);

    const keyless = { ...catalog, ssh_connection_id: null };
    const { rerender } = await renderEditing(
      <CloudLabAutoscaling catalog={keyless} connections={connections} activeHost={null} />,
    );

    fireEvent.change(await screen.findByLabelText('Profile parameters (JSON object)'), {
      target: { value: '{"phystype":"m510"}' },
    });
    expect(reviewButton()).toBeDisabled();
    expect(screen.getByText('Select a verified CloudLab account connection.')).toBeInTheDocument();
    const noKey = 'Choose the SSH key new servers sign in with, in Settings → Servers.';
    expect(screen.getByText(noKey)).toBeInTheDocument();
    // Autoscaled servers sign in with the one key Settings names: none is chosen here.
    expect(screen.queryByLabelText('Verified SSH key')).not.toBeInTheDocument();
    rerender(<CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />);
    expect(screen.queryByText(noKey)).not.toBeInTheDocument();
    expect(screen.getByText('CloudLab SSH key')).toBeInTheDocument();

    chooseOption(screen.getByLabelText('Verified CloudLab account'), 'FAST CloudLab');
    fireEvent.change(screen.getByLabelText('CloudLab project'), {
      target: { value: 'FAST25' },
    });
    fireEvent.change(screen.getByLabelText('Template project'), {
      target: { value: 'CloudLab' },
    });
    fireEvent.change(screen.getByLabelText('Template name'), {
      target: { value: 'cloud-agent' },
    });
    fireEvent.change(screen.getByLabelText('CloudLab SSH user'), {
      target: { value: 'operator' },
    });
    expect(reviewButton()).toBeEnabled();
    save();

    await waitFor(() => expect(api.updateCloudLabAutoscaling).toHaveBeenCalledTimes(1));
    expect(vi.mocked(api.updateCloudLabAutoscaling).mock.calls[0][0]).toMatchObject({
      expected_revision: 0,
      policy: {
        configuration: {
          project: 'FAST25',
          profile_project: 'CloudLab',
          profile_name: 'cloud-agent',
          bindings: { phystype: 'm510' },
          ssh_username: 'operator',
          host_key_source: 'registration',
        },
      },
    });
  });

  it('disables every editable control while a save is pending', async () => {
    const write = deferred<CloudLabAutoscalingSnapshot>();
    vi.mocked(api.updateCloudLabAutoscaling).mockReturnValue(write.promise);

    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );

    const project = await screen.findByLabelText('CloudLab project');
    const bindings = screen.getByLabelText('Profile parameters (JSON object)');
    fireEvent.change(project, { target: { value: 'EDITED-BEFORE-SAVE' } });
    save();

    await waitFor(() => expect(api.updateCloudLabAutoscaling).toHaveBeenCalledTimes(1));
    expect(project).toBeDisabled();
    expect(bindings).toBeDisabled();
    expect(screen.getByLabelText('Verified CloudLab account')).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: /Allow guarded scale-down/ })).toBeDisabled();

    const saved = autoscaling();
    saved.policy = {
      ...saved.policy,
      revision: 4,
      configuration: { ...saved.policy.configuration, project: 'EDITED-BEFORE-SAVE' },
    };
    await act(async () => {
      write.resolve(saved);
      await write.promise;
    });

    // Saved, the form shows the saved policy, read-only until Edit.
    expect(project).toBeDisabled();
    expect(project).toHaveValue('EDITED-BEFORE-SAVE');
    expect(screen.getByText('Revision 4')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: `Edit ${CARD}` })).toHaveFocus();
    startEditing(CARD);
    expect(project).toBeEnabled();
  });

  it('keeps why a draft is refused while later reads fail and succeed again', async () => {
    fakePollTimers();
    vi.mocked(api.updateCloudLabAutoscaling).mockRejectedValue(
      new APIError('invalid', 'The project is unknown.', 422),
    );
    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );
    const project = screen.getByLabelText('CloudLab project');
    fireEvent.change(project, { target: { value: 'MY-DRAFT' } });
    save();
    const review = screen.getByRole('dialog', { name: 'Review changes' });
    await within(review).findByRole('alert');
    fireEvent.click(within(review).getByRole('button', { name: 'Back to editing' }));
    const alerts = () => screen.queryAllByRole('alert').map((alert) => alert.textContent);
    expect(alerts()).toEqual(['The project is unknown.']);

    vi.mocked(api.getCloudLabAutoscaling).mockRejectedValueOnce(new Error('Not reachable'));
    await act(async () => vi.advanceTimersByTimeAsync(10_000));
    expect(alerts()).toEqual(['Not reachable', 'The project is unknown.']);
    await act(async () => vi.advanceTimersByTimeAsync(10_000));
    expect(alerts()).toEqual(['The project is unknown.']);

    fireEvent.change(project, { target: { value: 'ANOTHER' } });
    expect(alerts()).toEqual([]);
  });

  it.each([
    ['the saved CloudLab default', 16, 16],
    ['4 hours where the catalog has no default', undefined, 4],
  ])('shows %s for a policy without a duration', async (_, saved, shown) => {
    const current = autoscaling();
    const { duration: _duration, ...configuration } = current.policy.configuration;
    vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue({
      ...current,
      policy: { ...current.policy, configuration },
    });
    const [cloudlab] = catalog.providers;
    const field = { key: 'duration', label: 'Initial duration (hours)', type: 'number' } as const;
    const fields = [...cloudlab.fields, { ...field, default: saved }];
    render(
      <CloudLabAutoscaling
        catalog={{ ...catalog, providers: [{ ...cloudlab, fields }] }}
        connections={connections}
        activeHost={null}
      />,
    );
    expect(await screen.findByLabelText('Initial duration (hours)')).toHaveValue(shown);
  });

  it('waits for a poll slower than its tick, and cancels it when it is closed', async () => {
    fakePollTimers();
    const slow = deferred<CloudLabAutoscalingSnapshot>();
    vi.mocked(api.getCloudLabAutoscaling)
      .mockResolvedValueOnce(autoscaling())
      .mockReturnValueOnce(slow.promise)
      .mockReturnValueOnce(deferred<CloudLabAutoscalingSnapshot>().promise);
    const { unmount } = render(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );
    await screen.findByText('Revision 3');
    await act(async () => vi.advanceTimersByTimeAsync(STALLED_READ_MS));
    expect(api.getCloudLabAutoscaling).toHaveBeenCalledTimes(2);
    const { policy, ...rest } = autoscaling();
    await act(async () => slow.resolve({ ...rest, policy: { ...policy, revision: 9 } }));
    expect(screen.getByText('Revision 9')).toBeInTheDocument();

    await act(async () => vi.advanceTimersByTimeAsync(10_000));
    const signal = vi.mocked(api.getCloudLabAutoscaling).mock.calls[2][0];
    expect(signal?.aborted).toBe(false);
    unmount();
    expect(signal?.aborted).toBe(true);
  });

  it('replaces a poll that has not answered within the limit', async () => {
    fakePollTimers();
    const { policy, ...rest } = autoscaling();
    vi.mocked(api.getCloudLabAutoscaling)
      .mockResolvedValueOnce(autoscaling())
      .mockReturnValueOnce(deferred<CloudLabAutoscalingSnapshot>().promise)
      .mockResolvedValueOnce({ ...rest, policy: { ...policy, revision: 9 } });
    render(<CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />);
    await screen.findByText('Revision 3');
    await act(async () => vi.advanceTimersByTimeAsync(10_000 + STALLED_READ_MS));
    expect(api.getCloudLabAutoscaling).toHaveBeenCalledTimes(3);
    expect(vi.mocked(api.getCloudLabAutoscaling).mock.calls[1][0]?.aborted).toBe(true);
    expect(screen.getByText('Revision 9')).toBeInTheDocument();
  });

  it('ignores a poll started before a successful save', async () => {
    fakePollTimers();
    const initial = autoscaling();
    const stalePoll = deferred<CloudLabAutoscalingSnapshot>();
    vi.mocked(api.getCloudLabAutoscaling)
      .mockResolvedValueOnce(initial)
      .mockReturnValueOnce(stalePoll.promise);

    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );

    const project = await screen.findByLabelText('CloudLab project');
    fireEvent.change(project, { target: { value: 'SAVED-PROJECT' } });
    await act(async () => vi.advanceTimersByTimeAsync(10_000));
    expect(api.getCloudLabAutoscaling).toHaveBeenCalledTimes(2);

    save();
    expect(await screen.findByRole('status')).toHaveTextContent('settings saved');
    expect(project).toHaveValue('SAVED-PROJECT');
    expect(screen.getByText('Revision 4')).toBeInTheDocument();

    await act(async () => {
      stalePoll.resolve(initial);
      await stalePoll.promise;
    });

    expect(project).toHaveValue('SAVED-PROJECT');
    expect(screen.getByText('Revision 4')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('settings saved');
  });

  it('does not overwrite an edit when an older poll resolves in the same turn', async () => {
    fakePollTimers();
    const initial = autoscaling();
    const stalePoll = deferred<CloudLabAutoscalingSnapshot>();
    vi.mocked(api.getCloudLabAutoscaling)
      .mockResolvedValueOnce(initial)
      .mockReturnValueOnce(stalePoll.promise);

    await renderEditing(
      <CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />,
    );

    const project = await screen.findByLabelText('CloudLab project');
    await act(async () => vi.advanceTimersByTimeAsync(10_000));
    expect(api.getCloudLabAutoscaling).toHaveBeenCalledTimes(2);

    await act(async () => {
      fireEvent.change(project, { target: { value: 'UNSAVED-DRAFT' } });
      stalePoll.resolve(initial);
      await stalePoll.promise;
      await Promise.resolve();
    });

    expect(project).toHaveValue('UNSAVED-DRAFT');
  });

  it('reads neither the policy nor node availability while the page is hidden', async () => {
    fakePollTimers();
    setPageHidden(true);
    render(<CloudLabAutoscaling catalog={catalog} connections={connections} activeHost={null} />);
    await screen.findByLabelText('CloudLab project');

    await act(async () => vi.advanceTimersByTimeAsync(120_000));
    expect(api.getCloudLabAutoscaling).toHaveBeenCalledOnce();
    expect(api.getCloudLabPreferredNodes).toHaveBeenCalledOnce();

    // Shown again, each sends the one read that it owes, and goes on at its own pace.
    await act(async () => setPageHidden(false));
    expect(api.getCloudLabAutoscaling).toHaveBeenCalledTimes(2);
    expect(api.getCloudLabPreferredNodes).toHaveBeenCalledTimes(2);
    await act(async () => vi.advanceTimersByTimeAsync(60_000));
    expect(api.getCloudLabAutoscaling).toHaveBeenCalledTimes(8);
    expect(api.getCloudLabPreferredNodes).toHaveBeenCalledTimes(3);
  });
});

describe('Chameleon auto-scaling', () => {
  it('switches a pool with only released members to Chameleon leases', async () => {
    const emptied = autoscaling({ profile_reservations: [] });
    emptied.members = emptied.members.map((member) => ({ ...member, state: 'released' }));
    vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue(emptied);
    await renderEditing(
      <CloudLabAutoscaling
        catalog={chameleonCatalog}
        connections={chameleonConnections}
        activeHost={null}
      />,
    );

    chooseOption(await screen.findByLabelText('Provider'), 'Chameleon');

    expect(screen.queryByLabelText('Profile parameters (JSON object)')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('CloudLab project')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Preferred node types (top to bottom)')).toHaveValue(
      'compute_zen3\ncompute_icelake_r650',
    );
    expect(screen.getByLabelText('Image')).toHaveAttribute('placeholder', 'CC-Ubuntu24.04');
    chooseOption(screen.getByLabelText('Verified Chameleon account'), 'TACC lease account');
    fireEvent.change(screen.getByLabelText('Initial duration (hours)'), {
      target: { value: '12' },
    });
    fireEvent.change(screen.getByLabelText('Image'), { target: { value: 'CC-Ubuntu22.04' } });
    fireEvent.click(reviewButton());
    const review = screen.getByRole('dialog', { name: 'Review changes' });
    expect(review).toHaveTextContent(/ProviderCurrent valueCloudLabNew valueChameleon/);
    expect(review).toHaveTextContent('The old provider’s settings do not carry over.');
    expect(review).toHaveTextContent(
      /Verified accountCurrent valueFAST CloudLabNew valueTACC lease account/,
    );
    expect(review).toHaveTextContent(/ImageCurrent value\(empty\)New valueCC-Ubuntu22.04/);
    // CloudLab's own settings are not compared against a Chameleon pool.
    expect(review).not.toHaveTextContent('CloudLab project');
    applyChanges(review);

    await waitFor(() => expect(api.updateCloudLabAutoscaling).toHaveBeenCalledTimes(1));
    const { policy } = vi.mocked(api.updateCloudLabAutoscaling).mock.calls[0][0];
    expect(policy.provider_id).toBe('chameleon');
    expect(policy.connection_id).toBe('chameleon-account');
    expect(policy.configuration).toEqual({
      duration: 12,
      image: 'CC-Ubuntu22.04',
      node_types: ['compute_zen3', 'compute_icelake_r650'],
      host_key_source: 'registration',
    });
  });

  it('keeps the provider while the pool still has members', async () => {
    await renderEditing(
      <CloudLabAutoscaling
        catalog={chameleonCatalog}
        connections={chameleonConnections}
        activeHost={null}
      />,
    );

    expect(await screen.findByLabelText('Provider')).toBeDisabled();
    expect(
      screen.getByText(
        'Release every auto-scaled Host before the pool grows with another provider.',
      ),
    ).toBeInTheDocument();
  });

  it('shows a saved Chameleon policy without polling CloudLab inventory', async () => {
    const saved = autoscaling();
    saved.policy = {
      ...saved.policy,
      provider_id: 'chameleon',
      connection_id: 'chameleon-account',
      configuration: {
        duration: 48,
        node_types: ['compute_cascadelake'],
        host_key_source: 'registration',
      },
    };
    vi.mocked(api.getCloudLabAutoscaling).mockResolvedValue(saved);
    await renderEditing(
      <CloudLabAutoscaling
        catalog={chameleonCatalog}
        connections={chameleonConnections}
        activeHost={null}
      />,
    );

    expect(await screen.findByRole('region', { name: 'Chameleon lease' })).toBeInTheDocument();
    expect(screen.getByLabelText('Initial duration (hours)')).toHaveValue(48);
    expect(screen.getByRole('checkbox', { name: /Enable Chameleon auto-scaling/ })).toBeEnabled();
    expect(screen.getByRole('checkbox', { name: 'Request renewal automatically' })).toBeEnabled();
    expect(api.getCloudLabPreferredNodes).not.toHaveBeenCalled();
  });
});
