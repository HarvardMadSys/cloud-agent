'use client';

import Link from 'next/link';
import { useMemo } from 'react';

import { idOf } from '@/components/features/admin/values/words';
import { Section } from '@/components/ui/Section';
import type { ComputeAllocation } from '@/lib/api/compute';

import { HEAD_LINK } from '../../console';
import { Outlined } from '../../outlines';
import { AT_RULE, Rows, SubjectOutline, useReveal } from '../../settings/SubjectGroups';
import { subjectHref } from '../../settings/subjects';
import { SAVING_THE_LEASE } from './leaseRules';
import { isAutoscaled } from './serverSettings';
import { SettingsUnread } from './SettingsTab';
import { useServerValues } from './ServerValues';

const RENEWAL = 'Renewal';
const REPLACEMENT = 'Replacement';

/** The provider does nothing for an account in either state. */
const ACCOUNT_UNUSABLE = new Set(['credential_rejected', 'credential_address_changed']);

/**
 * Whether a node type is all that `Replace server` waits for. The control plane offers it for a
 * server that it could release and that registers its own SSH host key.
 */
const lacksTypes = (allocation: ComputeAllocation) =>
  !allocation.policy.node_types.length &&
  allocation.allowed_actions.includes('retire') &&
  allocation.ssh_host_key_policy === 'registration' &&
  allocation.desired_state === 'present' &&
  allocation.nodes.flatMap(({ hosts }) => hosts).length === 1 &&
  !allocation.blocked_reasons.some(({ code }) => ACCOUNT_UNUSABLE.has(code)) &&
  !isAutoscaled(allocation);

/** How the lease is renewed, and when the server moves to another node. */
export function LeaseSettings({
  shown,
  allocation,
  address,
}: {
  shown: boolean;
  allocation: ComputeAllocation;
  /** The Lease tab's own address. */
  address: string;
}) {
  const values = useServerValues();
  const { lease, editor } = values;
  const places = useMemo(() => ({ groups: lease, advanced: [] }), [lease]);
  useReveal(places, { wanted: shown ? values.wanted : null, found: values.found }, values.folds);
  const applying = new Set(editor.fields.map(idOf));
  const unread = !values.loading && !values.failed && !lease.length;
  return (
    <>
      <SettingsUnread values={values} />
      {unread ? (
        <p className="text-sm text-secondary">Could not read how this lease is renewed.</p>
      ) : null}
      <Outlined
        name="admin:server-lease"
        loading={values.loading}
        label="Loading settings…"
        outline={<SubjectOutline />}
      >
        <div className="flex flex-col gap-9">
          {lease.map(({ title, fields }) => (
            <Section
              key={title}
              title={title}
              about={title === RENEWAL && SAVING_THE_LEASE}
              actions={
                title === RENEWAL && isAutoscaled(allocation) ? (
                  <Link href={subjectHref('auto-scaling')} className={HEAD_LINK}>
                    Change in Auto-scaling
                  </Link>
                ) : null
              }
            >
              <div className={AT_RULE}>
                <Rows
                  settings={values}
                  fields={fields.filter((field) => applying.has(idOf(field)))}
                  address={address}
                />
              </div>
              {title === REPLACEMENT && lacksTypes(allocation) ? (
                <p className="mt-3 text-sm text-secondary">
                  To replace this server by hand, enter one node type or more.
                </p>
              ) : null}
            </Section>
          ))}
        </div>
      </Outlined>
    </>
  );
}
