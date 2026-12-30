import { describe, expect, it } from 'vitest';

import type {
  CloudLabAutoscalingMember,
  CloudLabAutoscalingPolicy,
  CloudLabAutoscalingSnapshot,
  ComputeCatalog,
  ComputeConnection,
} from '@/lib/api/compute';
import { connectionFields, providerFields, renewalPolicy } from '@/test/compute';

import { connectionOptions } from './autoscaling-ui';
import {
  asDraft,
  autoscalingView,
  autoscalingWrite,
  deploymentProfileChoices,
  formatDecision,
  memberSlots,
  providerNodeTypeDefaults,
  renewalPolicyError,
  saveError,
  signature,
  storagePlaceholder,
  type Draft,
  type NodeTypeDefaults,
} from './autoscalingPolicy';

const DEFAULTS: NodeTypeDefaults = {
  cloudlab: ['r6615', 'c6620'],
  chameleon: ['compute_zen3'],
};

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
          default: ['r6615', 'c6620'],
        },
        {
          key: 'node_type_binding',
          label: 'Node type profile parameter',
          type: 'text',
          default: 'hardware_type',
        },
      ],
    },
    {
      ...providerFields,
      id: 'chameleon',
      label: 'Chameleon',
      modes: ['attach', 'provision'],
      capabilities: {},
      connection_fields: [],
      fields: [
        {
          key: 'node_types',
          label: 'Node types (top to bottom)',
          type: 'string_list',
          default: ['compute_zen3', 7],
        },
      ],
      provision_storage_path: '/opt/sandboxes',
    },
  ],
  deployment_profiles: [
    { id: 'profile-a', label: 'Host A' },
    { id: 'profile-b', label: 'Host B' },
  ],
};

function connection(over: Partial<ComputeConnection>): ComputeConnection {
  return {
    ...connectionFields,
    id: 'cloudlab-account',
    name: 'CloudLab account',
    provider_id: 'cloudlab',
    configuration: {},
    status: 'verified',
    masked_summary: 'CloudLab account configured',
    revision: 1,
    blocked_reasons: [],
    ...over,
  };
}

const ACCOUNT = connection({});
const SSH_KEY = connection({ id: 'ssh-key', name: 'Lab key', provider_id: 'existing_ssh' });
const connections = [ACCOUNT, SSH_KEY];

function policy(over: Partial<CloudLabAutoscalingPolicy> = {}): CloudLabAutoscalingPolicy {
  return {
    revision: 3,
    enabled: false,
    provider_id: 'cloudlab',
    min_hosts: 0,
    max_hosts: 0,
    connection_id: null,
    configuration: {},
    deployment_profiles: [],
    sandbox_storage_path: null,
    renewal_policy: renewalPolicy(),
    scale_up_sustain_seconds: 120,
    scale_down_idle_seconds: 3600,
    cooldown_seconds: 600,
    scale_down_enabled: false,
    ...over,
  };
}

function member(over: Partial<CloudLabAutoscalingMember> = {}): CloudLabAutoscalingMember {
  return {
    allocation_id: 'allocation-a',
    deployment_profile: 'profile-a',
    state: 'active',
    created_at: '2026-10-11T11:00:00Z',
    updated_at: '2026-10-11T12:01:00Z',
    host: 'host-a',
    slots_total: null,
    slots_desired: null,
    latest_operation_id: null,
    latest_operation_kind: null,
    latest_operation_state: null,
    latest_operation_message: null,
    latest_acquire_operation_id: null,
    latest_acquire_state: null,
    latest_acquire_message: null,
    ...over,
  };
}

type Runtime = CloudLabAutoscalingSnapshot['runtime'];

function snapshot(
  over: Partial<Omit<CloudLabAutoscalingSnapshot, 'runtime'>> & { runtime?: Partial<Runtime> } = {},
): CloudLabAutoscalingSnapshot {
  const { runtime, ...rest } = over;
  return {
    policy: policy(),
    members: [],
    observed_at: '2026-10-10T12:00:00Z',
    profile_reservations: [],
    ...rest,
    runtime: {
      generation: 1,
      pressure_since: null,
      idle_since: null,
      cooldown_until: null,
      last_decision: {},
      last_decision_at: null,
      blocker_code: null,
      blocker_message: null,
      updated_at: null,
      observed_at: null,
      queue_pressure: 0,
      slot_status: [],
      ...runtime,
    },
  };
}

