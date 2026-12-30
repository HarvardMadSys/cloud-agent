'use client';

import { useCallback, useMemo, useState, type ComponentProps } from 'react';

import { clockTime } from '@/components/features/admin/dates';
import { ListArea, ListStale } from '@/components/features/admin/list/ListHead';
import { ListTable } from '@/components/features/admin/list/ListTable';
import { ListToolbar } from '@/components/features/admin/list/ListToolbar';
import { useAuth } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { Callout } from '@/components/ui/Callout';
import type { AdminAuditLogEntry, AdminAuditLogResponse, SettingPlace } from '@/lib/api/admin';
import { listAdminAuditLog } from '@/lib/api/admin';
import type { ServerName } from '@/lib/api/serverNames';

import { useAdminView } from '../adminKept';
import { AdminPage } from '../AdminPage';
import { refreshSettings } from '../adminReads';
import { LoadMore } from '../CursorList';
import { ReadNotice } from '../ReadNotice';
import { auditLog } from '../reads/audit';
import { useServers } from '../serverNames';
import { AdminRequired, Time } from '../shared';
import { useCursorPages } from '../useCursorPages';
import { useQueryFilters } from '../useQueryFilters';
import { auditColumns } from './auditColumns';
import { AUDIT_LIST, AuditDrawer, LinkedEntry } from './AuditDrawer';
import { AuditHead } from './AuditExport';
import {
  auditListFilters,
  useLinkedAccount,
  useLinkedObject,
  withCategory,
} from './auditListFilters';
import { changeField, type NamedSetting } from './changes';
import {
  auditFiltersFromQuery,
  auditQuery,
  canClear,
  clearedFilters,
  isFiltered,
  queryFromAuditFilters,
  rowsQuery,
  TEXT_LIMIT,
  VIEWS,
  type AuditFilters,
} from './filters';
import { useRecordNames } from './useRecordNames';

type AuditPage = AdminAuditLogResponse & {
  /** Where the period begins, for every page of the list. */
  since: string | null | undefined;
  next_cursor: number | null;
  read_at: number;
};

const merge = (previous: AuditPage, next: AuditPage): AuditPage => ({
  ...next,
  read_at: previous.read_at,
  entries: [...previous.entries, ...next.entries],
});

const NO_ENTRIES: AdminAuditLogEntry[] = [];

/** "Memory", or "Memory on cedar" for one of a server. Its key where it has no name. */
function settingName(
  { document, key, host, allocation_id: allocation }: SettingPlace,
  definitions: NamedSetting[],
  servers: ReadonlyMap<string, ServerName>,
): string {
  const among = (where: string) =>
    definitions.find((one) => one.document === where && one.key === key);
  // One server's own value may be of a setting that every server has.
  const named = among(document) ?? (document === 'server' ? among('servers') : undefined);
  const alike = definitions.filter((one) => one.document === named?.document);
  const whose = named?.default_from ? ' of auto-scaling' : '';
  const ofLease = [...servers.values()].find((one) => one.allocationId === allocation);
  const server = (host ? servers.get(host) : ofLease)?.name ?? host ?? allocation;
  return `${changeField(key, alike, definitions)}${whose}${server ? ` on ${server}` : ''}`;
}

const openEntry = ({ entry }: AuditFilters) => (entry === null ? null : String(entry));
const about = ({ user, object, setting }: AuditFilters) =>
  [user, object?.id, setting?.key].filter((name) => typeof name === 'string');
const entryKey = (entry: AdminAuditLogEntry) => String(entry.id);
const views = VIEWS.map(({ key, label }) => ({ value: key ?? 'all', label }));

