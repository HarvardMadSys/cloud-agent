import { About } from '@/components/ui/About';
import { Button } from '@/components/ui/Button';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH } from '@/components/ui/dataTable';
import { EmptyState } from '@/components/ui/EmptyState';
import { TableScroll } from '@/components/ui/TableScroll';
import type { DatabaseQueryResult } from '@/lib/api/adminDatabase';

import { number } from '../shared';

const MAX_OFFSET = 100_000;
/** A table without a frame starts and ends in line with the page. */
export const EDGES = '[&>*:first-child]:pl-0 [&>*:last-child]:pr-0';

/** Up to here a value stays on one line: an id or a time is not broken in the middle. */
const ONE_LINE = 40;

function displayValue(value: unknown): string {
  if (value === null || value === undefined) return 'NULL';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

/** `Rows 1–50`, or how many there are in all once the last of them is here. */
function rowsShown({ offset, rows, has_more }: DatabaseQueryResult): string {
  const last = offset + rows.length;
  if (offset === 0 && !has_more) return `${number(last)} row${last === 1 ? '' : 's'}`;
  const range = `Rows ${number(offset + 1)}–${number(last)}`;
  return has_more ? range : `${range} of ${number(last)}`;
}

export function QueryResults({
  result,
  waiting,
  filtered,
  onClearFilters,
  onPage,
}: {
  result: DatabaseQueryResult;
  /** They are being read again, or another page is. */
  waiting: boolean;
  filtered: boolean;
  onClearFilters: () => void;
  onPage: (offset: number) => void;
}) {
  const { offset, limit, rows, has_more: more } = result;
  const atLimit = more && offset + limit > MAX_OFFSET;
  const none = rows.length === 0;
  return (
    <div
      aria-busy={waiting || undefined}
      className={`flex flex-col gap-3 transition-opacity duration-fast ${waiting ? 'opacity-50' : ''}`}
    >
      {none ? (
        <EmptyState as="div" className="flex flex-col items-center gap-3 py-10 text-sm">
          <p>No rows matched your query.</p>
          {filtered && <Button onClick={onClearFilters}>Clear filters</Button>}
        </EmptyState>
      ) : (
        <RowsTable result={result} />
      )}
      <div className="flex min-h-8 flex-wrap items-center gap-x-4 gap-y-2 text-[13px] tabular-nums text-secondary">
        {!none && (
          <div className="flex items-center gap-1">
            <p role="status">{rowsShown(result)}</p>
            <About name="the rows">
              A text of more than {result.text_limit} characters is cut and ends with ….
            </About>
          </div>
        )}
        <div className="ml-auto flex items-center gap-2">
          <span>{result.elapsed_ms.toLocaleString('en-US', { maximumFractionDigits: 1 })} ms</span>
          {(offset > 0 || more) && (
            <>
              <Button
                size="sm"
                aria-label="Previous page"
                disabled={offset === 0}
                held={waiting}
                onClick={() => onPage(Math.max(0, offset - limit))}
              >
                Previous
              </Button>
              <Button
                size="sm"
                aria-label="Next page"
                disabled={!more || atLimit}
                held={waiting}
                onClick={() => onPage(offset + limit)}
              >
                Next
              </Button>
            </>
          )}
        </div>
      </div>
      {atLimit && (
        <p className="text-sm text-status-warning">
          Pagination limit reached. Refine your filters to browse more matching rows.
        </p>
      )}
    </div>
  );
}

function RowsTable({ result }: { result: DatabaseQueryResult }) {
  return (
    <TableScroll label="Database query results">
      <table className={DATA_TABLE}>
        <caption className="sr-only">Query results for {result.table}</caption>
        <thead>
          <tr className={EDGES}>
            {result.columns.map((column) => (
              <th key={column} scope="col" className={`${DATA_TH} font-mono`}>
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {result.rows.map((row, index) => (
            <tr key={index} className={`${DATA_ROW} ${EDGES}`}>
              {row.map((value, column) => (
                <ValueCell key={column} value={value} />
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </TableScroll>
  );
}

function ValueCell({ value }: { value: unknown }) {
  const text = displayValue(value);
  const lines =
    text.length > ONE_LINE ? 'min-w-80 max-w-lg whitespace-pre-wrap break-words' : 'whitespace-pre';
  const ink = value === null || value === undefined ? 'text-secondary' : 'text-foreground';
  return <td className={`${DATA_TD} font-mono text-xs leading-5 ${lines} ${ink}`}>{text}</td>;
}