describe('asDraft', () => {
  it('writes the saved bindings and node types as text', () => {
    const saved = policy({
      configuration: { bindings: { phystype: 'm510' }, node_types: ['c6620', 'r650'] },
    });

    expect(asDraft(saved, DEFAULTS)).toEqual({
      policy: saved,
      bindings: '{\n  "phystype": "m510"\n}',
      nodeTypes: 'c6620\nr650',
    });
  });

  it("falls back to no bindings and the provider's default node types", () => {
    expect(asDraft(policy(), DEFAULTS)).toMatchObject({
      bindings: '{}',
      nodeTypes: 'r6615\nc6620',
    });
    expect(asDraft(policy({ provider_id: 'chameleon' }), DEFAULTS).nodeTypes).toBe('compute_zen3');
  });

  it('keeps an explicitly empty node-type list', () => {
    expect(asDraft(policy({ configuration: { node_types: [] } }), DEFAULTS).nodeTypes).toBe('');
  });
});

describe('signature', () => {
  it('is equal for equal drafts and differs after any edit', () => {
    const draft = asDraft(policy(), DEFAULTS);

    expect(signature(draft)).toBe(signature(asDraft(policy(), DEFAULTS)));
    expect(signature({ ...draft, nodeTypes: 'r650' })).not.toBe(signature(draft));
    expect(signature({ ...draft, policy: { ...draft.policy, max_hosts: 1 } })).not.toBe(
      signature(draft),
    );
  });
});

describe('memberSlots', () => {
  it("prefers the runtime's slot status for the member over the member's own counts", () => {
    const status = snapshot({
      runtime: {
        slot_status: [
          {
            allocation_id: 'allocation-b',
            host: null,
            desired_slots: 1,
            applied_slots: 1,
            blocker_code: null,
          },
          {
            allocation_id: 'allocation-a',
            host: 'host-a',
            desired_slots: 6,
            applied_slots: 4,
            blocker_code: null,
          },
        ],
      },
    });

    expect(memberSlots(member({ slots_total: 2, slots_desired: 3 }), status)).toBe(
      '4 applied / 6 desired',
    );
  });

  it("falls back to the member's counts where the slot status has none", () => {
    const status = snapshot({
      runtime: {
        slot_status: [
          {
            allocation_id: 'allocation-a',
            host: 'host-a',
            desired_slots: null,
            applied_slots: 4,
            blocker_code: null,
          },
        ],
      },
    });

    expect(memberSlots(member({ slots_desired: 5 }), status)).toBe('4 applied / 5 desired');
    expect(memberSlots(member({ slots_total: 2, slots_desired: 3 }), snapshot())).toBe(
      '2 applied / 3 desired',
    );
  });

  it('shows whichever count is known, or that none is reported yet', () => {
    expect(memberSlots(member({ slots_total: 2 }), snapshot())).toBe('2 applied');
    expect(memberSlots(member({ slots_desired: 3 }), snapshot())).toBe('3 desired');
    expect(memberSlots(member({ slots_total: 0, slots_desired: 0 }), snapshot())).toBe(
      '0 applied / 0 desired',
    );
    expect(memberSlots(member(), snapshot())).toBe('Awaiting capacity report');
  });
});

describe('formatDecision', () => {
  it('joins the action and its reason, or its message when there is no reason', () => {
    expect(formatDecision({ action: 'hold', reason: 'cooldown', message: 'ignored' })).toBe(
      'hold · cooldown',
    );
    expect(formatDecision({ action: 'grow', message: 'queue pressure' })).toBe(
      'grow · queue pressure',
    );
  });

  it('shows the action or the detail alone', () => {
    expect(formatDecision({ action: 'hold' })).toBe('hold');
    expect(formatDecision({ reason: 'cooldown' })).toBe('cooldown');
    expect(formatDecision({ message: 'waiting' })).toBe('waiting');
  });

  it('ignores fields that are not text', () => {
    expect(formatDecision({ action: 3, reason: 4, message: 'waiting' })).toBe('waiting');
  });

  it('shows any other decision as JSON, and an empty one as none yet', () => {
    expect(formatDecision({ action: '', step: 2 })).toBe('{"action":"","step":2}');
    expect(formatDecision({})).toBe('No decision yet');
  });
});

