'use client';

import { useCallback, useMemo, useState, type ComponentProps } from 'react';

import { ListArea, ListStale } from '@/components/features/admin/list/ListHead';
import { ListTable } from '@/components/features/admin/list/ListTable';
import { ListToolbar } from '@/components/features/admin/list/ListToolbar';
import { useAuth } from '@/components/providers';
import { Callout } from '@/components/ui/Callout';
import type { AdminAuditLogEntry, AdminAuditLogResponse, SettingPlace } from '@/lib/api/admin';
import { listAdminAuditLog } from '@/lib/api/admin';
import type { ServerName } from '@/lib/api/serverNames';

import { useAdminView } from '../adminKept';
import { useApplicationDefinitions } from '../adminReads';
import { AdminPage } from '../AdminPage';
import { LoadMore } from '../CursorList';
import { ReadNotice } from '../ReadNotice';
import { auditLog } from '../reads/audit';
import { runnerPool } from '../reads/servers';
import { configuration } from '../reads/settings';
import { useServerNames } from '../serverNames';
import { AdminRequired, Time } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { useCursorPages } from '../useCursorPages';
import { useQueryFilters } from '../useQueryFilters';
import { auditColumns } from './auditColumns';
import { AUDIT_LIST, AuditDrawer, LinkedEntry } from './AuditDrawer';
import { AuditHead } from './AuditExport';
import {
  auditListFilters,
  useLinkedAccount,
  withCategory,
  type LinkedName,
} from './auditListFilters';
import type { NamedSetting } from './changes';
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

/** Without these a settings change still reads, with the setting's key in place of its name. */
const NO_DEFINITIONS: NamedSetting[] = [];

/** What each setting a change names is called now. */
function useSettingDefinitions(onDenied: () => void): NamedSetting[] {
  const { data } = useAdminRead(useAdminView(runnerPool), 0, onDenied);
  const servers: NamedSetting[] = data?.pool.host_setting_definitions ?? NO_DEFINITIONS;
  const application: NamedSetting[] = useApplicationDefinitions() ?? NO_DEFINITIONS;
  return useMemo(() => [...servers, ...application], [servers, application]);
}

/** "Memory", or "Memory on cedar" for one server's own value. Its key where it has no name. */
function useSettingName(
  setting: SettingPlace | null,
  servers: Map<string, ServerName>,
  onDenied: () => void,
): LinkedName {
  const { data, error } = useAdminRead(useAdminView(configuration), 0, onDenied, setting !== null);
  if (setting === null) return { name: null, pending: false };
  const { key, host, allocation_id: lease } = setting;
  // One server's own value is of a setting that every server has.
  const document = setting.document === 'server' ? 'servers' : setting.document;
  const named = data?.pages
    .flatMap(({ groups }) => groups.flatMap(({ settings }) => settings))
    .find((one) => one.document === document && one.key === key);
  const server = host
    ? (servers.get(host)?.name ?? host)
    : lease && ([...servers.values()].find((one) => one.allocationId === lease)?.name ?? lease);
  return {
    name: `${named?.label ?? key}${server ? ` on ${server}` : ''}`,
    pending: data === null && error === null,
  };
}

const openEntry = ({ entry }: AuditFilters) => (entry === null ? null : String(entry));
const about = ({ user, object, setting }: AuditFilters) =>
  user ?? object?.id ?? (setting && Object.values(setting).join(' '));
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
  const definitions = useSettingDefinitions(onDenied);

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
  const [refreshes, setRefreshes] = useState(0);
  const servers = useServerNames(refreshes);
  const records = useRecordNames(servers, shown, refreshes);
  const { names } = records;
  const setting = useSettingName(filters.setting, servers, onDenied);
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
      <AuditHead query={queryKey} since={page?.since} definitions={definitions} />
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
          filters={auditListFilters(filters, { account, setting }, change)}
          onClearFilters={clear}
          onRefresh={() => {
            list.reload();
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
          , most recently <Time value={failures.latest_at} />
        </>
      )}
      . The control plane’s log has each one as <code>agent_admin_audit_write_failed</code>.
    </Callout>
  );
}
