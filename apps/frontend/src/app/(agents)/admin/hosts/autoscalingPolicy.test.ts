import { describe, expect, it } from 'vitest';

import type {
  CloudLabAutoscalingMember,
  CloudLabAutoscalingPolicy,
  CloudLabAutoscalingSnapshot,
  ComputeCatalog,
} from '@/lib/api/compute';
import { renewalPolicy } from '@/test/compute';

import {
  asDraft,
  formatDecision,
  memberSlots,
  renewalPolicyError,
  signature,
  storagePlaceholder,
  type NodeTypeDefaults,
} from './autoscalingPolicy';

const DEFAULTS: NodeTypeDefaults = {
  cloudlab: ['r6615', 'c6620'],
  chameleon: ['compute_zen3'],
};

const catalog: ComputeCatalog = {
  secret_store_configured: true,
  ssh_connection_id: 'ssh-key',
  providers: [
    {
      id: 'cloudlab',
      label: 'CloudLab',
      modes: ['provision'],
      capabilities: {},
      connection_fields: [],
      fields: [],
    },
    {
      id: 'chameleon',
      label: 'Chameleon',
      modes: ['attach', 'provision'],
      capabilities: {},
      connection_fields: [],
      fields: [],
      provision_storage_path: '/opt/sandboxes',
    },
  ],
  deployment_profiles: [
    { id: 'profile-a', label: 'Host A' },
    { id: 'profile-b', label: 'Host B' },
  ],
};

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
    slot_policy: {
      formula_version: 1,
      cpu_reservation_fraction: 0.75,
      cpu_per_slot: 2,
      memory_reserve_gib: 8,
      memory_per_slot_gib: 4,
      min_slots: 2,
      max_slots: 128,
    },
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
    'Lease timing must satisfy horizon > renewal lead > stop new sandboxes ≥ stop new turns.';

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