describe('renewalPolicyError', () => {
  const ordering =
    'Lease timing must satisfy horizon > renewal lead > stop new sandboxes, with stop new turns no longer than stop new sandboxes.';

  it('accepts ordered timing, with stop new turns equal to stop new sandboxes', () => {
    expect(renewalPolicyError(renewalPolicy())).toBeNull();
    expect(
      renewalPolicyError(
        renewalPolicy({ stop_new_groups_before_seconds: 600, stop_claims_before_seconds: 600 }),
      ),
    ).toBeNull();
  });

  it('rejects each lead that is not below the one before it', () => {
    expect(
      renewalPolicyError(
        renewalPolicy({ extend_to_horizon_seconds: 3600, renew_before_seconds: 3600 }),
      ),
    ).toBe(ordering);
    expect(
      renewalPolicyError(
        renewalPolicy({ renew_before_seconds: 1800, stop_new_groups_before_seconds: 1800 }),
      ),
    ).toBe(ordering);
    expect(
      renewalPolicyError(
        renewalPolicy({ stop_new_groups_before_seconds: 300, stop_claims_before_seconds: 301 }),
      ),
    ).toBe(ordering);
  });

  it('requires a reason only when renewal is enabled', () => {
    expect(renewalPolicyError(renewalPolicy({ enabled: true, reason: '  ' }))).toBe(
      'Enter a reason before enabling automatic lease renewal.',
    );
    expect(renewalPolicyError(renewalPolicy({ enabled: true, reason: 'Keep it' }))).toBeNull();
    expect(renewalPolicyError(renewalPolicy({ enabled: false, reason: '' }))).toBeNull();
  });

  it('reports the timing before a missing reason', () => {
    expect(
      renewalPolicyError(
        renewalPolicy({ enabled: true, reason: '', extend_to_horizon_seconds: 0 }),
      ),
    ).toBe(ordering);
  });
});

describe('storagePlaceholder', () => {
  it("names the path a provider's new nodes prepare", () => {
    expect(storagePlaceholder(catalog, 'chameleon')).toBe(
      '/opt/sandboxes, prepared by each new node',
    );
  });

  it('is empty for a provider without one or one the catalog does not list', () => {
    expect(storagePlaceholder(catalog, 'cloudlab')).toBe('');
    expect(storagePlaceholder(catalog, 'elsewhere')).toBe('');
  });
});

describe('providerNodeTypeDefaults', () => {
  it("reads each provider's default node types from the catalog, keeping only names", () => {
    expect(providerNodeTypeDefaults(catalog)).toEqual({
      cloudlab: ['r6615', 'c6620'],
      chameleon: ['compute_zen3'],
    });
  });

  it('is empty for a provider the catalog does not list', () => {
    expect(providerNodeTypeDefaults({ ...catalog, providers: [] })).toEqual({
      cloudlab: [],
      chameleon: [],
    });
  });
});

describe('deploymentProfileChoices', () => {
  it("lists the catalog's profiles, then selected ones it no longer has", () => {
    expect(
      deploymentProfileChoices(catalog.deployment_profiles, ['profile-b', 'gone', 'profile-a']),
    ).toEqual([
      { id: 'profile-a', label: 'Host A' },
      { id: 'profile-b', label: 'Host B' },
      { id: 'gone', label: 'gone (not available)' },
    ]);
    expect(deploymentProfileChoices(catalog.deployment_profiles, [])).toEqual(
      catalog.deployment_profiles,
    );
  });
});

/** A disabled CloudLab policy with everything a pool of two Hosts needs. */
const READY_POLICY = policy({
  max_hosts: 2,
  connection_id: 'cloudlab-account',
  deployment_profiles: ['profile-a', 'profile-b'],
  configuration: {
    project: 'FAST25',
    bindings: { phystype: 'm510' },
    node_types: ['c6620'],
  },
});

const SSH_MISSING = 'Choose the SSH key new servers sign in with, in Settings → Servers.';

function view(over: Partial<Parameters<typeof autoscalingView>[0]> = {}) {
  const draft = over.draft ?? asDraft(READY_POLICY, DEFAULTS);
  const providerId = over.providerId ?? draft.policy.provider_id;
  return autoscalingView({
    snapshot: snapshot({ policy: READY_POLICY }),
    draft,
    providerId,
    providerLabel: providerId === 'chameleon' ? 'Chameleon' : 'CloudLab',
    catalog,
    connections,
    activeHost: null,
    nodeTypeDefaults: DEFAULTS,
    ...over,
  });
}

