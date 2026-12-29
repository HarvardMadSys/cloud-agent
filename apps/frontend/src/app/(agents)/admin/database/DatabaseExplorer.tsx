import { useEffect, useRef, useState, type ReactNode } from 'react';

import { ListStale } from '@/components/features/admin/list/ListHead';
import { Bone } from '@/components/ui/Bone';
import { EmptyState } from '@/components/ui/EmptyState';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { RetryNotice } from '@/components/ui/RetryNotice';
import {
  queryDatabase,
  type DatabaseQuery,
  type DatabaseQueryResult,
  type DatabaseTable,
} from '@/lib/api/adminDatabase';
import { getErrorMessage } from '@/lib/utils/errors';

import { useAdminView } from '../adminKept';
import { PAGE_STACK } from '../console';
import { Below, Outlined } from '../outlines';
import { databaseTables } from '../reads/database';
import { accessDenied } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { NEW_DRAFT, queryOf, type QueryDraft } from './query';
import { BAR, QueryBar, TABLE_WIDTH } from './QueryBar';
import { QueryResults } from './QueryResults';

/** The rows on screen, the query they answer, and when they were read. */
interface Rows {
  result: DatabaseQueryResult;
  query: DatabaseQuery;
  readAt: number;
}

/**
 * The rows of the last query. They stay while it, or another page of it, is read again, and when
 * that fails; another query starts from none.
 */
function useRows(onDenied: () => void) {
  const [rows, setRows] = useState<Rows | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  const last = useRef<DatabaseQuery | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  function clear() {
    request.current?.abort();
    request.current = null;
    last.current = null;
    setRunning(false);
    setRows(null);
    setError(null);
  }

  async function run(query: DatabaseQuery) {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    last.current = query;
    setRunning(true);
    try {
      const result = await queryDatabase(query, controller.signal);
      if (controller.signal.aborted) return;
      setRows({ result, query, readAt: Date.now() });
      setError(null);
    } catch (cause: unknown) {
      if (controller.signal.aborted) return;
      if (accessDenied(cause)) onDenied();
      else setError(getErrorMessage(cause));
    } finally {
      if (request.current === controller) request.current = null;
      if (!controller.signal.aborted) setRunning(false);
    }
  }

  const again = () => {
    if (last.current) void run(last.current);
  };
  return { rows, running, error, clear, run, again };
}

/** The bar of the query as wide, and wrapped, as it is with a table chosen. */
function BarOutline() {
  const control = 'h-8 !rounded-lg [@media(pointer:coarse)]:h-11';
  return (
    <div className={BAR}>
      <Bone className={`${control} ${TABLE_WIDTH}`} />
      <Bone className={`${control} w-20`} />
      <Bone className={`${control} w-14`} />
      <Bone className={`${control} w-24`} />
      <div className={`${BAR} ml-auto`}>
        <Bone className={`${control} w-24`} />
        <Bone className={`${control} w-14`} />
      </div>
    </div>
  );
}

export function DatabaseExplorer({
  onDenied,
  children,
}: {
  onDenied: () => void;
  /** What the page shows under the explorer, drawn once the explorer has its height. */
  children?: ReactNode;
}) {
  const read = useAdminRead(useAdminView(databaseTables), 0, onDenied);
  const tables = read.data?.tables ?? [];
  const loading = read.loading && !read.data;
  return (
    <div className={PAGE_STACK}>
      {read.data && read.error !== null && (
        <ListStale readAt={read.data.read_at} reason={read.error} onRetry={read.retry} />
      )}
      <Outlined
        name="admin:database"
        loading={loading}
        label="Loading database tables…"
        outline={<BarOutline />}
      >
        {read.data ? (
          <Tables tables={tables} onDenied={onDenied} />
        ) : (
          <RetryNotice
            layout="center"
            message="Could not load the tables."
            detail={read.error}
            label="Try again"
            onRetry={read.retry}
            className="py-10 text-sm"
          />
        )}
      </Outlined>
      <Below ready={!loading} className={PAGE_STACK}>
        {children}
      </Below>
    </div>
  );
}

function Tables({ tables, onDenied }: { tables: DatabaseTable[]; onDenied: () => void }) {
  const [chosen, setChosen] = useState('');
  const [draft, setDraft] = useState(NEW_DRAFT);
  const form = useRef<HTMLFormElement>(null);
  const { rows, running, error, clear, run, again } = useRows(onDenied);
  const table = tables.find(({ name }) => name === chosen) ?? tables[0];
  if (!table) {
    return (
      <EmptyState role="status" className="py-10 text-center text-sm">
        No tables are available to browse.
      </EmptyState>
    );
  }

  /** The rows on screen are of the query before. */
  const change = (next: Partial<QueryDraft>) => {
    clear();
    setDraft((current) => ({ ...current, ...next }));
  };
  function clearFilters() {
    change({ filters: [] });
    void run(queryOf(table, { ...draft, filters: [] }));
    // The button pressed goes away with the empty answer.
    form.current?.querySelector<HTMLElement>('[type=submit]')?.focus();
  }
  return (
    <div className="flex flex-col gap-3">
      <form
        ref={form}
        onSubmit={(event) => {
          event.preventDefault();
          void run(queryOf(table, draft));
        }}
      >
        <QueryBar
          tables={tables}
          table={table}
          draft={draft}
          running={running}
          onTable={(name) => {
            change({ ...NEW_DRAFT, limit: draft.limit });
            setChosen(name);
          }}
          onChange={change}
        />
      </form>
      {rows ? (
        <>
          {error !== null && (
            <ListStale readAt={rows.readAt} reason={error} busy={running} onRetry={again} />
          )}
          <QueryResults
            result={rows.result}
            waiting={running}
            filtered={Boolean(rows.query.filters?.length)}
            onClearFilters={clearFilters}
            onPage={(offset) => void run({ ...rows.query, offset })}
          />
        </>
      ) : (
        <NoRowsYet running={running} error={error} onRetry={again} />
      )}
    </div>
  );
}

/** In place of the rows until a query has brought some. */
function NoRowsYet({
  running,
  error,
  onRetry,
}: {
  running: boolean;
  error: string | null;
  onRetry: () => void;
}) {
  if (error !== null)
    return (
      <RetryNotice
        layout="center"
        message="Could not run the query."
        detail={error}
        label="Try again"
        busy={running}
        onRetry={onRetry}
        className="py-10 text-sm"
      />
    );
  if (running)
    return <LoadingLine className="py-10 text-center text-sm">Running query…</LoadingLine>;
  return (
    <EmptyState className="py-10 text-center text-sm">
      Choose filters and run a query to view rows.
    </EmptyState>
  );
}
