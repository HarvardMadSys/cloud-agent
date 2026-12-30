import Link from 'next/link';

import { Fact, Facts } from '@/components/ui/Facts';
import { Section } from '@/components/ui/Section';
import type { ComputeAllocation } from '@/lib/api/compute';

import { EMPTY_VALUE, LIST_LINK } from '../console';
import { Time } from '../shared';
import { neverCreated, Reasons, WARNING_TEXT } from './compute-ui';
import { addressOf, everyInterval } from './format';
import { leaseOutlook, tokenNeededAt } from './lease';
import { needsAttention } from './serverStatus';

/** What its account's missing token means for the server, and where to enter it. */
function TokenNeeded({ allocation }: { allocation: ComputeAllocation }) {
  const account = tokenNeededAt(allocation);
  if (!account) return null;
  return (
    <p className={`text-sm leading-6 ${WARNING_TEXT}`}>
      {leaseOutlook(allocation, null, Date.now()) === 'accountNeedsToken' &&
        'Its lease is not renewed until then. '}
      <Link href={account} className={LIST_LINK}>
        Open the account
      </Link>
    </p>
  );
}

/** Whether it waits for its agent. The page says itself why a creation stopped. */
function needsDeployment(allocation: ComputeAllocation): boolean {
  const { creation, management_mode: management } = allocation;
  if (management !== 'observe' || (creation && needsAttention(creation))) return false;
  return !allocation.nodes.some((node) => node.hosts.length);
}

/** The resource that a server runs on, as its provider reports it. */
export default function ComputeResourcePanel({
  allocation,
  source,
}: {
  allocation: ComputeAllocation;
  /** Its provider's name; without one, the provider's ID. */
  source?: string;
}) {
  return (
    <Section
      title="Resource"
      about={
        allocation.check_interval_seconds != null &&
        `Read from the provider about ${everyInterval(allocation.check_interval_seconds)}. A pending operation can delay it.`
      }
    >
      <Reasons reasons={allocation.blocked_reasons} />
      <TokenNeeded allocation={allocation} />
      {needsDeployment(allocation) && (
        <p className={`mt-3 ${WARNING_TEXT}`}>
          Agent not installed. Use Add server, then One I have, with this resource ID.
        </p>
      )}
      <Facts look="columns">
        <Fact label="Source">
          {allocation.provider_id === 'existing_ssh' ? 'SSH' : (source ?? allocation.provider_id)}
        </Fact>
        {allocation.expires_at && (
          <Fact label="Lease ends">
            <Time value={allocation.expires_at} />
          </Fact>
        )}
        <Fact label="Resource ID">
          {allocation.external_id ?? <span className={EMPTY_VALUE}>Pending acquisition</span>}
        </Fact>
        <Fact label="Status">{stateWords(allocation)}</Fact>
        {allocation.sandbox_storage_path && (
          <Fact label="Sandbox storage path">{allocation.sandbox_storage_path}</Fact>
        )}
        {allocation.nodes.map((node) => (
          <Fact key={node.id} label={allocation.nodes.length > 1 ? node.name : 'Address'}>
            {addressOf(node) ?? node.name}
            <span className="mt-0.5 block text-xs text-secondary">
              {node.hosts.join(', ') || 'Awaiting agent'}
            </span>
          </Fact>
        ))}
        <Fact label="Last observed">
          <Time value={allocation.observed_at} fallback="Not observed" />
        </Fact>
      </Facts>
    </Section>
  );
}

/** The resource's state as its provider reports it. */
function stateWords(allocation: ComputeAllocation): string {
  const { state } = allocation;
  if (state !== 'absent') return state.charAt(0).toUpperCase() + state.slice(1);
  return neverCreated(allocation) ? 'Not created' : 'Deregistered (machine still exists)';
}
