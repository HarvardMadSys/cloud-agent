'use client';

import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import Link from 'next/link';
import { memo } from 'react';

import { getAdminRuns, type AdminRunFilters, type AdminRunsPage } from '@/lib/api/adminRuns';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { EmptyState } from '@/components/ui/EmptyState';
import { Bone } from '@/components/ui/Bone';
import {
  DATA_ROW,
  DATA_TABLE,
  DATA_TD,
  DATA_TH,
  NUMERIC,
  PINNED,
  PINNED_GROUND,
} from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';

import { RunStatus } from './RunStatus';
import { UserCell } from './UserCell';
import {
  runResourceCells,
  type ResourceCompleteness,
  type TurnResourceCells,
} from './presentTurnResources';
import { useAccounts } from '../accountNames';
import { useAdminView } from '../adminKept';
import { turns } from '../reads/activity';
import { serverTitle } from '../serverName';
import { RowRoom, useRowSteps } from '../rowSteps';
import { ago, LoadMore, number, timeTitle } from '../shared';
import { useCursorPages } from '../useCursorPages';

// The column set is fixed: this list is metadata only, so every cell maps to a
// field the runs endpoint already returns. Resources are three columns rather
// than one because "measured a little" and "measured nothing" must not read
// alike; process I/O is deliberately absent, since it belongs to the detail
// view and would widen the list past what a reader scans here. A turn's cell
// has its session's title as a second line; every other cell is one line, and
// what does not fit is in the cell's tooltip.
const COLUMNS = [
  { label: 'Turn', width: 300 },
  { label: 'User', width: 152 },
  { label: 'Status', width: 112 },
  { label: 'Agent / model', width: 232 },
  { label: 'Host', width: 112 },
  { label: 'Tool calls', width: 88 },
  { label: 'CPU', width: 136 },
  { label: 'Peak memory', width: 176 },
  { label: 'Resources', width: 136 },
  { label: 'Created', width: 96 },
] as const;

// Keep readable column widths instead of squeezing metrics into percentages.
const TABLE_WIDTH = COLUMNS.reduce((total, column) => total + column.width, 0);

//: The right-aligned columns: counts, measurements and the time.
const NUMERIC_COLUMNS = new Set(['Tool calls', 'CPU', 'Peak memory', 'Created']);

const SKELETON_ROWS = 6;

/**
 * The turn level of the Sessions tab: every matching turn, from every session,
 * newest first.
 *
 * The filters belong to the page, so switching between sessions and turns
 * keeps the selection; only what one row stands for changes.
 */
export function TurnResults({
  days,
  filters,
  refreshKey,
  onReading,
  onDenied,
  onUser,
}: {
  /** The length of a window that ends now, or null for a linked one. */
  days: number | null;
  filters: AdminRunFilters;
  refreshKey: number;
  onReading: (reading: boolean) => void;
  onDenied: () => void;
  /** Narrow the list to one user, from a row's user. */
  onUser: (userId: string) => void;
}) {
  const { page, loading, moreLoading, error, stale, loadMore, reload } = useCursorPages({
    first: useAdminView(turns, days, filters),
    refreshKey,
    next: (cursor, last, signal) =>
      getAdminRuns({ ...filters, since: last.since, until: last.until, cursor }, signal),
    merge: (previous, next) => ({ ...next, runs: [...previous.runs, ...next.runs] }),
    onDenied,
    onReading,
  });

  return (
    <>
      {error && (
        <RetryNotice
          className="text-sm"
          message={stale ? `${error} The rows below are from the previous read.` : error}
          label="Retry"
          onRetry={page && !stale ? undefined : reload}
        />
      )}
      {loading ? (
        <LoadingTable />
      ) : (
        page && (
          <>
            {page.runs.length === 0 ? (
              <EmptyRuns />
            ) : (
              <RunsTable runs={page.runs} user={filters.user_id} onUser={onUser} />
            )}
            {page.next_cursor && (
              <div className="flex">
                <LoadMore loading={moreLoading} onClick={() => void loadMore()}>
                  Load more turns
                </LoadMore>
              </div>
            )}
          </>
        )
      )}
    </>
  );
}

/** The repository's own name; the owner is the same for nearly every row. */
function repoName(repo: string | null): string {
  // A temporary workspace has no repository.
  if (repo === null) return 'Scratch';
  return repo.split('/').pop() || repo;
}

//: Why a turn has no title here. A title taken from the owner's prompt is
//: prompt text, which admin reads never return.
const UNTITLED =
  'Admin pages show a title only when the agent generated it or the owner set it, never one taken from the prompt.';

//: The turn stays in view beside the columns scrolled to, but on a phone, where it would leave
//: them no room.
const TURN_CELL = `${PINNED} max-lg:static max-lg:shadow-none`;