/** A draft of `policy` whose node types and bindings are the given text. */
function draftOf(edited: CloudLabAutoscalingPolicy, text: Partial<Draft> = {}): Draft {
  return { ...asDraft(edited, DEFAULTS), ...text };
}

describe('autoscalingView: configuration started', () => {
  const untouched = policy();

  it('is not started for an untouched draft', () => {
    expect(view({ draft: draftOf(untouched) }).configurationStarted).toBe(false);
  });

  it.each<[string, Draft]>([
    ['enabled', draftOf(policy({ enabled: true }))],
    ['a maximum', draftOf(policy({ max_hosts: 1 }))],
    ['an account', draftOf(policy({ connection_id: 'cloudlab-account' }))],
    ['a deployment profile', draftOf(policy({ deployment_profiles: ['profile-a'] }))],
    ['a configuration value', draftOf(policy({ configuration: { project: 'FAST25' } }))],
    ['a zero configuration value', draftOf(policy({ configuration: { duration: 0 } }))],
    ['edited node types', draftOf(untouched, { nodeTypes: 'c6620' })],
    ['bindings with a value', draftOf(untouched, { bindings: '{"phystype": "m510"}' })],
    ['bindings that are not JSON', draftOf(untouched, { bindings: 'phystype' })],
  ])('starts with %s', (_name, draft) => {
    expect(view({ draft }).configurationStarted).toBe(true);
  });

  it('ignores blank configuration values and the saved bindings key', () => {
    const blank = policy({
      configuration: { project: '', image: undefined, bindings: { phystype: 'm510' } },
    });

    expect(view({ draft: draftOf(blank, { bindings: '{}' }) }).configurationStarted).toBe(false);
  });

  it("compares node types with the draft provider's defaults", () => {
    const chameleon = policy({ provider_id: 'chameleon' });

    expect(view({ draft: draftOf(chameleon) }).configurationStarted).toBe(false);
    expect(
      view({ draft: draftOf(chameleon, { nodeTypes: DEFAULTS.cloudlab.join('\n') }) })
        .configurationStarted,
    ).toBe(true);
  });
});

describe('autoscalingView: pausing', () => {
  const enabled = { ...READY_POLICY, enabled: true };
  const saved = snapshot({ policy: enabled });

  it('pauses when the draft only turns a saved, enabled pool off', () => {
    expect(view({ snapshot: saved, draft: asDraft(READY_POLICY, DEFAULTS) }).isPausing).toBe(true);
  });

  it('compares node types with the provider defaults when the saved policy has none', () => {
    const withoutNodeTypes = {
      ...enabled,
      configuration: { ...enabled.configuration, node_types: undefined },
    };
    const draft = asDraft({ ...withoutNodeTypes, enabled: false }, DEFAULTS);

    expect(view({ snapshot: snapshot({ policy: withoutNodeTypes }), draft }).isPausing).toBe(true);
  });

  it.each<[string, CloudLabAutoscalingSnapshot, Draft]>([
    ['the saved pool is off', snapshot({ policy: READY_POLICY }), asDraft(READY_POLICY, DEFAULTS)],
    ['the draft stays on', saved, asDraft(enabled, DEFAULTS)],
    ['another field changes', saved, asDraft({ ...READY_POLICY, max_hosts: 1 }, DEFAULTS)],
    ['the node types change', saved, draftOf(READY_POLICY, { nodeTypes: 'r650' })],
    ['the bindings change', saved, draftOf(READY_POLICY, { bindings: '{}' })],
  ])('does not pause when %s', (_name, current, draft) => {
    expect(view({ snapshot: current, draft }).isPausing).toBe(false);
  });
});

