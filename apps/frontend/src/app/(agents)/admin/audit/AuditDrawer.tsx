import Link from 'next/link';
import { useEffect, useMemo, type ReactNode } from 'react';

import { rowOpener } from '@/components/features/admin/list/listKeyboard';
import { listTime } from '@/components/features/admin/list/listTime';
import { Bone } from '@/components/ui/Bone';
import { CodeBox } from '@/components/ui/CodeBox';
import { DATA_TABLE, DATA_TD, DATA_TH } from '@/components/ui/dataTable';
import { Disclosure } from '@/components/ui/Disclosure';
import { Drawer } from '@/components/ui/Drawer';
import { Fact, Facts } from '@/components/ui/Facts';
import { RetryNotice } from '@/components/ui/RetryNotice';
import type { AdminAuditLogEntry } from '@/lib/api/admin';

import { AccountName } from '../accountNames';
import { useAdminView } from '../adminKept';
import { auditEntry } from '../reads/audit';
import { Time, TimeWithUtc } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { describeActor } from './actors';
import { AuditActor } from './AuditActor';
import { AuditResult } from './AuditResult';
import type { NamedSetting } from './changes';
import { ComingName } from './ComingName';
import { describeRow, recordedChanges } from './describe';
import { auditHref, type AuditFilters } from './filters';
import { isNamedByIt, waitsForName } from './entryNames';
import type { RecordNames } from './recordNames';
import { hrefOfChange, settingsName } from './savedSettings';

/** Actors the list shows while Automation is hidden. */
const PEOPLE = new Set(['admin', 'named_token', 'break_glass']);
const CODE = 'font-mono text-[13px]';

/** An account's name, 44px high under a finger. The entry gets longer by what it needs. */
const REACH =
  '[@media(pointer:coarse)]:-mt-2.5 [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:pt-2.5';
/** The same for one on a line, in the middle of that height. */
const LINE_REACH =
  '[@media(pointer:coarse)]:-mt-2.5 [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:items-center';

/** The list held to this one. */
function Only({ filters, children }: { filters: Partial<AuditFilters>; children: ReactNode }) {
  return (
    <Link
      href={auditHref(filters)}
      className="ui-focus-ring mt-0.5 flex w-fit items-center rounded text-xs leading-4 text-accent hover:underline [@media(pointer:coarse)]:-mb-2.5 [@media(pointer:coarse)]:mt-0 [@media(pointer:coarse)]:min-h-11"
    >
      {children}
    </Link>
  );
}

function By({ entry }: { entry: AdminAuditLogEntry }) {
  const actor = describeActor(entry, null);
  const account = entry.actor_type === 'admin' || entry.actor_type === 'user';
  return (
    <>
      <AuditActor
        actor={entry}
        currentUserId={null}
        lines
        stacked
        reach={account ? REACH : LINE_REACH}
      />
      {!account && entry.actor_id && entry.actor_id !== actor.label ? (
        <span className={`mt-0.5 block text-secondary ${CODE}`}>{entry.actor_id}</span>
      ) : null}
      {actor.warning ? (
        <span className="mt-0.5 block text-status-error">
          Anyone holding the deployment’s ADMIN_TOKEN could have done this.
        </span>
      ) : null}
      {entry.actor_id ? (
        <Only filters={{ actor: entry.actor_id, everyone: !PEOPLE.has(entry.actor_type) }}>
          Show only this actor
        </Only>
      ) : null}
    </>
  );
}

type Changes = (ReturnType<typeof recordedChanges>[number] & { href?: string })[];

/** The name of what was changed, which leads to the setting. */
function ToSetting({ href, children }: { href?: string; children: ReactNode }) {
  if (!href) return children;
  return (
    <Link
      href={href}
      prefetch={false}
      className={`ui-focus-ring inline-block rounded-sm hover:underline ${REACH}`}
    >
      {children}
    </Link>
  );
}

