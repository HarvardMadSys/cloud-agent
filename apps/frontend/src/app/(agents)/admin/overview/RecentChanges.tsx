'use client';

import Link from 'next/link';

import { clockTime, timeTitle } from '@/components/features/admin/dates';
import { Bone } from '@/components/ui/Bone';
import { EmptyState } from '@/components/ui/EmptyState';
import type { AdminAuditLogEntry } from '@/lib/api/admin';
import type { AdminOverview } from '@/lib/api/adminOverview';

import { ActorInWords } from '../audit/ActorInWords';
import { ComingName } from '../audit/ComingName';
import { auditOutcome } from '../audit/describe';
import { isNamedByIt, waitsForName, waitsInWords } from '../audit/entryNames';
import type { PartRead } from '../useAdminRead';
import { OverviewPart } from './OverviewPart';
import { AUDIT_HREF, auditEventHref } from './present';
import { recentChange, type ChangeNames } from './recentChange';

const ROW =
  'flex min-h-[3.8125rem] items-center justify-between gap-6 border-b border-border/60 py-2 text-sm leading-5';

/** How many the server sends. */
const ROWS = 6;

/** The newest changes by people to access, settings and servers: its `SENSITIVE_ACTIONS`. */
export function RecentChanges({
  read,
  names,
}: {
  read: PartRead<AdminOverview>;
  names: ChangeNames;
}) {
  return (
    <OverviewPart
      title="Recent changes"
      about={
        <p>
          What people changed in who may use this service (accounts, roles, teams, sign-up domains,
          admin tokens), in the settings, and in what is rented (cloud accounts and SSH keys,
          leases, servers added or removed). Daily work, such as pausing a server or stopping a
          sandbox, is only in the Audit log.
        </p>
      }
      href={AUDIT_HREF}
      page="All changes"
      read={read}
      loading={<Outline />}
    >
      {({ sensitive_events: changes }) =>
        changes.length === 0 ? (
          <EmptyState className="py-2.5 text-sm leading-5">None of these changes yet</EmptyState>
        ) : (
          <ul>
            {changes.map((entry) => (
              <Change key={entry.id} entry={entry} names={names} />
            ))}
          </ul>
        )
      }
    </OverviewPart>
  );
}

function Change({ entry, names }: { entry: AdminAuditLogEntry; names: ChangeNames }) {
  const { text, detail } = recentChange(entry, names);
  const waits = waitsForName(entry, names.records);
  /** One line, as its outline is. */
  const oneLine = isNamedByIt(entry);
  const outcome = auditOutcome(entry);
  return (
    <li className={ROW}>
      <div className="min-w-0">
        <Link
          href={auditEventHref(entry)}
          prefetch={false}
          title={oneLine && !waits ? text : undefined}
          className={`ui-focus-ring rounded-sm text-foreground hover:underline ${oneLine ? 'block truncate' : 'line-clamp-2 break-words'}`}
        >
          {(outcome === 'refused' || outcome === 'failed') && (
            <span className="mr-1.5 font-medium text-status-error">
              {outcome === 'refused' ? 'Refused' : 'Failed'}
            </span>
          )}
          <ComingName
            coming={waitsInWords(text, entry, names.records)}
            className="w-40"
            keepsLines={!oneLine}
          >
            {text}
          </ComingName>
        </Link>
        {detail && (
          <p
            title={waits ? undefined : detail}
            className="mt-0.5 truncate text-xs leading-4 text-muted"
          >
            <ComingName coming={waits} className="w-24">
              {detail}
            </ComingName>
          </p>
        )}
      </div>
      <div className="max-w-[45%] shrink-0 text-right text-xs leading-5 text-muted">
        <ActorInWords by={entry} room="w-24 sm:w-28" className="block truncate" />
        <time dateTime={entry.created_at} title={timeTitle(entry.created_at)} className="block">
          {clockTime(entry.created_at)}
        </time>
      </div>
    </li>
  );
}

function Outline() {
  return (
    <div>
      {Array.from({ length: ROWS }, (_, row) => (
        <div key={row} className={ROW}>
          <Bone className="h-2.5 w-40" />
          <Bone className="h-2.5 w-20" />
        </div>
      ))}
    </div>
  );
}
