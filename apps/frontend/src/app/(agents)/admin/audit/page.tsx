'use client';

import Link from 'next/link';
import { useCallback, useEffect, useMemo, useState } from 'react';

import { useAuth } from '@/components/providers';
import type {
  AdminAuditLogEntry,
  AdminAuditLogResponse,
  HostSettingDefinition,
} from '@/lib/api/admin';
import { getAgentRunnerHosts, listAdminAuditLog } from '@/lib/api/admin';

import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE, AdminPageHeader } from '../AdminPageHeader';
import {
  DATA_TABLE,
  DATA_TD,
  DATA_TH,
  NUMERIC,
  PAGE_HEAD,
  PAGE_STACK,
  Status,
  TABLE_SCROLL,
} from '../console';
import { AdminRequired, RetryAlert, Time } from '../shared';
import { SideScroll } from '../SideScroll';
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

export default function AdminAuditLogPage() {
  const userId = useAuth().state.user?.id ?? null;
  const [filters, setFilters] = useQueryFilters(auditFiltersFromQuery, queryFromAuditFilters);
  const [failures, setFailures] = useState<AdminAuditLogResponse['write_failures'] | null>(null);
  const [denied, setDenied] = useState(false);
  // Without these a settings change still reads, with the setting's key in place of its name.
  const [definitions, setDefinitions] = useState<HostSettingDefinition[]>([]);

  const queryKey = queryFromAuditFilters(filters);
  const query = useMemo(() => auditQuery(auditFiltersFromQuery(queryKey)), [queryKey]);
  const read = useCallback(
    async (before: number | null, signal: AbortSignal): Promise<AuditPage> => {
      const page = await listAdminAuditLog({ ...query, before }, signal);
      if (!signal.aborted) setFailures(page.write_failures);
      return { ...page, next_cursor: page.next_before };
    },
    [query],
  );
  const { page, loading, moreLoading, error, loadMore, reload } = useCursorPages({
    first: useCallback((signal: AbortSignal) => read(null, signal), [read]),
    next: (before, _last, signal) => read(before, signal),
    merge,
    onDenied: useCallback(() => setDenied(true), []),
  });
  const entries = page?.entries ?? null;

  useEffect(() => {
    const controller = new AbortController();
    getAgentRunnerHosts(controller.signal)
      .then((pool) => setDefinitions(pool.host_setting_definitions))
      .catch(() => undefined);
    return () => controller.abort();
  }, []);

  if (denied) return <AdminRequired message="The audit log is visible to admins only." />;

  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <div className={PAGE_HEAD}>
          <AdminPageHeader
            section="Audit log"
            description="Who did what, to whom, and what came of it."
          />
          <AuditExport key={queryKey} query={query} definitions={definitions} />
        </div>
        <AdminNavigation current="audit" />

        <div className={`mt-6 ${PAGE_STACK}`}>
          <ScopeNotice filters={filters} entries={entries} />
          <AuditFilterForm filters={filters} onChange={setFilters} />
          {failures && failures.count > 0 && <WriteFailures failures={failures} />}

          {error && (
            <div className="[&>*]:mt-0">
              <RetryAlert onRetry={reload}>{error}</RetryAlert>
            </div>
          )}

          {loading && (
            <p role="status" className="text-sm text-muted">
              Loading…
            </p>
          )}
          {entries?.length === 0 && (
            <p className="text-sm text-secondary">
              {isFiltered(filters)
                ? 'Nothing recorded matches these filters.'
                : 'Nothing recorded here yet.'}
            </p>
          )}
          {!!entries?.length && (
            <Entries entries={entries} userId={userId} definitions={definitions} />
          )}

          {page?.next_cursor != null && (
            <button
              type="button"
              disabled={moreLoading}
              onClick={() => void loadMore()}
              className="ui-button ui-button-secondary min-h-11 self-start"
            >
              {moreLoading ? 'Loading…' : 'Show older'}
            </button>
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
    <p
      role="status"
      className="rounded-lg border border-status-warning/30 bg-status-warning/10 px-4 py-3 text-sm text-foreground"
    >
      {failures.count === 1 ? 'One action' : `${failures.count} actions`} in the last 7 days could
      not be recorded here; they went ahead anyway
      {failures.latest_at && (
        <>
          , most recently <Time value={failures.latest_at} />
        </>
      )}
      . The control plane&apos;s log has each one as <code>agent_admin_audit_write_failed</code>.
    </p>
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
    // `container-type` lets an open row's details size to the visible width (100cqw).
    <SideScroll className={`${TABLE_SCROLL} [container-type:inline-size]`}>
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
    </SideScroll>
  );
}

function AuditResult({ entry }: { entry: AdminAuditLogEntry }) {
  const outcome = auditOutcome(entry);
  const result = describeResult(entry);
  const stale = describeStale(entry);
  if (outcome === 'refused' || outcome === 'failed') {
    return <Status tone="bad">{outcome === 'refused' ? 'Refused' : 'Failed'}</Status>;
  }
  if (stale) {
    return (
      <Status tone="warning">
        <span>
          <span
            title={`No update in more than ${STALE_AFTER_HOURS} hours`}
            className="font-semibold"
          >
            Stale
          </span>
          : still in progress, no update for <Time value={stale.since}>{stale.age}</Time>
        </span>
      </Status>
    );
  }
  if (result === null) {
    return <span className="text-secondary">{outcome === 'replayed' ? 'No change' : 'Done'}</span>;
  }
  if (entry.result === 'failed') return <Status tone="bad">{result}</Status>;
  if (entry.result === null) return <Status tone="active">{result}</Status>;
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
  const cell = `${DATA_TD} ${open ? 'border-b-0' : ''}`;
  return (
    <tbody className="[&:last-child>tr:last-child>*]:border-b-0">
      <tr className="transition-colors hover:bg-surface-muted/50">
        <th scope="row" className={`${cell} text-left font-normal`}>
          <AuditActor actor={entry} currentUserId={userId} lines className="text-sm text-muted" />
        </th>
        <td className={cell.replace('py-2.5', 'py-0')}>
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
      {open && (
        <tr>
          <td colSpan={4} className="border-b border-border/60 p-0">
            {/* Held to the table's box, so a phone reads the details without scrolling the table
                sideways, and over its edge's fade, which is for the columns. */}
            <div className="sticky left-0 z-10 max-w-[100cqw]">
              <AuditRowDetails entry={entry} definitions={definitions} />
            </div>
          </td>
        </tr>
      )}
    </tbody>
  );
}