function RunsTable({
  runs,
  user,
  onUser,
}: {
  runs: AdminRunsPage['runs'];
  user: string | undefined;
  onUser: (userId: string) => void;
}) {
  const drawn = useRowSteps(runs.length);
  // Every row's user in one lookup, with the rows still to be drawn.
  useAccounts(runs.map((run) => run.user_id));
  const now = Date.now();
  return (
    <TableScroll label="Turns table" scrollbar="Scroll turns horizontally">
      <table className={`${DATA_TABLE} table-fixed`} style={{ minWidth: TABLE_WIDTH }}>
        <colgroup>
          {COLUMNS.map(({ label, width }) => (
            <col key={label} style={{ width }} />
          ))}
        </colgroup>
        <thead>
          <tr>
            {COLUMNS.map(({ label }) => (
              <th
                key={label}
                className={`${DATA_TH} ${NUMERIC_COLUMNS.has(label) ? 'text-right' : ''} ${
                  label === 'Turn' ? `${TURN_CELL} bg-surface` : ''
                }`}
                scope="col"
              >
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {runs.map((run, index) => (
            <TurnRow
              key={run.id}
              drawn={index < drawn}
              run={run}
              user={user}
              created={ago(run.created_at, now)}
              onUser={onUser}
            />
          ))}
        </tbody>
      </table>
    </TableScroll>
  );
}

function TurnRowView({
  drawn,
  run,
  user,
  created,
  onUser,
}: {
  drawn: boolean;
  run: AdminRunsPage['runs'][number];
  user: string | undefined;
  /** Said by the table, so that a row is drawn again when its words change and not otherwise. */
  created: string;
  onUser: (userId: string) => void;
}) {
  if (!drawn) {
    return (
      <tr className={`group ${DATA_ROW}`}>
        <RowRoom />
      </tr>
    );
  }
  // Derived from this row's own summary, never from a previous row's: a cell cannot survive a
  // filter or page change.
  const cells = runResourceCells(run.resource_summary);
  return (
    <tr className={`group ${DATA_ROW}`}>
      <th scope="row" className={`${DATA_TD} font-normal ${TURN_CELL} ${PINNED_GROUND}`}>
        <Link
          href={`/admin/runs/${encodeURIComponent(run.id)}`}
          title={run.id}
          className="ui-focus-ring rounded-sm font-medium text-foreground hover:underline"
        >
          Turn {run.turn_no}
        </Link>
        {/* The session's title and repository are the turn's second line. */}
        <span className="flex min-w-0 items-baseline gap-2 text-xs text-secondary">
          {run.title ? (
            <span className="min-w-0 truncate" title={run.title}>
              {run.title}
            </span>
          ) : (
            <span className="min-w-0 truncate" title={UNTITLED}>
              Untitled
            </span>
          )}
          {/* The repository gives way first, so a narrow table keeps titles. */}
          <span className="min-w-0 shrink-[4] truncate" title={run.repo ?? 'Scratch'}>
            {repoName(run.repo)}
          </span>
        </span>
      </th>
      <td className={DATA_TD}>
        <UserCell userId={run.user_id} filtered={user} onUser={onUser} />
      </td>
      <td className={`${DATA_TD} overflow-hidden whitespace-nowrap`}>
        <RunStatus state={run.state} />
      </td>
      <td className={DATA_TD}>
        <span className="block truncate text-secondary" title={`${run.runtime} · ${run.model}`}>
          {run.runtime} · {run.model}
        </span>
      </td>
      <td className={DATA_TD}>
        <RunHosts names={run.physical_hosts} hosts={run.hosts} />
      </td>
      <td className={`${DATA_TD} ${NUMERIC}`}>
        <span className="block truncate" title={number(run.tool_calls)}>
          {number(run.tool_calls)}
        </span>
      </td>
      {[cells.cpu, cells.memory].map((cell, index) => (
        <td key={COLUMNS[index + 6].label} className={`${DATA_TD} ${NUMERIC}`}>
          <span className="block truncate" title={cell.title ?? cell.text}>
            {cell.text}
          </span>
        </td>
      ))}
      <td className={`${DATA_TD} overflow-hidden whitespace-nowrap`}>
        <RunResourceState cells={cells} />
      </td>
      <td
        className={`${DATA_TD} ${NUMERIC} whitespace-nowrap text-muted`}
        title={timeTitle(run.created_at)}
      >
        {created}
      </td>
    </tr>
  );
}

/** Memoized for `useRowSteps`: a step draws only the rows it adds. */
const TurnRow = memo(TurnRowView);

//: One dot per resource completeness, before the word, like the status
//: column. "Not collected" keeps its word rather than a dash: a dash reads as
//: a zero, and no measurement is not a measured zero.
const RESOURCE_STATE_TONES: Record<ResourceCompleteness, StatusTone> = {
  complete: 'success',
  partial: 'warning',
  collecting: 'info',
  interrupted: 'warning',
  unavailable: 'neutral',
};

function RunResourceState({ cells }: { cells: TurnResourceCells }) {
  return (
    <span title={cells.state.title ?? cells.state.text}>
      <StatusText tone={RESOURCE_STATE_TONES[cells.completeness]}>{cells.state.text}</StatusText>
    </span>
  );
}

function LoadingTable() {
  return (
    <div className="overflow-hidden" role="status" aria-label="Loading turns">
      <span className="sr-only">Loading turns…</span>
      <div className="divide-y divide-border">
        {Array.from({ length: SKELETON_ROWS }, (_, row) => (
          <div key={row} className="flex items-center gap-5 px-3 py-3">
            <Bone className="h-3.5 w-1/4" />
            <Bone className="h-3.5 w-1/6" />
            <Bone className="h-3.5 w-16" />
            <Bone className="h-3.5 flex-1" />
            <Bone className="h-3.5 w-20" />
          </div>
        ))}
      </div>
    </div>
  );
}

function EmptyRuns() {
  return (
    <EmptyState>
      No turns match these filters. Widen the time window or adjust the filters.
    </EmptyState>
  );
}

/** The servers a turn ran on, named as the Servers page names them, host IDs on hover. */
function RunHosts({ names, hosts }: { names: string[]; hosts: string[] }) {
  return (
    <>
      {names.length > 0 ? (
        <div className="flex min-w-0 items-center gap-1" title={serverTitle(names, hosts)}>
          <span className="sr-only">{names.join(', ')}</span>
          <span aria-hidden className="min-w-0 truncate">
            {names[0]}
          </span>
          {names.length > 1 && (
            <span aria-hidden className="shrink-0 text-xs text-muted">
              +{names.length - 1}
            </span>
          )}
        </div>
      ) : (
        <span className="block truncate text-muted">Unassigned</span>
      )}
    </>
  );
}
