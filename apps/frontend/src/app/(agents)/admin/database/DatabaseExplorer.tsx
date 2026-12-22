import { useEffect, useRef, useState, type ReactNode } from 'react';
import {
  getDatabaseTables,
  queryDatabase,
  type DatabaseFilter,
  type DatabaseFilterOperator,
  type DatabaseQuery,
  type DatabaseQueryResult,
  type DatabaseTable,
} from '@/lib/api/adminDatabase';
import { Select } from '@/components/ui/Select';
import { getErrorMessage } from '@/lib/utils/errors';
import {
  DATA_ROW,
  DATA_TABLE,
  DATA_TD,
  DATA_TH,
  FINE_PRINT,
  PAGE_STACK,
  RemoveIcon,
  TABLE_SCROLL,
} from '../console';
import { Below, Bone, Outlined } from '../outlines';
import { accessDenied, BUTTON, ICON_BUTTON } from '../shared';

const INPUT = 'ui-input disabled:opacity-50';
const QUIET_BUTTON = 'ui-button ui-button-ghost text-secondary';
const BUILDER_ROW = 'flex flex-wrap items-start gap-2';
const ROW_CONTROLS = 'flex min-w-0 flex-1 flex-wrap items-start gap-2';
const ROW_NAME =
  'flex min-h-8 w-14 shrink-0 items-center text-sm text-secondary [@media(pointer:coarse)]:min-h-11';
const ERROR = 'text-sm text-status-error';
const MAX_OFFSET = 100_000;
const MAX_FILTERS = 12;
const OPERATORS: [DatabaseFilterOperator, string][] = [
  ['eq', 'Equals'],
  ['ne', 'Does not equal'],
  ['contains', 'Contains'],
  ['gt', 'Greater than'],
  ['gte', 'Greater than or equal'],
  ['lt', 'Less than'],
  ['lte', 'Less than or equal'],
  ['is_null', 'Is null'],
  ['is_not_null', 'Is not null'],
];
const TEXT_TYPES = new Set(['text', 'character varying', 'character']);
const ORDERED_TYPES = new Set([
  'smallint',
  'integer',
  'bigint',
  'real',
  'double precision',
  'numeric',
  'date',
  'timestamp with time zone',
  'timestamp without time zone',
]);

function operatorsFor(dataType: string) {
  return OPERATORS.filter(([operator]) => {
    if (operator === 'contains') return TEXT_TYPES.has(dataType);
    if (['gt', 'gte', 'lt', 'lte'].includes(operator)) return ORDERED_TYPES.has(dataType);
    return true;
  });
}

function valueHint(dataType: string | undefined): string | null {
  if (dataType === 'boolean') return 'Use true or false.';
  if (dataType === 'date') return 'Use an ISO date, e.g. 2026-10-10.';
  if (dataType === 'timestamp with time zone')
    return 'Use an ISO timestamp with a timezone, e.g. 2026-10-10T12:00:00Z.';
  if (dataType === 'timestamp without time zone')
    return 'Use an ISO timestamp without a timezone, e.g. 2026-10-10T12:00:00.';
  return null;
}

function needsValue(operator: DatabaseFilterOperator): boolean {
  return operator !== 'is_null' && operator !== 'is_not_null';
}

