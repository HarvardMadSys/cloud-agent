import { describe, expect, it } from 'vitest';

import type { ComputeCatalog, ComputeConnection } from '@/lib/api/compute';
import { renewalPolicy } from '@/test/compute';

import type { Draft } from './autoscalingPolicy';
import { autoscalingReviewRows } from './autoscalingReview';

const catalog = {
  providers: [
    { id: 'cloudlab', label: 'CloudLab', fields: [] },
    { id: 'chameleon', label: 'Chameleon', fields: [] },
  ],
  deployment_profiles: [{ id: 'profile-a', label: 'Host A' }],
} as unknown as ComputeCatalog;
const connections = [{ id: 'account', name: 'Lab account' }] as ComputeConnection[];
const names = { catalog, connections };

function draft(over: Partial<Draft['policy']> = {}, text: Partial<Draft> = {}): Draft {
  return {
    policy: {
      revision: 1,
      enabled: false,
      provider_id: 'cloudlab',
      min_hosts: 0,
      max_hosts: 1,
      connection_id: 'account',
      configuration: { project: 'FAST25' },
      deployment_profiles: ['profile-a'],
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
    },
    bindings: '{}',
    nodeTypes: 'r650\nc6620',
    ...text,
  };
}

const shown = (rows: ReturnType<typeof autoscalingReviewRows>) =>
  rows.map(({ label, current, next }) => [label, current, next]);

describe('the auto-scaling review', () => {
  it('names each change as the form does, in minutes and in words', () => {
    const saved = draft();
    const next = draft(
      {
        enabled: true,
        renewal_policy: renewalPolicy({ renew_before_seconds: 7200 }),
        sandbox_storage_path: '/mnt/agent',
      },
      { nodeTypes: 'c6620, r650', bindings: '{\n  "phystype": "m510"\n}' },
    );

    expect(shown(autoscalingReviewRows(saved, next, names))).toEqual([
      ['Auto-scaling', 'Off', 'On'],
      ['Sandbox storage path', '(empty)', '/mnt/agent'],
      ['Preferred node types (top to bottom)', 'r650, c6620', 'c6620, r650'],
      ['Profile parameters (JSON object)', '{}', '{"phystype":"m510"}'],
      ['Request before expiry (minutes)', '60', '120'],
    ]);
  });

  it('has nothing to review for a draft that only reformats what is saved', () => {
    const saved = draft({}, { bindings: '{"a":1}' });
    expect(autoscalingReviewRows(saved, draft({}, { bindings: '{ "a": 1 }' }), names)).toEqual([]);
    expect(autoscalingReviewRows(null, draft(), names)).toEqual([]);
  });

  it("names a new provider's account and leaves the old provider's settings out", () => {
    const rows = autoscalingReviewRows(
      draft(),
      draft({ provider_id: 'chameleon', connection_id: null, configuration: { image: 'CC' } }),
      names,
    );

    expect(shown(rows)).toEqual([
      ['Provider', 'CloudLab', 'Chameleon'],
      ['Verified account', 'Lab account', '(empty)'],
      ['Image', '(empty)', 'CC'],
    ]);
    expect(rows[0].note).toBe(
      'The pool grows with the new provider. The old provider’s settings do not carry over.',
    );
  });
});
