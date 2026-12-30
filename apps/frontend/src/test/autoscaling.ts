// The auto-scaling pool as the control plane sends it, for unit tests and browser specs.
import type { CloudLabAutoscalingMember, CloudLabAutoscalingSnapshot } from '@/lib/api/compute';

/** Auto-scaling that is on, holds no server, has nothing to do and was looked at just now. */
export function autoscalingPool(
  policy: Partial<CloudLabAutoscalingSnapshot['policy']> = {},
  runtime: Partial<CloudLabAutoscalingSnapshot['runtime']> = {},
): CloudLabAutoscalingSnapshot {
  return {
    policy: {
      revision: 1,
      enabled: true,
      provider_id: 'cloudlab',
      min_hosts: 2,
      max_hosts: 6,
      connection_id: null,
      configuration: {},
      deployment_profiles: [],
      sandbox_storage_path: null,
      renewal_policy: {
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
      },
      scale_up_sustain_seconds: 120,
      scale_down_idle_seconds: 3600,
      cooldown_seconds: 600,
      scale_down_enabled: true,
      ...policy,
    },
    runtime: {
      generation: 1,
      pressure_since: null,
      idle_since: null,
      cooldown_until: null,
      last_decision: { action: 'steady' },
      last_decision_at: null,
      blocker_code: null,
      blocker_message: null,
      updated_at: null,
      observed_at: new Date().toISOString(),
      queue_pressure: 0,
      slot_status: [],
      ...runtime,
    },
    members: [],
    profile_reservations: [],
    observed_at: new Date().toISOString(),
  };
}

/** A server that auto-scaling added. */
export function autoscalingMember(
  id: string,
  state: CloudLabAutoscalingMember['state'] = 'active',
): CloudLabAutoscalingMember {
  return {
    allocation_id: id,
    deployment_profile: 'profile-a',
    state,
    created_at: '2026-10-11T12:00:00Z',
    updated_at: '2026-10-11T12:00:00Z',
    host: null,
    slots_total: null,
    slots_desired: null,
    latest_operation_id: null,
    latest_operation_kind: null,
    latest_operation_state: null,
    latest_operation_message: null,
    latest_acquire_operation_id: null,
    latest_acquire_state: null,
    latest_acquire_message: null,
  };
}
