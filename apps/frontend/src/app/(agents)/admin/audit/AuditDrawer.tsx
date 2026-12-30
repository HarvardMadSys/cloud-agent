import Link from 'next/link';
import { useEffect, useMemo, useState, type ComponentProps, type ReactNode } from 'react';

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
import { asRecord } from '@/lib/record';

import { AccountName } from '../accountNames';
import { useAdminView } from '../adminKept';
import { auditEntry } from '../reads/audit';
import { Time, TimeWithUtc } from '../shared';
import { usePartRead } from '../useAdminRead';
import { describeActor } from './actors';
import { AuditActor } from './AuditActor';
import { AuditResult } from './AuditResult';
import type { NamedSetting } from './changes';
import { ComingName } from './ComingName';
import { describeRow, recordedChanges } from './describe';
import { auditHref, type AuditFilters } from './filters';
import {
  isAboutConnection,
  isAboutServer,
  isNamedByIt,
  waitsForName,
  waitsInWords,
} from './entryNames';
import { objectOf, type AuditObject } from './objects';
import type { RecordNames } from './recordNames';
import { hrefOfChange } from './savedSettings';

/** Actors the list shows while Automation is hidden. */
const PEOPLE = new Set(['admin', 'named_token', 'break_glass']);
const CODE = 'font-mono text-[13px]';

/** An account's name, 44px high under a finger. The entry gets longer by what it needs. */
const REACH =
  '[@media(pointer:coarse)]:-mt-2.5 [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:pt-2.5';
/** The same for one on a line, in the middle of that height. */
const LINE_REACH =
  '[@media(pointer:coarse)]:-mt-2.5 [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:items-center';

type LinkProps = ComponentProps<typeof Link>;

/** A link under a name. */
function Below({ children, ...link }: Pick<LinkProps, 'href' | 'prefetch' | 'children'>) {
  return (
    <Link
      {...link}
      className="ui-focus-ring mt-0.5 flex w-fit items-center rounded text-xs leading-4 text-accent hover:underline [@media(pointer:coarse)]:-mb-2.5 [@media(pointer:coarse)]:mt-0 [@media(pointer:coarse)]:min-h-11"
    >
      {children}
    </Link>
  );
}

/** The list held to this one. */
const Only = ({ filters, ...link }: { filters: Partial<AuditFilters>; children: ReactNode }) => (
  <Below href={auditHref(filters)} {...link} />
);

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

/** A name that leads to the page of what it names, if that has one. */
function To({
  href,
  late = false,
  children,
}: {
  href?: string;
  /** Whether that is known only after the entry. Then the name has the room of a link before it. */
  late?: boolean;
  children: ReactNode;
}) {
  const box = `block w-fit ${REACH}`;
  if (!href) return late ? <span className={box}>{children}</span> : children;
  return (
    <Link
      href={href}
      prefetch={false}
      className={`ui-focus-ring rounded-sm text-accent hover:underline ${box}`}
    >
      {children}
    </Link>
  );
}

