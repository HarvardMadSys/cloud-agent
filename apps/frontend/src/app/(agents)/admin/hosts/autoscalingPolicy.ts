// The auto-scaling form's policy rules, apart from its state and markup in
// CloudLabAutoscaling.tsx: the draft the form edits and how pool status and
// renewal timing read.

import type {
  CloudLabAutoscalingMember,
  CloudLabAutoscalingPolicy,
  CloudLabAutoscalingSnapshot,
  ComputeCatalog,
  RenewalPolicy,
} from '@/lib/api/compute';

import type { AutoscalingProviderId } from './autoscaling-ui';

/** The policy as the form edits it, with node types and bindings as text. */
export interface Draft {
  policy: CloudLabAutoscalingPolicy;
  bindings: string;
  nodeTypes: string;
}

export type NodeTypeDefaults = Record<AutoscalingProviderId, string[]>;

export function asDraft(policy: CloudLabAutoscalingPolicy, defaults: NodeTypeDefaults): Draft {
  return {
    policy,
    bindings: JSON.stringify(policy.configuration.bindings ?? {}, null, 2),
    nodeTypes: (policy.configuration.node_types ?? defaults[policy.provider_id]).join('\n'),
  };
}

export function signature(draft: Draft): string {
  return JSON.stringify(draft);
}

export function memberSlots(
  member: CloudLabAutoscalingMember,
  snapshot: CloudLabAutoscalingSnapshot,
): string {
  const status = snapshot.runtime.slot_status.find(
    (candidate) => candidate.allocation_id === member.allocation_id,
  );
  const applied = status?.applied_slots ?? member.slots_total;
  const desired = status?.desired_slots ?? member.slots_desired;
  if (applied != null && desired != null) {
    return `${applied} applied / ${desired} desired`;
  }
  if (applied != null) return `${applied} applied`;
  if (desired != null) return `${desired} desired`;
  return 'Awaiting capacity report';
}

export function formatDecision(decision: Record<string, unknown>): string {
  const action = typeof decision.action === 'string' ? decision.action : '';
  const detail =
    typeof decision.reason === 'string'
      ? decision.reason
      : typeof decision.message === 'string'
        ? decision.message
        : '';
  if (action && detail) return `${action} · ${detail}`;
  if (action || detail) return action || detail;
  return Object.keys(decision).length ? JSON.stringify(decision) : 'No decision yet';
}

export function renewalPolicyError(policy: RenewalPolicy): string | null {
  if (
    !(
      policy.extend_to_horizon_seconds > policy.renew_before_seconds &&
      policy.renew_before_seconds > policy.stop_new_groups_before_seconds &&
      policy.stop_new_groups_before_seconds >= policy.stop_claims_before_seconds
    )
  ) {
    return 'Lease timing must satisfy horizon > renewal lead > stop new sandboxes ≥ stop new turns.';
  }
  if (policy.enabled && !policy.reason.trim()) {
    return 'Enter a reason before enabling automatic lease renewal.';
  }
  return null;
}

/** What an empty sandbox storage path means for a pool of this provider. */
export function storagePlaceholder(catalog: ComputeCatalog, providerId: string): string {
  const prepared = catalog.providers.find((item) => item.id === providerId)?.provision_storage_path;
  return prepared ? `${prepared}, prepared by each new node` : '';
}