describe('autoscalingView: blockers', () => {
  const ORDERING =
    'Lease timing must satisfy horizon > renewal lead > stop new sandboxes, with stop new turns no longer than stop new sandboxes.';

  it('blocks nothing for a complete draft', () => {
    expect(view()).toMatchObject({ renewalError: null, saveBlockers: [], enableBlockers: [] });
  });

  it('asks an untouched draft for a maximum, an account and the SSH key only before enabling', () => {
    const result = view({ draft: draftOf(policy()), connections: [], activeHost: 'host-a' });

    expect(result.saveBlockers).toEqual([]);
    expect(result.enableBlockers).toEqual([
      'Set Maximum hosts to at least 1.',
      'New sandboxes go to one server. Set New sandbox location to Any server before enabling auto-scaling.',
      'Select a verified CloudLab account connection.',
      SSH_MISSING,
    ]);
  });

  it('blocks saving a started configuration that is incomplete, in order', () => {
    const incomplete = {
      ...READY_POLICY,
      max_hosts: 3,
      connection_id: 'cloudlab-pending',
      deployment_profiles: ['profile-a', 'gone'],
    };
    const expected = [
      'Remove unavailable deployment profiles: gone.',
      'Select at least 3 available deployment profiles for 3 Hosts.',
      'Select a verified CloudLab account connection.',
      SSH_MISSING,
    ];
    const result = view({
      draft: asDraft(incomplete, DEFAULTS),
      connections: [connection({ id: 'cloudlab-pending', status: 'pending' })],
    });

    expect(result.saveBlockers).toEqual(expected);
    expect(result.enableBlockers).toEqual(expected);
  });

  it('names an account that needs its token again', () => {
    const accounts = [
      connection({ id: READY_POLICY.connection_id!, name: 'Main', status: 'needs_token' }),
    ];
    const result = view({ draft: asDraft(READY_POLICY, DEFAULTS), connections: accounts });
    expect(result.enableBlockers[0]).toBe(
      'Main needs its token again. Enter it in Cloud accounts.',
    );
    const [, option] = connectionOptions(accounts);
    expect(option).toMatchObject({ label: 'Main (token needed)', disabled: true });
  });

  it("names the provider and the SSH key's own problem", () => {
    const chameleon = {
      ...READY_POLICY,
      provider_id: 'chameleon' as const,
      connection_id: null,
      configuration: { node_types: ['compute_zen3'] },
    };
    const unverifiedKey = connection({ ...SSH_KEY, status: 'pending' });

    expect(
      view({ draft: asDraft(chameleon, DEFAULTS), connections: [unverifiedKey] }).saveBlockers,
    ).toEqual([
      'Select a verified Chameleon account connection.',
      'Check Lab key in Settings → Servers, under SSH keys.',
    ]);
  });

  it('orders renewal, then configuration, then enable-only blockers, and reports the timing error on its own', () => {
    const renewal = renewalPolicy({ extend_to_horizon_seconds: 0 });
    const unavailable = 'Remove unavailable deployment profiles: gone.';
    const result = view({
      draft: asDraft(
        {
          ...READY_POLICY,
          max_hosts: 0,
          deployment_profiles: ['profile-a', 'profile-b', 'gone'],
          renewal_policy: renewal,
        },
        DEFAULTS,
      ),
      activeHost: 'host-a',
    });

    expect(result.renewalError).toBe(ORDERING);
    expect(result.saveBlockers).toEqual([ORDERING, unavailable]);
    expect(result.enableBlockers).toEqual([
      ORDERING,
      unavailable,
      'Set Maximum hosts to at least 1.',
      'New sandboxes go to one server. Set New sandbox location to Any server before enabling auto-scaling.',
    ]);
  });

  it('lets a pause save past configuration blockers, but not past renewal ones', () => {
    const enabled = { ...READY_POLICY, enabled: true, connection_id: 'cloudlab-pending' };
    const paused = { ...enabled, enabled: false };
    const pending = [connection({ id: 'cloudlab-pending', status: 'pending' }), SSH_KEY];
    const result = view({
      snapshot: snapshot({ policy: enabled }),
      draft: asDraft(paused, DEFAULTS),
      connections: pending,
    });

    expect(result.isPausing).toBe(true);
    expect(result.saveBlockers).toEqual([]);
    expect(result.enableBlockers).toEqual(['Select a verified CloudLab account connection.']);

    const mistimed = {
      ...enabled,
      renewal_policy: renewalPolicy({ extend_to_horizon_seconds: 0 }),
    };
    expect(
      view({
        snapshot: snapshot({ policy: mistimed }),
        draft: asDraft({ ...mistimed, enabled: false }, DEFAULTS),
        connections: pending,
      }).saveBlockers,
    ).toEqual([ORDERING]);
  });
});