export default function AdminAuditLogPage() {
  const userId = useAuth().state.user?.id ?? null;
  const [filters, setFilters] = useQueryFilters(
    auditFiltersFromQuery,
    queryFromAuditFilters,
    openEntry,
    about,
  );
  const change = useCallback(
    (next: Partial<AuditFilters>) => setFilters((current) => ({ ...current, ...next })),
    [setFilters],
  );
  const [failures, setFailures] = useState<AdminAuditLogResponse['write_failures'] | null>(null);
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);

  const queryKey = rowsQuery(filters);
  const query = useMemo(() => auditQuery(auditFiltersFromQuery(queryKey)), [queryKey]);
  const list = useCursorPages<AuditPage>({
    first: useAdminView(auditLog, queryKey),
    next: async (before, { since }, signal) => {
      const next = await listAdminAuditLog({ ...query, since, before }, signal);
      return { ...next, since, next_cursor: next.next_before, read_at: Date.now() };
    },
    merge,
    onDenied,
  });
  const { page } = list;
  const entries = page?.entries ?? null;
  const account = useLinkedAccount(filters, list);
  /** The entry of a link, which may be among none of the rows. */
  const [linked, setLinked] = useState<AdminAuditLogEntry | null>(null);
  const shown = useMemo(
    () => (linked ? [...(entries ?? NO_ENTRIES), linked] : (entries ?? NO_ENTRIES)),
    [entries, linked],
  );
  const signedIn = useSignedInAccount();
  const [refreshes, setRefreshes] = useState(0);
  const servers = useServers(refreshes);
  const records = useRecordNames(servers, shown, refreshes);
  const { names, definitions } = records;
  const object = useLinkedObject(filters, list, {
    records: names,
    servers: servers.now,
  });
  const setting = {
    name: filters.setting && settingName(filters.setting, definitions, servers.names),
    pending: names.readingSettings,
  };
  // Of the whole log, so they stay while other filters are read.
  if (page && page.write_failures !== failures) setFailures(page.write_failures);

  const [clicked, setClicked] = useState<AdminAuditLogEntry | null>(null);
  const onOpen = useCallback(
    (entry: AdminAuditLogEntry) => {
      setClicked(entry);
      change({ entry: entry.id });
    },
    [change],
  );
  const columns = useMemo(
    () => auditColumns({ definitions, names, userId, onOpen }),
    [definitions, names, userId, onOpen],
  );

  if (denied) return <AdminRequired message="The audit log is visible to admins only." />;

  const clear = canClear(filters) ? () => setFilters(clearedFilters) : undefined;
  return (
    <AdminPage section="audit">
      <AuditHead query={queryKey} since={page?.since} />
      {failures && failures.count > 0 && <WriteFailures failures={failures} />}
      {page && list.error !== null && (
        <ListStale
          readAt={page.read_at}
          reason={list.error}
          busy={list.reading}
          onRetry={list.retry}
        />
      )}
      <ReadNotice
        error={
          records.error &&
          `Could not read the names of cloud accounts and SSH keys: ${records.error}`
        }
        label="Retry the names"
        onRetry={records.retry}
      />

      <ListArea>
        <ListToolbar
          search={{
            label: 'Search',
            placeholder: 'Who, what or why',
            value: filters.q,
            maxLength: TEXT_LIMIT,
            onChange: (q) => change({ q }),
          }}
          views={{
            items: views,
            // A kind that is behind Filter narrows All.
            current: views.find((view) => view.value === filters.category)?.value ?? 'all',
            onChange: (view) => change(withCategory(filters, view === 'all' ? null : view)),
          }}
          filters={auditListFilters(filters, { account, object, setting }, change)}
          onClearFilters={clear}
          onRefresh={() => {
            list.reload();
            refreshSettings(signedIn);
            setRefreshes((count) => count + 1);
          }}
          refreshing={list.reading}
        />
        <ListTable
          name={AUDIT_LIST}
          label="Audit log"
          what="entries"
          columns={columns}
          rows={entries}
          rowKey={entryKey}
          open={openEntry(filters)}
          onWalk={(key) => {
            const next = entries?.find((entry) => entryKey(entry) === key);
            if (next) onOpen(next);
          }}
          loading={list.loading}
          error={list.error}
          onRetry={list.retry}
          filtered={isFiltered(filters)}
          onClearFilters={clear}
          empty="Nothing recorded here yet."
          more={<LoadMore list={list} what="entries" className="pt-3" />}
        />
      </ListArea>

      {filters.entry === null ? null : (
        <OpenEntry
          id={filters.entry}
          clicked={clicked}
          listed={entries?.find((entry) => entry.id === filters.entry)}
          definitions={definitions}
          names={names}
          servers={servers.now}
          onRead={setLinked}
          onDenied={onDenied}
          onClose={() => change({ entry: null })}
        />
      )}
    </AdminPage>
  );
}

/** The entry that the address names. */
function OpenEntry({
  clicked,
  onDenied,
  ...drawer
}: ComponentProps<typeof LinkedEntry> & {
  /** The entry a click opened. One that came with the address is read by itself. */
  clicked: AdminAuditLogEntry | null;
}) {
  // A new read of the list has the later state of a request that was still in progress.
  if (clicked?.id === drawer.id)
    return <AuditDrawer {...drawer} entry={drawer.listed ?? clicked} />;
  return <LinkedEntry key={drawer.id} {...drawer} onDenied={onDenied} />;
}

function WriteFailures({ failures }: { failures: AdminAuditLogResponse['write_failures'] }) {
  return (
    <Callout as="p" role="status">
      {failures.count === 1 ? 'One action' : `${failures.count} actions`} in the last 7 days could
      not be recorded here; they went ahead anyway
      {failures.latest_at && (
        <>
          , most recently <Time value={failures.latest_at}>{clockTime(failures.latest_at)}</Time>
        </>
      )}
      . The control plane’s log has each one as <code>agent_admin_audit_write_failed</code>.
    </Callout>
  );
}
