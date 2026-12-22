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
        <AdminPageHeader
          section="Audit log"
          description="Who did what, to whom, and what came of it."
        />
        <AdminNavigation current="audit" />

        <div className="mt-8 max-w-4xl">
          <ScopeNotice filters={filters} entries={entries} />
          <AuditFilterForm filters={filters} onChange={setFilters} />
          {failures && failures.count > 0 && <WriteFailures failures={failures} />}
          <AuditExport key={queryKey} query={query} definitions={definitions} />

          {error && <RetryAlert onRetry={() => void load(null)}>{error}</RetryAlert>}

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
              className="ui-button ui-button-secondary mt-4 min-h-11"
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
    <p className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-foreground">
      <span>
        Showing only <span className="font-medium">{about}</span>
      </span>
      <Link href={AUDIT} className="font-medium text-muted underline hover:text-foreground">
        Show everything
      </Link>
    </p>
  );
}

function WriteFailures({ failures }: { failures: AdminAuditLogResponse['write_failures'] }) {
  return (
    <p
      role="status"
      className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800 dark:border-amber-500/25 dark:bg-amber-500/10 dark:text-amber-300"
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
      <p role="status" className="mt-8 text-sm text-gray-500 dark:text-gray-400">
        Loading…
      </p>
    );
  }
  if (entries.length === 0) {
    return error ? null : (
      <p className="mt-8 text-sm text-gray-500 dark:text-gray-400">
        {filtered ? 'Nothing recorded matches these filters.' : 'Nothing recorded here yet.'}
      </p>
    );
  }
  return (
    <ul className="ui-card mt-6 divide-y divide-border overflow-hidden rounded-2xl">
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
    </ul>
  );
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
  const outcome = auditOutcome(entry);
  const result = describeResult(entry);
  const stale = describeStale(entry);
  // The actor names an account with a link and a card of its own, so it sits
  // beside the row's button rather than in it; the rest of the row opens it.
  return (
    <li className="first:rounded-t-2xl last:rounded-b-2xl">
      <div className="relative flex flex-col gap-1 px-4 py-4 hover:bg-surface-hover/50 sm:flex-row sm:items-baseline sm:gap-4 sm:px-5">
        <AuditActor
          actor={entry}
          currentUserId={userId}
          lines
          className="relative z-10 shrink-0 text-xs text-muted sm:w-52 sm:text-sm"
        />
        <button
          type="button"
          aria-expanded={open}
          onClick={onToggle}
          className="ui-focus-ring flex min-w-0 flex-1 items-baseline gap-3 rounded-sm text-left after:absolute after:inset-0 sm:gap-4"
        >
          <span className="min-w-0 flex-1 text-sm leading-relaxed text-foreground">
            {(outcome === 'refused' || outcome === 'failed') && (
              <span className="mr-2 font-medium text-red-600 dark:text-red-400">
                {outcome === 'refused' ? 'Refused' : 'Failed'}
              </span>
            )}
            {describeAuditEntry(entry, definitions)}
            {stale ? (
              <span className="ml-2 text-xs text-amber-700 dark:text-amber-300">
                ·{' '}
                <span
                  title={`No update in more than ${STALE_AFTER_HOURS} hours`}
                  className="font-medium"
                >
                  Stale
                </span>
                : still in progress, no update for <Time value={stale.since}>{stale.age}</Time>
              </span>
            ) : (
              result && (
                <span
                  className={`ml-2 text-xs ${
                    entry.result === 'failed' ? 'text-red-600 dark:text-red-400' : 'text-muted'
                  }`}
                >
                  · {result}
                </span>
              )
            )}
          </span>
          <Time value={entry.created_at} className="shrink-0 text-xs tabular-nums text-muted">
            {describeWhen(entry.created_at)}
          </Time>
        </button>
      </div>
      {open && <AuditRowDetails entry={entry} definitions={definitions} />}
    </li>
  );
}
