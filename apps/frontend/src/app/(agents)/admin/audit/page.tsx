'use client';

import { StatusText } from '@/components/ui/StatusText';
import Link from 'next/link';
import { useCallback, useMemo, useState } from 'react';

import { useAuth } from '@/components/providers';
import type {
  AdminAuditLogEntry,
  AdminAuditLogResponse,
  HostSettingDefinition,
} from '@/lib/api/admin';
import { listAdminAuditLog } from '@/lib/api/admin';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { EmptyState } from '@/components/ui/EmptyState';
import { Callout } from '@/components/ui/Callout';
import { PageHeader } from '@/components/ui/PageHeader';
import { DATA_TABLE, DATA_TD, DATA_TD_BUTTON, DATA_TH, NUMERIC } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';
import { TableDetailRow } from '@/components/ui/TableDetailRow';

import { useAdminView } from '../adminKept';
import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE } from '../adminPage';
import { auditLog } from '../reads/audit';
import { runnerPool } from '../reads/servers';
import { PAGE_STACK } from '../console';
import { useAdminRead } from '../measurements/useAdminRead';
import { AdminRequired, LoadMore, Time } from '../shared';
import { useCursorPages } from '../useCursorPages';
import { useQueryFilters } from '../users/filters';
import { AuditActor } from './AuditActor';
import { AuditExport } from './AuditExport';
import { AuditFilterForm } from './AuditFilterForm';
import { AuditRowDetails } from './AuditRowDetails';
import {
  accountName,
  auditOutcome,
  describeAuditEntry,
  describeResult,
  describeStale,
  describeWhen,
  since,
  STALE_AFTER_HOURS,
} from './describe';
import {
  auditFiltersFromQuery,
  auditQuery,
  isFiltered,
  queryFromAuditFilters,
  type AuditFilters,
} from './filters';

type AuditPage = AdminAuditLogResponse & { next_cursor: number | null };

const merge = (previous: AuditPage, next: AuditPage): AuditPage => ({
  ...next,
  entries: [...previous.entries, ...next.entries],
});

/** Without these a settings change still reads, with the setting's key in place of its name. */
const NO_DEFINITIONS: HostSettingDefinition[] = [];

/** What each setting a change names is called. */
function useSettingDefinitions(onDenied: () => void): HostSettingDefinition[] {
  const { data } = useAdminRead(useAdminView(runnerPool), 0, onDenied);
  return data?.pool.host_setting_definitions ?? NO_DEFINITIONS;
}

export default function AdminAuditLogPage() {
  const userId = useAuth().state.user?.id ?? null;
  const [filters, setFilters] = useQueryFilters(auditFiltersFromQuery, queryFromAuditFilters);
  const [failures, setFailures] = useState<AdminAuditLogResponse['write_failures'] | null>(null);
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  const definitions = useSettingDefinitions(onDenied);

  const queryKey = queryFromAuditFilters(filters);
  const query = useMemo(() => auditQuery(auditFiltersFromQuery(queryKey)), [queryKey]);
  const { page, loading, moreLoading, error, stale, loadMore, reload } = useCursorPages<AuditPage>({
    first: useAdminView(auditLog, queryKey),
    next: async (before, _last, signal) => {
      const next = await listAdminAuditLog({ ...query, before }, signal);
      return { ...next, next_cursor: next.next_before };
    },
    merge,
    onDenied,
  });
  const entries = page?.entries ?? null;
  // Of the whole log, so they stay while other filters are read.
  if (page && page.write_failures !== failures) setFailures(page.write_failures);

  if (denied) return <AdminRequired message="The audit log is visible to admins only." />;

  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <PageHeader
          oneLine
          title="Audit log"
          description="Who did what, to whom, and what came of it."
          actions={<AuditExport key={queryKey} query={query} definitions={definitions} />}
        />
        <AdminNavigation current="audit" />

        <div className={`mt-6 ${PAGE_STACK}`}>
          <ScopeNotice filters={filters} entries={entries} />
          <AuditFilterForm filters={filters} onChange={setFilters} />
          {failures && failures.count > 0 && <WriteFailures failures={failures} />}

          {error && (
            <RetryNotice
              className="text-sm"
              message={stale ? `${error} The rows below are from the previous read.` : error}
              label="Retry"
              onRetry={reload}
            />
          )}

          {loading && <LoadingLine>Loading…</LoadingLine>}
          {entries?.length === 0 && (
            <EmptyState>
              {isFiltered(filters)
                ? 'Nothing recorded matches these filters.'
                : 'Nothing recorded here yet.'}
            </EmptyState>
          )}
          {!!entries?.length && (
            <Entries entries={entries} userId={userId} definitions={definitions} />
          )}

          {page?.next_cursor != null && (
            <LoadMore loading={moreLoading} onClick={() => void loadMore()} className="self-start">
              Show older
            </LoadMore>
          )}
        </div>
      </section>
    </div>
  );
}