/** `coming` is whether names in them are still read, and `late` whether links may come after. */
function ChangeTable({
  changes,
  coming,
  late,
}: {
  changes: Changes;
  coming: boolean;
  late: boolean;
}) {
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
              <To href={change.href} late={late}>
                {said(change.field)}
              </To>
            </th>
            <td className={`${DATA_TD} !align-top text-secondary`}>{said(change.before)}</td>
            <td className={`${DATA_TD} pr-0 !align-top`}>{said(change.after)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

type AboutProps = Pick<DrawerProps, 'names' | 'servers'> & { entry: AdminAuditLogEntry };

/** What it was about, unless that is the account, which has a fact of its own. */
function On({ entry, names, servers }: AboutProps) {
  const { target_type: type, target_id: id } = entry;
  if (type === 'unknown' || (type === 'account' && entry.target_user_id)) return null;
  // What this release has no word for is as it was recorded.
  const { name, href, page }: AuditObject = objectOf(entry, { records: names, servers }) ?? {
    name: `${type} ${id}`,
  };
  // Whether there is such a server, or such a key, is read apart.
  const late = isAboutServer(entry) || isAboutConnection(entry);
  return (
    <Fact label="On">
      <To href={href} late={late}>
        <ComingName coming={late && waitsForName(entry, names)} className="w-32">
          {name}
        </ComingName>
      </To>
      {type === 'account' ? null : (
        <div className="flex flex-wrap gap-x-4">
          <Only filters={{ object: { type, id } }}>Show only this</Only>
          {page ? (
            <Below href={page.href} prefetch={false}>
              Open {page.name}
            </Below>
          ) : null}
        </div>
      )}
    </Fact>
  );
}

/** The server that a sandbox was on. */
function SandboxServer({ entry, names, servers }: AboutProps) {
  const { host } = asRecord(entry.details);
  if (entry.target_type !== 'sandbox' || typeof host !== 'string') return null;
  const about = { target_type: 'host', target_id: host, target_label: null, details: null };
  const server = objectOf(about, { records: names, servers });
  return (
    <Fact label="Server">
      <To href={server?.href} late>
        <ComingName coming={names.readingServers} className="w-24">
          {servers.get(host) ?? host}
        </ComingName>
      </To>
    </Fact>
  );
}

function Details({
  entry,
  definitions,
  names,
  servers,
}: AboutProps & Pick<DrawerProps, 'definitions'>) {
  const { target_user_id: subject } = entry;
  const changes = recordedChanges(entry, definitions, names).map((one) => ({
    ...one,
    href: hrefOfChange(entry, one.key, definitions, servers),
  }));
  const [change] = changes.length === 1 ? changes : [];
  const waits = waitsForName(entry, names);
  const late = isAboutServer(entry);
  const said = (label: string, words: string, href?: string) => (
    <Fact label={label}>
      <To href={href} late={late && label === 'Changed'}>
        <ComingName coming={waits} className="w-24">
          {words}
        </ComingName>
      </To>
    </Fact>
  );
  return (
    <>
      <Facts look="drawer">
        <Fact label="Result">
          <AuditResult entry={entry} whole />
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
        <On {...{ entry, names, servers }} />
        <SandboxServer {...{ entry, names, servers }} />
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
        <Fact label="Object">
          <span className={CODE}>
            {entry.target_type} {entry.target_id}
          </span>
        </Fact>
        <Fact label="When">
          <TimeWithUtc value={entry.created_at} />
        </Fact>
        <Fact label="Entry">#{entry.id}</Fact>
      </Facts>
      {changes.length > 1 ? <ChangeTable {...{ changes, late }} coming={waits} /> : null}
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
  /** Those that there are now (`useServers`). */
  servers: ReadonlyMap<string, string>;
  onClose: () => void;
}

/** One entry of the log: who did what to what, and everything that was recorded with it. */
export function AuditDrawer({
  id,
  entry,
  definitions,
  names,
  servers,
  onClose,
  children,
}: DrawerProps & {
  entry?: AdminAuditLogEntry | null;
  /** What stands in the place of an entry that is not here. */
  children?: ReactNode;
}) {
  // `j` and `k` show another entry in the same drawer.
  const opener = useMemo(() => rowOpener(String(id), AUDIT_LIST), [id]);
  const what = entry ? describeRow(entry, definitions, names).what : '';
  return (
    <Drawer
      title={
        entry ? (
          <ComingName
            coming={waitsInWords(what, entry, names)}
            className="!top-[7px] w-56 max-w-full"
            keepsLines={!isNamedByIt(entry)}
          >
            {what}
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
      {entry ? <Details key={id} {...{ entry, definitions, names, servers }} /> : children}
    </Drawer>
  );
}

/** How long an entry that is read waits for the names in it. After that they have outlines. */
const NAMES_WAIT_MS = 1_000;

/** Whether `waiting` is so, and has been for less than that. */
function useForAWhile(waiting: boolean): boolean {
  const [late, setLate] = useState(false);
  useEffect(() => {
    if (!waiting) return;
    const timer = setTimeout(() => setLate(true), NAMES_WAIT_MS);
    return () => clearTimeout(timer);
  }, [waiting]);
  return waiting && !late;
}

/** The drawer until its entry is read. The one with the entry takes its place, and none moves. */
function ComingDrawer({ id, onClose }: Pick<DrawerProps, 'id' | 'onClose'>) {
  const opener = useMemo(() => rowOpener(String(id), AUDIT_LIST), [id]);
  return (
    <Drawer
      title={`Entry #${id}`}
      description={<Bone className="my-[5px] h-2.5 w-32" />}
      onClose={onClose}
      returnFocus={opener}
      standIn
      lang="en"
    >
      <p role="status" className="sr-only">
        Loading the entry…
      </p>
      <Outline />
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
  const view = useAdminView(auditEntry, props.id);
  const { data, error, loading, retry } = usePartRead(view, 0, onDenied);
  const read = data?.entry;
  useEffect(() => {
    if (read) onRead(read);
  }, [read, onRead]);
  const failed = error !== null;
  // Its own read has the names of its people with it, and the list's row comes without.
  const entry = read ?? (failed || data ? listed : undefined);
  const unnamed = useForAWhile(!!entry && waitsForName(entry, props.names));
  if (entry ? unnamed : data === null && !failed)
    return <ComingDrawer id={props.id} onClose={props.onClose} />;
  return (
    <AuditDrawer {...props} entry={entry}>
      {failed ? (
        <RetryNotice
          className="text-sm"
          message="Could not load this entry."
          detail={error}
          label="Try again"
          busy={loading}
          onRetry={retry}
        />
      ) : (
        <p className="text-sm text-secondary">The log has no entry with this number.</p>
      )}
    </AuditDrawer>
  );
}
