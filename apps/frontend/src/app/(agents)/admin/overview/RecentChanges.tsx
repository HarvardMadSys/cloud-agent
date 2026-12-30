'use client';

import Link from 'next/link';

import { Bone } from '@/components/ui/Bone';
import { EmptyState } from '@/components/ui/EmptyState';
import type { AdminAuditLogEntry } from '@/lib/api/admin';
import type { AdminOverview } from '@/lib/api/adminOverview';

import { auditOutcome, describeActor } from '../audit/describe';
import { ComingName } from '../audit/ComingName';
import { isAboutConnection, waitsForName } from '../audit/recordNames';
import { timeTitle } from '../shared';
import type { PartRead } from '../useAdminRead';
import { OverviewPart } from './OverviewPart';
import { AUDIT_HREF, auditEventHref, dayTime } from './present';
import { recentChange, type ChangeNames } from './recentChange';

const ROW =
  'flex min-h-[3.8125rem] items-center justify-between gap-6 border-b border-border/60 py-2 text-sm leading-5';
const TONE = { alert: 'font-medium text-status-error', quiet: '' };

/** How many the server sends. */
const ROWS = 6;

/** The newest changes by people to access, settings and servers: its `SENSITIVE_ACTIONS`. */
export function RecentChanges({
  read,
  names,
  userId,
}: {
  read: PartRead<AdminOverview>;
  names: ChangeNames;
  userId: string | null;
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
              <Change key={entry.id} entry={entry} names={names} userId={userId} />
            ))}
          </ul>
        )
      }
    </OverviewPart>
  );
}

/** An account by its name alone, with its ID under the pointer. The Audit log shows both. */
function actorOf(entry: AdminAuditLogEntry, userId: string | null) {
  const actor = describeActor(entry, userId);
  const own = entry.actor_label;
  return own && actor.label.startsWith(`${own} (`) && !entry.actor_deleted && !entry.actor_erased
    ? { ...actor, label: own }
    : actor;
}

function Change({
  entry,
  names,
  userId,
}: {
  entry: AdminAuditLogEntry;
  names: ChangeNames;
  userId: string | null;
}) {
  const { text, detail } = recentChange(entry, names);
  const waits = waitsForName(entry, names.records);
  const actor = actorOf(entry, userId);
  const outcome = auditOutcome(entry);
  return (
    <li className={ROW}>
      <div className="min-w-0">
        <Link
          href={auditEventHref(entry)}
          prefetch={false}
          className="ui-focus-ring line-clamp-2 break-words rounded-sm text-foreground hover:underline"
        >
          {(outcome === 'refused' || outcome === 'failed') && (
            <span className="mr-1.5 font-medium text-status-error">
              {outcome === 'refused' ? 'Refused' : 'Failed'}
            </span>
          )}
          {waits && isAboutConnection(entry) ? (
            <ComingName className="w-40">{text}</ComingName>
          ) : (
            text
          )}
        </Link>
        {detail && (
          <p
            title={waits ? undefined : detail}
            className="mt-0.5 truncate text-xs leading-4 text-muted"
          >
            {waits ? <ComingName className="w-24">{detail}</ComingName> : detail}
          </p>
        )}
      </div>
      <div className="max-w-[45%] shrink-0 text-right text-xs leading-5 text-muted">
        <p title={actor.title} className={`truncate ${actor.tone ? TONE[actor.tone] : ''}`}>
          {actor.label}
        </p>
        <time dateTime={entry.created_at} title={timeTitle(entry.created_at)} className="block">
          {dayTime(Date.parse(entry.created_at))}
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