function ScopeNotice({
  filters,
  entries,
}: {
  filters: AuditFilters;
  entries: AdminAuditLogEntry[] | null;
}) {
  if (filters.user === null && filters.object === null) return null;
  let about: string;
  if (filters.user !== null) {
    // The newest row about the account names it as the trail knows it.
    const named = entries?.find((entry) => entry.target_user_id === filters.user);
    about = accountName(
      filters.user,
      named?.subject_label ?? null,
      since(named?.subject_deleted, named?.subject_erased),
    );
  } else {
    about = `${filters.object?.type} ${filters.object?.id}`;
  }
  return (
    <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-foreground">
      <span>
        Showing only <span className="font-semibold">{about}</span>
      </span>
      <Link href="/admin/audit" className="text-secondary underline hover:text-foreground">
        Show everything
      </Link>
    </p>
  );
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

function Entries({
  entries,
  userId,
  definitions,
}: {
  entries: AdminAuditLogEntry[];
  userId: string | null;
  definitions: HostSettingDefinition[];
}) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    // `container` lets an open row's details size to the visible width (100cqw).
    <TableScroll label="Audit log table" container>
      <table className={`${DATA_TABLE} min-w-[760px]`}>
        <thead>
          <tr>
            <th scope="col" className={`${DATA_TH} w-[22%]`}>
              By
            </th>
            <th scope="col" className={`${DATA_TH} w-[46%]`}>
              What
            </th>
            <th scope="col" className={`${DATA_TH} w-[20%]`}>
              Result
            </th>
            <th scope="col" className={`${DATA_TH} w-[12%] ${NUMERIC}`}>
              When
            </th>
          </tr>
        </thead>
        {entries.map((entry) => (
          <AuditRow
            key={entry.id}
            entry={entry}
            userId={userId}
            definitions={definitions}
            open={open === entry.id}
            onToggle={() => setOpen(open === entry.id ? null : entry.id)}
          />
        ))}
      </table>
    </TableScroll>
  );
}

function AuditResult({ entry }: { entry: AdminAuditLogEntry }) {
  const outcome = auditOutcome(entry);
  const result = describeResult(entry);
  const stale = describeStale(entry);
  if (outcome === 'refused' || outcome === 'failed') {
    return <StatusText tone="error">{outcome === 'refused' ? 'Refused' : 'Failed'}</StatusText>;
  }
  if (stale) {
    return (
      <StatusText tone="warning">
        <span>
          <span
            title={`No update in more than ${STALE_AFTER_HOURS} hours`}
            className="font-semibold"
          >
            Stale
          </span>
          : still in progress, no update for <Time value={stale.since}>{stale.age}</Time>
        </span>
      </StatusText>
    );
  }
  if (result === null) {
    return <span className="text-secondary">{outcome === 'replayed' ? 'No change' : 'Done'}</span>;
  }
  if (entry.result === 'failed') return <StatusText tone="error">{result}</StatusText>;
  if (entry.result === null) return <StatusText tone="info">{result}</StatusText>;
  return <span className="text-secondary">{result}</span>;
}

function AuditRow({
  entry,
  userId,
  definitions,
  open,
  onToggle,
}: {
  entry: AdminAuditLogEntry;
  userId: string | null;
  definitions: HostSettingDefinition[];
  open: boolean;
  onToggle: () => void;
}) {
  // The actor's cell has a link and a card of its own, so it is not part of what opens the row.
  const unlined = open ? 'border-b-0' : '';
  const cell = `${DATA_TD} ${unlined}`;
  return (
    <tbody className="[&:last-child>tr:last-child>*]:border-b-0">
      <tr className="transition-colors hover:bg-surface-muted/50">
        <th scope="row" className={`${cell} text-left font-normal`}>
          <AuditActor actor={entry} currentUserId={userId} lines className="text-sm text-muted" />
        </th>
        <td className={`${DATA_TD_BUTTON} ${unlined}`}>
          <button
            type="button"
            aria-expanded={open}
            onClick={onToggle}
            className="ui-focus-ring flex min-h-11 w-full items-center rounded-sm py-2.5 text-left text-sm leading-5 text-foreground"
          >
            <span className="min-w-0">{describeAuditEntry(entry, definitions)}</span>
          </button>
        </td>
        <td className={`${cell} cursor-pointer`} onClick={onToggle}>
          <AuditResult entry={entry} />
        </td>
        <td
          className={`${cell} ${NUMERIC} cursor-pointer whitespace-nowrap text-muted`}
          onClick={onToggle}
        >
          <Time value={entry.created_at}>{describeWhen(entry.created_at)}</Time>
        </td>
      </tr>
      <TableDetailRow open={open} columns={4} className="border-b border-border/60 p-0">
        {() => (
          // Held to the table's box, so a phone reads the details without scrolling the table
          // sideways, and over its edge's fade, which is for the columns.
          <div className="sticky left-0 z-10 max-w-[100cqw]">
            <AuditRowDetails entry={entry} definitions={definitions} />
          </div>
        )}
      </TableDetailRow>
    </tbody>
  );
}