/** The query form's outline: its rows as tall, and wrapped, as they are with a table chosen. */
function BuilderOutline() {
  const control = 'h-8 !rounded-lg [@media(pointer:coarse)]:h-11';
  return (
    <div className={PAGE_STACK}>
      <div className="flex flex-col gap-2.5">
        <div className={BUILDER_ROW}>
          <span className="flex items-center gap-2">
            <span className={ROW_NAME}>Table</span>
            <Bone className={`${control} w-60`} />
          </span>
          <Bone className={`${control} w-36`} />
        </div>
        <div className="flex items-start gap-2">
          <span className={ROW_NAME}>Where</span>
          <div className={ROW_CONTROLS}>
            <Bone className={`${control} w-36`} />
            <Bone className={`${control} w-20`} />
          </div>
        </div>
        <div className="flex items-start gap-2">
          <span className={ROW_NAME}>Sort</span>
          <div className={ROW_CONTROLS}>
            <Bone className={`${control} w-32`} />
            <Bone className={`${control} w-28`} />
            <div className="ml-auto flex flex-wrap items-center gap-2">
              <Bone className={`${control} w-36`} />
              <Bone className={`${control} w-24`} />
            </div>
          </div>
        </div>
        <div className="flex flex-col gap-2 py-1">
          <Bone className="h-3 w-4/5" />
          <Bone className="h-3 w-2/5 xl:hidden" />
          <Bone className="h-3 w-1/4 sm:hidden" />
        </div>
      </div>
      <Bone className="my-1 h-3 w-64" />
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
  const [tables, setTables] = useState<DatabaseTable[]>([]);
  const [tableName, setTableName] = useState('');
  const [loadingTables, setLoadingTables] = useState(true);
  const [tablesError, setTablesError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [filters, setFilters] = useState<DatabaseFilter[]>([]);
  const [orderBy, setOrderBy] = useState('');
  const [direction, setDirection] = useState<'asc' | 'desc'>('asc');
  const [limit, setLimit] = useState(50);
  const [querying, setQuerying] = useState(false);
  const [queryError, setQueryError] = useState<string | null>(null);
  const [result, setResult] = useState<DatabaseQueryResult | null>(null);
  const [appliedQuery, setAppliedQuery] = useState<DatabaseQuery | null>(null);
  const request = useRef<AbortController | null>(null);
  const lastQuery = useRef<DatabaseQuery | null>(null);
  const table = tables.find((candidate) => candidate.name === tableName);

  useEffect(() => {
    const controller = new AbortController();
    setLoadingTables(true);
    setTablesError(null);
    void getDatabaseTables(controller.signal)
      .then((next) => {
        if (controller.signal.aborted) return;
        setTables(next.tables);
        setTableName(next.tables[0]?.name ?? '');
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        if (accessDenied(cause)) onDenied();
        else setTablesError(getErrorMessage(cause));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingTables(false);
      });
    return () => controller.abort();
  }, [onDenied, reload]);

  useEffect(() => () => request.current?.abort(), []);

  function clearResult() {
    request.current?.abort();
    request.current = null;
    lastQuery.current = null;
    setQuerying(false);
    setResult(null);
    setAppliedQuery(null);
    setQueryError(null);
  }

  function updateFilter(index: number, patch: Partial<DatabaseFilter>) {
    clearResult();
    setFilters((current) =>
      current.map((filter, position) => {
        if (position !== index) return filter;
        const next = { ...filter, ...patch };
        if (patch.column) {
          const column = table?.columns.find((candidate) => candidate.name === patch.column);
          if (
            column &&
            !operatorsFor(column.data_type).some(([operator]) => operator === next.operator)
          )
            next.operator = 'eq';
        }
        return next;
      }),
    );
  }

  async function runQuery(query: DatabaseQuery) {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    lastQuery.current = query;
    setQuerying(true);
    setQueryError(null);
    setResult(null);
    setAppliedQuery(null);
    try {
      const next = await queryDatabase(query, controller.signal);
      if (controller.signal.aborted) return;
      setResult(next);
      setAppliedQuery(query);
    } catch (cause: unknown) {
      if (controller.signal.aborted) return;
      if (accessDenied(cause)) onDenied();
      else setQueryError(getErrorMessage(cause));
    } finally {
      if (request.current === controller) request.current = null;
      if (!controller.signal.aborted) setQuerying(false);
    }
  }

  function submitQuery() {
    if (!table) return;
    void runQuery({
      table: table.name,
      filters: filters.map((filter) =>
        needsValue(filter.operator)
          ? { ...filter, value: filter.value ?? '' }
          : { column: filter.column, operator: filter.operator },
      ),
      order_by: orderBy || null,
      order_direction: direction,
      limit,
      offset: 0,
    });
  }

  return (
    <Explorer
      loading={loadingTables}
      error={tablesError}
      none={tables.length === 0}
      onRetry={() => setReload((n) => n + 1)}
      below={children}
    >
      {table && (
        <>
          <form
            className="flex flex-col gap-2.5"
            onSubmit={(event) => {
              event.preventDefault();
              submitQuery();
            }}
          >
            <div className={BUILDER_ROW}>
              <label className="flex items-center gap-2">
                <span className={ROW_NAME}>Table</span>
                <Select
                  className={`${INPUT} font-mono`}
                  value={tableName}
                  onValueChange={(next) => {
                    clearResult();
                    setTableName(next);
                    setFilters([]);
                    setOrderBy('');
                    setDirection('asc');
                  }}
                  options={tables.map((candidate) => ({
                    value: candidate.name,
                    label: candidate.name,
                  }))}
                />
              </label>
              <TableColumns table={table} />
            </div>
            <fieldset className="flex flex-col gap-2.5">
              <legend className="sr-only">Filters</legend>
              {filters.map((filter, index) => (
                <FilterFields
                  key={index}
                  table={table}
                  filter={filter}
                  index={index}
                  onChange={(patch) => updateFilter(index, patch)}
                  onRemove={() => {
                    clearResult();
                    setFilters((current) => current.filter((_, position) => position !== index));
                  }}
                />
              ))}
              <div className="flex items-start gap-2">
                <span className={ROW_NAME}>{filters.length === 0 ? 'Where' : ''}</span>
                <div className={ROW_CONTROLS}>
                  {filters.length === 0 && (
                    <p className="flex min-h-8 items-center text-xs text-secondary [@media(pointer:coarse)]:min-h-11">
                      No filters. Query all rows.
                    </p>
                  )}
                  <button
                    type="button"
                    className={QUIET_BUTTON}
                    disabled={table.columns.length === 0 || filters.length >= MAX_FILTERS}
                    onClick={() => {
                      clearResult();
                      setFilters((current) => [
                        ...current,
                        { column: table.columns[0].name, operator: 'eq', value: '' },
                      ]);
                    }}
                  >
                    Add filter
                  </button>
                </div>
              </div>
            </fieldset>
            <div className="flex items-start gap-2">
              <span className={ROW_NAME}>Sort</span>
              <div className={ROW_CONTROLS}>
                <label className="flex">
                  <span className="sr-only">Sort by</span>
                  <Select
                    className={INPUT}
                    value={orderBy}
                    onValueChange={(next) => {
                      clearResult();
                      setOrderBy(next);
                    }}
                    options={[
                      { value: '', label: 'Default order' },
                      ...table.columns.map((column) => ({
                        value: column.name,
                        label: column.name,
                      })),
                    ]}
                  />
                </label>
                <label className="flex">
                  <span className="sr-only">Sort direction</span>
                  <Select
                    className={INPUT}
                    value={direction}
                    disabled={!orderBy}
                    onValueChange={(next) => {
                      clearResult();
                      setDirection(next);
                    }}
                    options={[
                      { value: 'asc', label: 'Ascending' },
                      { value: 'desc', label: 'Descending' },
                    ]}
                  />
                </label>
                <div className="ml-auto flex flex-wrap items-center gap-2">
                  <label className="flex items-center gap-2 text-xs text-secondary">
                    Rows per page
                    <Select
                      className={INPUT}
                      value={String(limit)}
                      onValueChange={(next) => {
                        clearResult();
                        setLimit(Number(next));
                      }}
                      options={[25, 50, 100, 200].map((size) => ({
                        value: String(size),
                        label: String(size),
                      }))}
                    />
                  </label>
                  <button
                    type="submit"
                    disabled={querying}
                    className="ui-button ui-button-primary px-5"
                  >
                    Run query
                  </button>
                </div>
              </div>
            </div>
            <p className={FINE_PRINT}>
              Browse reviewed metadata columns and query rows with read-only filters. Sensitive
              content and credential fields are excluded. All filters must match.
            </p>
          </form>
          {querying && (
            <p role="status" className="text-sm text-secondary">
              Running query…
            </p>
          )}
          {queryError && (
            <div>
              <p role="alert" className={ERROR}>
                {queryError}
              </p>
              <button
                type="button"
                className={`${BUTTON} mt-3`}
                onClick={() => {
                  if (lastQuery.current) void runQuery(lastQuery.current);
                }}
              >
                Retry query
              </button>
            </div>
          )}
          {!result && !querying && !queryError && (
            <p className="text-sm text-secondary">Choose filters and run a query to view rows.</p>
          )}
          {result && appliedQuery && (
            <QueryResults
              result={result}
              previous={() =>
                void runQuery({
                  ...appliedQuery,
                  offset: Math.max(0, result.offset - result.limit),
                })
              }
              next={() => void runQuery({ ...appliedQuery, offset: result.offset + result.limit })}
            />
          )}
        </>
      )}
    </Explorer>
  );
}

/** The explorer's own states: its tables are being read, could not be, or there are none. */
function Explorer({
  loading,
  error,
  none,
  onRetry,
  below,
  children,
}: {
  loading: boolean;
  error: string | null;
  none: boolean;
  onRetry: () => void;
  below: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className={PAGE_STACK}>
      <h2 className="sr-only">Database explorer</h2>
      <Outlined
        name="admin:database"
        loading={loading}
        label="Loading database tables…"
        outline={<BuilderOutline />}
        className={PAGE_STACK}
      >
        {error && (
          <div>
            <p role="alert" className={ERROR}>
              {error}
            </p>
            <button type="button" className={`${BUTTON} mt-3`} onClick={onRetry}>
              Retry loading tables
            </button>
          </div>
        )}
        {!error && none && (
          <p role="status" className="text-sm text-secondary">
            No tables are available to browse.
          </p>
        )}
        {children}
      </Outlined>
      <Below ready={!loading} className={PAGE_STACK}>
        {below}
      </Below>
    </div>
  );
}

function TableColumns({ table }: { table: DatabaseTable }) {
  return (
    <details className="text-sm text-foreground [&[open]]:basis-full">
      <summary className="ui-focus-ring flex min-h-8 w-fit cursor-pointer items-center rounded px-2.5 text-secondary transition-colors hover:text-foreground [@media(pointer:coarse)]:min-h-11">
        Columns and types ({table.columns.length})
      </summary>
      <div className={`mt-1 ${TABLE_SCROLL}`}>
        <table className={DATA_TABLE}>
          <caption className="sr-only">Columns in {table.name}</caption>
          <thead>
            <tr>
              {['Column', 'Type', 'Nullable', 'Primary key'].map((name) => (
                <th key={name} scope="col" className={DATA_TH}>
                  {name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {table.columns.map((column) => (
              <tr key={column.name} className={DATA_ROW}>
                <th scope="row" className={`${DATA_TD} font-mono text-xs font-normal`}>
                  {column.name}
                </th>
                <td className={`${DATA_TD} font-mono text-xs`}>{column.data_type}</td>
                <td className={DATA_TD}>{column.nullable ? 'Yes' : 'No'}</td>
                <td className={DATA_TD}>
                  {table.primary_key.includes(column.name) ? 'Yes' : 'No'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

function FilterFields({
  table,
  filter,
  index,
  onChange,
  onRemove,
}: {
  table: DatabaseTable;
  filter: DatabaseFilter;
  index: number;
  onChange: (patch: Partial<DatabaseFilter>) => void;
  onRemove: () => void;
}) {
  const column = table.columns.find((candidate) => candidate.name === filter.column);
  const hint = valueHint(column?.data_type);
  return (
    <div className="flex items-start gap-2">
      <span className={ROW_NAME}>{index === 0 ? 'Where' : 'and'}</span>
      <div className={ROW_CONTROLS}>
        <label className="flex">
          <span className="sr-only">Column {index + 1}</span>
          <Select
            className={`${INPUT} font-mono`}
            value={filter.column}
            onValueChange={(next) => onChange({ column: next })}
            options={table.columns.map((candidate) => ({
              value: candidate.name,
              label: candidate.name,
            }))}
          />
        </label>
        <label className="flex">
          <span className="sr-only">Operator {index + 1}</span>
          <Select
            className={INPUT}
            value={filter.operator}
            onValueChange={(operator) => onChange({ operator })}
            options={operatorsFor(column?.data_type ?? '').map(([operator, name]) => ({
              value: operator,
              label: name,
            }))}
          />
        </label>
        {needsValue(filter.operator) && (
          <div className="min-w-0 flex-[0_1_14rem]">
            <label className="flex">
              <span className="sr-only">Value {index + 1}</span>
              <input
                className={`${INPUT} w-full font-mono`}
                value={filter.value ?? ''}
                onChange={(event) => onChange({ value: event.target.value })}
                placeholder="Value"
                aria-describedby={hint ? `database-filter-hint-${index}` : undefined}
              />
            </label>
            {hint && (
              <p id={`database-filter-hint-${index}`} className={`mt-1 ${FINE_PRINT}`}>
                {hint}
              </p>
            )}
          </div>
        )}
        <button
          type="button"
          className={ICON_BUTTON}
          aria-label={`Remove filter ${index + 1}`}
          title="Remove filter"
          onClick={onRemove}
        >
          <RemoveIcon className="h-4 w-4" />
        </button>
      </div>
    </div>
  );
}

function displayValue(value: unknown): string {
  if (value === null || value === undefined) return 'NULL';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

function QueryResults({
  result,
  previous,
  next,
}: {
  result: DatabaseQueryResult;
  previous: () => void;
  next: () => void;
}) {
  const atLimit = result.has_more && result.offset + result.limit > MAX_OFFSET;
  return (
    <div className="flex flex-col gap-3">
      {result.rows.length > 0 && (
        <div
          role="region"
          aria-label="Database query results"
          tabIndex={0}
          className={`ui-focus-ring ${TABLE_SCROLL}`}
        >
          <table className={DATA_TABLE}>
            <caption className="sr-only">Query results for {result.table}</caption>
            <thead>
              <tr>
                {result.columns.map((column) => (
                  <th key={column} scope="col" className={`${DATA_TH} font-mono`}>
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {result.rows.map((row, index) => (
                <tr key={index} className={DATA_ROW}>
                  {row.map((value, column) => (
                    <td
                      key={column}
                      className={`${DATA_TD} max-w-lg whitespace-pre-wrap break-words align-top font-mono text-xs ${
                        value === null || value === undefined ? 'text-secondary' : 'text-foreground'
                      }`}
                    >
                      {displayValue(value)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <p role="status" className="flex-1 text-sm text-secondary">
          {result.rows.length === 0
            ? 'No rows matched your query.'
            : `Rows ${result.offset + 1}–${result.offset + result.rows.length}`}{' '}
          · {result.elapsed_ms.toLocaleString('en-US', { maximumFractionDigits: 1 })} ms
        </p>
        <button type="button" className={BUTTON} disabled={result.offset === 0} onClick={previous}>
          Previous page
        </button>
        <button
          type="button"
          className={BUTTON}
          disabled={!result.has_more || atLimit}
          onClick={next}
        >
          Next page
        </button>
      </div>
      {atLimit && (
        <p className="text-sm text-status-warning">
          Pagination limit reached. Refine your filters to browse more matching rows.
        </p>
      )}
      <p className={FINE_PRINT}>
        Text cells are limited to {result.text_limit} characters; shortened values end with ….
      </p>
    </div>
  );
}