/** `coming` is whether names in them are still read. */
function ChangeTable({ changes, coming }: { changes: Changes; coming: boolean }) {
  const said = (words: string) => (
    <ComingName coming={coming} className="w-20">
      {words}
    </ComingName>
  );
  return (
    <table aria-label="Changes" className={`${DATA_TABLE} mt-4 table-fixed`}>
      <thead>
        <tr>
          {['Changed', 'Before', 'After'].map((label) => (
            <th key={label} scope="col" className={`${DATA_TH} first:pl-0 last:pr-0`}>
              {label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody className="align-top [overflow-wrap:anywhere]">
        {changes.map((change, at) => (
          <tr key={`${at}:${change.field}`}>
            <th scope="row" className={`${DATA_TD} pl-0 !align-top font-normal`}>
              <ToSetting href={change.href}>{said(change.field)}</ToSetting>
            </th>
            <td className={`${DATA_TD} !align-top text-secondary`}>{said(change.before)}</td>
            <td className={`${DATA_TD} pr-0 !align-top`}>{said(change.after)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Details({
  entry,
  definitions,
  names,
}: {
  entry: AdminAuditLogEntry;
  definitions: NamedSetting[];
  names: RecordNames;
}) {
  const { target_user_id: subject, target_type: type, target_id: id } = entry;
  const changes = recordedChanges(entry, definitions, names).map((one) => ({
    ...one,
    href: hrefOfChange(entry, one.key, definitions),
  }));
  const name = entry.target_label ?? settingsName(type, id);
  const [change] = changes.length === 1 ? changes : [];
  const waits = waitsForName(entry, names);
  const said = (label: string, words: string, href?: string) => (
    <Fact label={label}>
      <ToSetting href={href}>
        <ComingName coming={waits} className="w-24">
          {words}
        </ComingName>
      </ToSetting>
    </Fact>
  );
  return (
    <>
      <Facts look="drawer">
        <Fact label="Result">
          <AuditResult entry={entry} />
        </Fact>
        <Fact label="By">
          <By entry={entry} />
        </Fact>
        {subject ? (
          <Fact label="User">
            <AccountName
              stacked
              id={subject}
              recorded={entry.subject_label}
              deleted={entry.subject_deleted}
              erased={entry.subject_erased}
              reach={REACH}
            />
            <Only filters={{ user: subject }}>Show only this account</Only>
          </Fact>
        ) : null}
        <Fact label="On">
          {name ? <span className="block">{name}</span> : null}
          <span className={CODE}>
            {type} {id}
          </span>
          {type !== 'account' && type !== 'unknown' ? (
            <Only filters={{ object: { type, id } }}>Show only this</Only>
          ) : null}
        </Fact>
        {change ? (
          <>
            {said('Changed', change.field, change.href)}
            {said('Before', change.before)}
            {said('After', change.after)}
          </>
        ) : null}
        <Fact label="Note" tone={entry.reason ? 'default' : 'muted'}>
          {entry.reason || 'None'}
        </Fact>
        <Fact label="Address">
          <span className={CODE}>{entry.admin_ip}</span>
        </Fact>
        <Fact label="Action">
          <span className={CODE}>{entry.action}</span>
        </Fact>
        <Fact label="When">
          <TimeWithUtc value={entry.created_at} />
        </Fact>
        <Fact label="Entry">#{entry.id}</Fact>
      </Facts>
      {changes.length > 1 ? <ChangeTable changes={changes} coming={waits} /> : null}
      {entry.details ? (
        <Disclosure
          summary={
            <>
              <span className="font-medium text-foreground">As recorded</span>
              <span className="ml-auto text-xs text-muted">JSON</span>
            </>
          }
          className="border-b border-border/60"
          summaryClassName="!w-full py-3 text-sm"
          bodyClassName="pb-3"
        >
          <CodeBox label="Details">{JSON.stringify(entry.details, null, 2)}</CodeBox>
        </Disclosure>
      ) : null}
    </>
  );
}

function Outline() {
  return (
    <div aria-hidden="true">
      {Array.from({ length: 8 }, (_, row) => (
        <div key={row} className="flex h-[41px] items-center gap-6 border-b border-border/60">
          <span className="w-32">
            <Bone className="h-2.5 w-14" />
          </span>
          <Bone className="h-2.5 w-32" />
        </div>
      ))}
    </div>
  );
}

/** The list that it opens over. */
export const AUDIT_LIST = 'admin:audit';

interface DrawerProps {
  id: number;
  definitions: NamedSetting[];
  names: RecordNames;
  onClose: () => void;
}

/** One entry of the log: who did what to what, and everything that was recorded with it. */
export function AuditDrawer({
  id,
  entry,
  definitions,
  names,
  onClose,
  children,
}: DrawerProps & {
  entry?: AdminAuditLogEntry | null;
  /** What stands in the place of an entry that is not here. */
  children?: ReactNode;
}) {
  // `j` and `k` show another entry in the same drawer.
  const opener = useMemo(() => rowOpener(String(id), AUDIT_LIST), [id]);
  return (
    <Drawer
      title={
        entry ? (
          <ComingName
            coming={waitsForName(entry, names) && isNamedByIt(entry)}
            className="w-56 max-w-full"
          >
            {describeRow(entry, definitions, names).what}
          </ComingName>
        ) : (
          `Entry #${id}`
        )
      }
      description={
        entry ? <Time value={entry.created_at}>{listTime(entry.created_at)}</Time> : undefined
      }
      onClose={onClose}
      returnFocus={opener}
      lang="en"
    >
      {entry ? (
        <Details key={id} entry={entry} definitions={definitions} names={names} />
      ) : (
        children
      )}
    </Drawer>
  );
}

/** The entry of a link, read by itself: the list may not have come to it, or a filter hides it. */
export function LinkedEntry({
  listed,
  onRead,
  onDenied,
  ...props
}: DrawerProps & {
  /** The same entry, where the list has it. */
  listed?: AdminAuditLogEntry;
  /** For what the page reads to name what is in it. Memoize it. */
  onRead: (entry: AdminAuditLogEntry) => void;
  onDenied: () => void;
}) {
  const { data, error, retry } = useAdminRead(useAdminView(auditEntry, props.id), 0, onDenied);
  const read = data?.entry;
  useEffect(() => {
    if (read) onRead(read);
  }, [read, onRead]);
  return (
    <AuditDrawer {...props} entry={read ?? listed}>
      {error !== null ? (
        <RetryNotice
          className="text-sm"
          message="Could not load this entry."
          detail={error}
          label="Try again"
          onRetry={retry}
        />
      ) : data ? (
        <p className="text-sm text-secondary">The log has no entry with this number.</p>
      ) : (
        <>
          <p role="status" className="sr-only">
            Loading the entry…
          </p>
          <Outline />
        </>
      )}
    </AuditDrawer>
  );
}