describe('autoscalingView: pool status', () => {
  it('counts members by state and adds up applied slots', () => {
    const result = view({
      snapshot: snapshot({
        members: [
          member({ state: 'active' }),
          member({ state: 'active' }),
          member({ state: 'provisioning' }),
          member({ state: 'retiring' }),
          member({ state: 'released' }),
          member({ state: 'blocked' }),
        ],
        runtime: {
          slot_status: [
            {
              allocation_id: 'a',
              host: 'host-a',
              desired_slots: 6,
              applied_slots: 6,
              blocker_code: null,
            },
            {
              allocation_id: 'b',
              host: 'host-b',
              desired_slots: 4,
              applied_slots: null,
              blocker_code: null,
            },
            {
              allocation_id: 'c',
              host: 'host-c',
              desired_slots: 4,
              applied_slots: 3,
              blocker_code: null,
            },
          ],
        },
      }),
    });

    expect(result.counts).toEqual({ ready: 2, provisioning: 1, retiring: 1 });
    expect(result.slots).toBe(9);
  });

  it('lists the pool blocker first, then each blocked slot update', () => {
    const slotStatus = [
      {
        allocation_id: 'a',
        host: 'host-a',
        desired_slots: 6,
        applied_slots: 4,
        blocker_code: null,
      },
      {
        allocation_id: 'b',
        host: 'host-b',
        desired_slots: 6,
        applied_slots: 4,
        blocker_code: 'busy',
      },
      { allocation_id: 'c', host: null, desired_slots: 6, applied_slots: 4, blocker_code: 'drain' },
    ];
    const slotReasons = [
      { code: 'busy', message: 'Slot update for host-b is blocked (busy).' },
      { code: 'drain', message: 'Slot update for c is blocked (drain).' },
    ];

    expect(
      view({ snapshot: snapshot({ runtime: { slot_status: slotStatus } }) }).blockedReasons,
    ).toEqual(slotReasons);
    expect(
      view({
        snapshot: snapshot({
          runtime: {
            slot_status: slotStatus,
            blocker_code: 'quota',
            blocker_message: 'The project is out of quota.',
          },
        }),
      }).blockedReasons,
    ).toEqual([{ code: 'quota', message: 'The project is out of quota.' }, ...slotReasons]);
  });

  it('says that a silent Host no longer counts', () => {
    const slotStatus = [
      {
        allocation_id: 'a',
        host: 'host-a',
        desired_slots: 6,
        applied_slots: 6,
        blocker_code: 'host_not_ready',
        readiness: 'silent' as const,
      },
    ];

    expect(
      view({ snapshot: snapshot({ runtime: { slot_status: slotStatus } }) }).blockedReasons,
    ).toEqual([
      {
        code: 'host_not_ready',
        message:
          'host-a stopped reporting and no longer counts as a working server, but it still takes a place under the maximum. Restart it. If its machine is gone, delete what is left at the provider, then choose Remove server on its page and tick that it is gone.',
      },
    ]);
  });

  it('names a pool blocker without a code, and ignores a code without a message', () => {
    expect(
      view({ snapshot: snapshot({ runtime: { blocker_message: 'Paused by an operator.' } }) })
        .blockedReasons,
    ).toEqual([{ code: 'autoscaling_blocked', message: 'Paused by an operator.' }]);
    expect(
      view({ snapshot: snapshot({ runtime: { blocker_code: 'quota' } }) }).blockedReasons,
    ).toEqual([]);
  });

  it('locks the provider while any member is not released', () => {
    expect(view({ snapshot: snapshot() }).providerLocked).toBe(false);
    expect(
      view({ snapshot: snapshot({ members: [member({ state: 'released' })] }) }).providerLocked,
    ).toBe(false);
    expect(
      view({
        snapshot: snapshot({
          members: [member({ state: 'released' }), member({ state: 'blocked' })],
        }),
      }).providerLocked,
    ).toBe(true);
  });
});

describe('autoscalingView: form values', () => {
  it("returns the one SSH key and the maximum's profile count", () => {
    expect(view()).toMatchObject({ ssh: SSH_KEY, requiredProfiles: 2 });
    expect(view({ connections: [ACCOUNT] }).ssh).toBeUndefined();
  });

  it("uses the policy's node-type parameter, else the catalog's, else phystype", () => {
    const own = { ...READY_POLICY, configuration: { node_type_binding: 'node_type' } };

    expect(view({ draft: asDraft(own, DEFAULTS) }).nodeTypeBinding).toBe('node_type');
    expect(view().nodeTypeBinding).toBe('hardware_type');
    expect(view({ catalog: { ...catalog, providers: [] } }).nodeTypeBinding).toBe('phystype');
  });
});

