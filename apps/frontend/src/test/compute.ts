import type { RenewalPolicy } from '@/lib/api/compute';

/** A renewal policy as the control plane sends it: its defaults, with renewal off. */
export function renewalPolicy(overrides: Partial<RenewalPolicy> = {}): RenewalPolicy {
  return {
    enabled: false,
    renew_before_seconds: 3600,
    extend_to_horizon_seconds: 14400,
    stop_new_groups_before_seconds: 1800,
    stop_claims_before_seconds: 300,
    move_out_before_seconds: 7200,
    reason: '',
    rotation_enabled: false,
    max_node_age_seconds: 604800,
    node_types: [],
    node_type_binding: 'phystype',
    ...overrides,
  };
}
