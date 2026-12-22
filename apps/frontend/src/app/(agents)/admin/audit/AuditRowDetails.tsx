// What opens under an Audit log row: the record itself. The dotted action, who
// acted (an account by its name, with its full id in its card) and from where,
// what was acted on with links to their whole history,
// and the details: a change as its fields before and after, with the raw JSON
// one click away, or the JSON itself when the row recorded no change.

import Link from 'next/link';

import type { AdminAuditLogEntry, HostSettingDefinition } from '@/lib/api/admin';

import { AccountName } from '../accountNames';
import { TimeWithUtc } from '../shared';
import { AuditActor, TokenOwner } from './AuditActor';
import { auditChanges, changeField, changeValue, type AuditChange } from './changes';
import { describeActor } from './describe';
import { actorHistory, NO_FILTERS, queryFromAuditFilters, type AuditFilters } from './filters';

const VALUE = 'text-gray-700 dark:text-gray-300';
const CODE = `font-mono ${VALUE}`;
const PRE =
  'overflow-x-auto rounded-md bg-gray-50 px-3 py-2 font-mono text-[12px] text-gray-700 dark:bg-white/5 dark:text-gray-300';

/** Actors the list shows without Include automation. */
const PEOPLE = new Set(['admin', 'named_token', 'break_glass']);
/** Actors that are an account, named as every admin page names one. */
const ACCOUNTS = new Set(['admin', 'user']);

function historyOf(filters: Partial<AuditFilters>): string {
  return `/admin/audit?${queryFromAuditFilters({ ...NO_FILTERS, ...filters })}`;
}

/**
 * The "By" line: the account, or the raw actor; a named admin token's name and
 * its owner, named as every admin page names an account; and a warning that no
 * person is attached to the shared recovery token.
 */
function ActorDetail({ entry }: { entry: AdminAuditLogEntry }) {
  const actor = describeActor(entry, null);
  return (
    <dd className={VALUE}>
      {ACCOUNTS.has(entry.actor_type) && entry.actor_account_id ? (
        <AuditActor actor={entry} currentUserId={null} />
      ) : (
        <span className="font-mono">{entry.actor_id}</span>
      )}
      {actor.owner && (
        <>
          {' · '}
          {actor.label} · owned by <TokenOwner actor={entry} currentUserId={null} />
        </>
      )}
      {entry.actor_id && (
        <>
          {' · '}
          <Link
            href={actorHistory(entry.actor_id, PEOPLE.has(entry.actor_type))}
            className="underline"
          >
            Show only this actor
          </Link>
        </>
      )}
      {actor.warning && (
        <span className="mt-1 block font-medium text-red-700 dark:text-red-300">
          {actor.label}. No person is attached to this action: anyone holding the deployment&apos;s
          ADMIN_TOKEN could have made it.
        </span>
      )}
    </dd>
  );
}

export function AuditRowDetails({
  entry,
  definitions,
}: {
  entry: AdminAuditLogEntry;
  definitions: HostSettingDefinition[];
}) {
  const subject = entry.target_user_id;
  const changes = auditChanges(entry.details);
  return (
    <dl className="grid grid-cols-[5rem_minmax(0,1fr)] gap-x-3 gap-y-1 px-4 pb-4 text-xs text-gray-500 sm:grid-cols-[8rem_minmax(0,1fr)] sm:gap-x-4 sm:px-5 dark:text-gray-400">
      <dt>Action</dt>
      <dd className={CODE}>{entry.action}</dd>
      <dt>When</dt>
      <dd className={VALUE}>
        <TimeWithUtc value={entry.created_at} />
      </dd>
      <dt>By</dt>
      <ActorDetail entry={entry} />
      <dt>From</dt>
      <dd className={CODE}>{entry.admin_ip}</dd>
      {subject && (
        <>
          <dt>User</dt>
          <dd className={VALUE}>
            <AccountName
              id={subject}
              recorded={entry.subject_label}
              deleted={entry.subject_deleted}
              erased={entry.subject_erased}
            />
            {' · '}
            <Link href={historyOf({ user: subject })} className="underline">
              Show only this account
            </Link>
          </dd>
        </>
      )}
      <dt>Acted on</dt>
      <dd className={VALUE}>
        <span className="font-mono">
          {entry.target_type} {entry.target_id}
        </span>
        {entry.target_type !== 'account' && entry.target_type !== 'unknown' && (
          <>
            {' · '}
            <Link
              href={historyOf({ object: { type: entry.target_type, id: entry.target_id } })}
              className="underline"
            >
              Show only this
            </Link>
          </>
        )}
      </dd>
      {entry.reason && (
        <>
          <dt>Reason</dt>
          <dd className={VALUE}>{entry.reason}</dd>
        </>
      )}
      {changes.length > 0 ? (
        <>
          <dt>Changes</dt>
          <dd>
            <ChangeTable changes={changes} definitions={definitions} />
            <details className="mt-2">
              <summary className="ui-focus-ring list-item w-fit cursor-pointer rounded font-medium text-muted hover:text-foreground">
                Raw JSON
              </summary>
              <pre className={`mt-1 ${PRE}`}>{JSON.stringify(entry.details, null, 2)}</pre>
            </details>
          </dd>
        </>
      ) : (
        entry.details && (
          <>
            <dt>Details</dt>
            <dd>
              <pre className={PRE}>{JSON.stringify(entry.details, null, 2)}</pre>
            </dd>
          </>
        )
      )}
    </dl>
  );
}

/** Each changed field on a line: its name, what it was and what it became. */
function ChangeTable({
  changes,
  definitions,
}: {
  changes: AuditChange[];
  definitions: HostSettingDefinition[];
}) {
  return (
    <table className="w-full table-fixed border-collapse text-left">
      <thead>
        <tr className="text-gray-500 dark:text-gray-400">
          <th scope="col" className="w-1/3 pb-1 pr-3 font-medium">
            Field
          </th>
          <th scope="col" className="pb-1 pr-3 font-medium">
            Before
          </th>
          <th scope="col" className="pb-1 font-medium">
            After
          </th>
        </tr>
      </thead>
      <tbody className="align-top">
        {changes.map((change, index) => (
          <tr key={`${index}:${change.field}`} className="border-t border-border">
            <th scope="row" className={`break-words py-1 pr-3 font-normal ${VALUE}`}>
              {changeField(change.field, definitions)}
            </th>
            <td className="break-words py-1 pr-3 text-red-700 dark:text-red-400">
              {changeValue(change.before, change.field, definitions)}
            </td>
            <td className="break-words py-1 text-emerald-700 dark:text-emerald-400">
              {changeValue(change.after, change.field, definitions)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
