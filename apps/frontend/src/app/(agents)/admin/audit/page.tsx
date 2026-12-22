'use client';

// Admin → Audit log: who did what, to whom, with what result — newest first.
//
// One sentence per action, who did it and when; the dotted action, the
// caller's address and the details open under it for anyone checking the
// record itself, a change as its fields before and after. By default only
// people are shown, in every view: administrators and access that belongs to
// no account. Automation, the control plane's own policy and accounts changing
// themselves are one switch away. Every filter is in the address bar and
// applied by the server: `?user=` narrows the page to one account and what it
// owns, `?target_type=&target_id=` to one object, and the form to an actor,
// what was acted on, an action, text and a stretch of days. Export writes what
// the filters match.

import Link from 'next/link';
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import type {
  AdminAuditLogEntry,
  AdminAuditLogResponse,
  HostSettingDefinition,
} from '@/lib/api/admin';
import { getAgentRunnerHosts, listAdminAuditLog } from '@/lib/api/admin';
import { getErrorMessage } from '@/lib/utils/errors';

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
import { accessDenied, AdminRequired, RetryAlert, Time } from '../shared';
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

const AUDIT = '/admin/audit';

const ADMINS_ONLY = 'The audit log is visible to admins only.';

export default function AdminAuditLogPage() {
  const { state } = useAuth();
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) {
    return <AdminRequired message={ADMINS_ONLY} />;
  }
  return (
    <Suspense fallback={null}>
      <AuditLogView userId={state.user?.id ?? null} />
    </Suspense>
  );
}

function AuditLogView({ userId }: { userId: string | null }) {
  const [filters, setFilters] = useQueryFilters(auditFiltersFromQuery, queryFromAuditFilters);
  const [entries, setEntries] = useState<AdminAuditLogEntry[] | null>(null);
  const [nextBefore, setNextBefore] = useState<number | null>(null);
  const [failures, setFailures] = useState<AdminAuditLogResponse['write_failures'] | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [denied, setDenied] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  // Labels and units for settings changes; without them a change still reads,
  // with the setting's key in place of its name.
  const [definitions, setDefinitions] = useState<HostSettingDefinition[]>([]);
  const request = useRef<AbortController | null>(null);

  const fail = useCallback((cause: unknown) => {
    if (accessDenied(cause)) {
      setDenied(true);
    } else {
      setError(getErrorMessage(cause));
    }
  }, []);

  // One request per set of filters: the list, its next page and the export
  // all ask the server for the same rows.
  const queryKey = queryFromAuditFilters(filters);
  const query = useMemo(() => auditQuery(auditFiltersFromQuery(queryKey)), [queryKey]);
  const load = useCallback(
    async (before: number | null) => {
      request.current?.abort();
      const controller = new AbortController();
      request.current = controller;
      setError(null);
      if (before === null) {
        // A cursor belongs to the list it came from; a new first page, or a
        // failed one, must not offer the old list's next page.
        setEntries(null);
        setNextBefore(null);
        setOpen(null);
        setLoadingMore(false);
      } else {
        setLoadingMore(true);
      }
      try {
        const page = await listAdminAuditLog({ ...query, before }, controller.signal);
        if (controller.signal.aborted) return;
        setEntries((current) =>
          before === null ? page.entries : [...(current ?? []), ...page.entries],
        );
        setNextBefore(page.next_before);
        setFailures(page.write_failures ?? null);
      } catch (cause) {
        if (controller.signal.aborted) return;
        fail(cause);
        if (before === null) setEntries([]);
      } finally {
        if (!controller.signal.aborted) setLoadingMore(false);
      }
    },
    [query, fail],
  );

  useEffect(() => {
    void load(null);
    return () => request.current?.abort();
  }, [load]);

  useEffect(() => {
    const controller = new AbortController();
    getAgentRunnerHosts(controller.signal)
      .then((pool) => setDefinitions(pool.host_setting_definitions))
      .catch(() => undefined);
    return () => controller.abort();
  }, []);

  if (denied) return <AdminRequired message={ADMINS_ONLY} />;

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
              <RetryAlert onRetry={() => void load(null)}>{error}</RetryAlert>
            </div>
          )}

          <Entries
            entries={entries}
            error={error}
            filtered={isFiltered(filters)}
            userId={userId}
            definitions={definitions}
            open={open}
            onToggle={(id) => setOpen(open === id ? null : id)}
          />

          {entries !== null && nextBefore !== null && (
            <button
              type="button"
              disabled={loadingMore}
              onClick={() => void load(nextBefore)}
              className="ui-button ui-button-secondary min-h-11 self-start"
            >
              {loadingMore ? 'Loading…' : 'Show older'}
            </button>
          )}
        </div>
      </section>
    </div>
  );
}

/** What the page is narrowed to, and the way back to all of it. */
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
      <Link href={AUDIT} className="text-secondary underline hover:text-foreground">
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
  error,
  filtered,
  userId,
  definitions,
  open,
  onToggle,
}: {
  entries: AdminAuditLogEntry[] | null;
  error: string | null;
  /** Whether filters narrow the list, so an empty one says they match nothing. */
  filtered: boolean;
  userId: string | null;
  definitions: HostSettingDefinition[];
  open: number | null;
  onToggle: (id: number) => void;
}) {
  if (entries === null) {
    return (
      <p role="status" className="text-sm text-muted">
        Loading…
      </p>
    );
  }
  if (entries.length === 0) {
    return error ? null : (
      <p className="text-sm text-secondary">
        {filtered ? 'Nothing recorded matches these filters.' : 'Nothing recorded here yet.'}
      </p>
    );
  }
  // Each record is a row group of its own: its row, and under it the details
  // the row opens.
  return (
    <div className={TABLE_SCROLL}>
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
            onToggle={() => onToggle(entry.id)}
          />
        ))}
      </table>
    </div>
  );
}

/**
 * What came of an action, in words. Plain success is quiet; anything else has
 * a dot in front that repeats it in colour.
 */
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
  // The actor names an account with a link and a card of its own, so its cell
  // is not part of what opens the row; the sentence is the row's button, and a
  // click on the result or the time opens it too.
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
            {/* Held to the width of the screen, so on a phone the details read
                without scrolling the table sideways. */}
            <div className="sticky left-0 max-w-[calc(100vw-2rem)]">
              <AuditRowDetails entry={entry} definitions={definitions} />
            </div>
          </td>
        </tr>
      )}
    </tbody>
  );
}
