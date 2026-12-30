import type { RetirementImpact } from '@/lib/api/compute';

/**
 * What a release waits for, and what it first reads itself, by the server's code. Null for what the
 * dialog's facts say: the sandboxes, the turns, and that new sandboxes start there.
 */
export const WAITS: Record<RetirementImpact['blocked_reasons'][number]['code'], string | null> = {
  unmanaged_scope: 'Not everything of this server is managed here.',
  placement_pinned: null,
  deployment_drain_active: 'A deployment is updating it.',
  retained_groups_present: null,
  workspace_operations_present: 'A file operation in one of its sandboxes has not ended.',
  active_attempts_present: null,
  forks_present: 'A Fork from one of its sandboxes has not ended.',
  inventory_unverified: 'The release first searches it for sandboxes that are not listed here.',
  observation_stale: 'Its state was not read in the last 5 minutes. The release reads it first.',
  host_observation_stale:
    'One of its hosts has not reported in the last 90 seconds. The release checks the host itself.',
};

export function releaseWaits({ blocked_reasons: reasons }: RetirementImpact): string[] {
  return reasons.flatMap(({ code }) => {
    // A newer server can send a code that this page does not know.
    const words: string | null | undefined = WAITS[code];
    return words === undefined
      ? `The release also waits for something this page cannot name. The server calls it ${code}.`
      : (words ?? []);
  });
}