describe('saveError', () => {
  const blockers = ['First save blocker', 'Second save blocker'];
  const enable = ['First enable blocker', 'Second enable blocker'];

  it('checks the host range first', () => {
    expect(saveError(policy({ min_hosts: 2, max_hosts: 1 }), blockers, enable)).toBe(
      'Minimum hosts cannot be greater than maximum hosts.',
    );
  });

  it('then refuses with the first save blocker', () => {
    expect(saveError(policy({ enabled: true }), blockers, enable)).toBe('First save blocker');
  });

  it('then refuses an enabled pool with the first enable blocker', () => {
    expect(saveError(policy({ enabled: true }), [], enable)).toBe('First enable blocker');
    expect(saveError(policy({ enabled: false }), [], enable)).toBeNull();
  });

  it('lets a save through with nothing in the way', () => {
    expect(saveError(policy({ min_hosts: 1, max_hosts: 1, enabled: true }), [], [])).toBeNull();
  });
});

describe('autoscalingWrite', () => {
  const base = {
    nodeTypesDraft: 'c6620\nr650',
    bindingsDraft: '{"phystype": "m510"}',
    providerId: 'cloudlab' as const,
    configurationStarted: true,
    isPausing: false,
    nodeTypeBinding: 'phystype',
  };

  it('sends a pause as the policy stands, without its revision', () => {
    const paused = policy({
      revision: 7,
      sandbox_storage_path: '  /mnt/pool  ',
      configuration: { project: '', node_types: ['c6620'] },
    });
    const { revision: _revision, ...expected } = paused;

    expect(autoscalingWrite({ ...base, policy: paused, isPausing: true })).toEqual({
      expected_revision: 7,
      policy: expected,
    });
  });

  it('sends no configuration before one is started, and cleans the rest of the policy', () => {
    const write = autoscalingWrite({
      ...base,
      configurationStarted: false,
      policy: policy({
        sandbox_storage_path: '  /mnt/pool  ',
        configuration: { project: 'FAST25' },
      }),
    });

    expect(write.expected_revision).toBe(3);
    expect(write.policy).not.toHaveProperty('revision');
    expect(write.policy.configuration).toEqual({});
    expect(write.policy.sandbox_storage_path).toBe('/mnt/pool');
  });

  it('sends a blank storage path as none', () => {
    expect(
      autoscalingWrite({ ...base, policy: policy({ sandbox_storage_path: '   ' }) }).policy
        .sandbox_storage_path,
    ).toBeNull();
    expect(
      autoscalingWrite({ ...base, policy: policy({ sandbox_storage_path: null }) }).policy
        .sandbox_storage_path,
    ).toBeNull();
  });

  it('drops blank optional CloudLab fields and adds node types, host keys and bindings', () => {
    const write = autoscalingWrite({
      ...base,
      nodeTypesDraft: 'c6620, r650\n\nc6620',
      nodeTypeBinding: 'hardware_type',
      policy: policy({
        configuration: {
          project: '',
          group: 'research',
          profile_project: '',
          profile_name: 'cloud-agent',
          ssh_username: '',
          image: '',
          duration: 8,
        },
      }),
    });

    expect(write.policy.configuration).toEqual({
      group: 'research',
      profile_name: 'cloud-agent',
      image: '',
      duration: 8,
      node_types: ['c6620', 'r650'],
      host_key_source: 'registration',
      bindings: { phystype: 'm510' },
      node_type_binding: 'hardware_type',
    });
  });

  it('drops blank optional Chameleon fields and adds no bindings', () => {
    const write = autoscalingWrite({
      ...base,
      providerId: 'chameleon',
      nodeTypesDraft: 'compute_zen3',
      bindingsDraft: 'not json',
      policy: policy({
        provider_id: 'chameleon',
        configuration: {
          image: '',
          flavor: 'baremetal',
          network: 'sharednet1',
          public_network: '',
          ssh_username: '',
          project: '',
        },
      }),
    });

    expect(write.policy.configuration).toEqual({
      flavor: 'baremetal',
      network: 'sharednet1',
      project: '',
      node_types: ['compute_zen3'],
      host_key_source: 'registration',
    });
  });

  it('refuses CloudLab bindings that are not a JSON object, even with no configuration', () => {
    expect(() =>
      autoscalingWrite({
        ...base,
        configurationStarted: false,
        bindingsDraft: '[]',
        policy: policy(),
      }),
    ).toThrow('Profile parameters must be a JSON object.');
    expect(() => autoscalingWrite({ ...base, bindingsDraft: '{', policy: policy() })).toThrow(
      SyntaxError,
    );
  });
});
