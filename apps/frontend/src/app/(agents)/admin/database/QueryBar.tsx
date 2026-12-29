import {
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
  type Ref,
  type RefObject,
} from 'react';

import { Button } from '@/components/ui/Button';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH } from '@/components/ui/dataTable';
import { IconButton } from '@/components/ui/IconButton';
import { CloseIcon, PlusIcon } from '@/components/ui/icons';
import { Select } from '@/components/ui/Select';
import { TableScroll } from '@/components/ui/TableScroll';
import type { DatabaseFilter, DatabaseTable } from '@/lib/api/adminDatabase';

import { FINE_PRINT } from '../console';
import {
  MAX_FILTERS,
  needsValue,
  operatorsFor,
  ROWS_PER_PAGE,
  valueHint,
  withColumn,
  type QueryDraft,
} from './query';
import { EDGES } from './QueryResults';

const INPUT = 'ui-input';
export const BAR = 'flex flex-wrap items-center gap-2';
/** The table's own control. On a phone it has a row of its own. */
export const TABLE_WIDTH =
  'min-w-0 max-w-[280px] flex-[1_1_12.5rem] max-sm:max-w-none max-sm:basis-full';

const columnOptions = (table: DatabaseTable) =>
  table.columns.map(({ name }) => ({ value: name, label: name }));

/** The query over one table, and the columns the table has. It stands in a form. */
export function QueryBar({
  tables,
  table,
  draft,
  running,
  onTable,
  onChange,
}: {
  tables: DatabaseTable[];
  table: DatabaseTable;
  draft: QueryDraft;
  running: boolean;
  onTable: (name: string) => void;
  onChange: (change: Partial<QueryDraft>) => void;
}) {
  const [listed, setListed] = useState(false);
  const listId = useId();
  const { filters, orderBy, direction, limit } = draft;
  const first = table.columns[0]?.name;
  const addFilter = useRef<HTMLButtonElement>(null);
  const lastFilter = useRef<HTMLButtonElement>(null);
  const addSort = useRef<HTMLButtonElement>(null);
  const sort = useRef<HTMLButtonElement>(null);
  /**
   * What is pressed to add or remove a line goes away with it, or takes no more presses. The focus
   * goes to the first field of a new line, and back to the button from one that is removed.
   */
  const focusNext = useRef<RefObject<HTMLButtonElement | null> | null>(null);
  useEffect(() => {
    focusNext.current?.current?.focus();
    focusNext.current = null;
  }, [filters.length, orderBy]);
  function changeLines(change: Partial<QueryDraft>, focus: RefObject<HTMLButtonElement | null>) {
    focusNext.current = focus;
    onChange(change);
  }
  const setFilter = (index: number, next: DatabaseFilter) =>
    onChange({ filters: filters.map((filter, at) => (at === index ? next : filter)) });
  return (
    <div className="flex flex-col gap-3">
      <div className={BAR}>
        <label className={`flex ${TABLE_WIDTH}`}>
          <span className="sr-only">Table</span>
          <Select
            className={`${INPUT} w-full font-mono`}
            value={table.name}
            onValueChange={onTable}
            options={tables.map(({ name }) => ({ value: name, label: name }))}
          />
        </label>
        <Button
          ref={addFilter}
          look="ghost"
          size="sm"
          aria-label="Add filter"
          title={filters.length < MAX_FILTERS ? undefined : `At most ${MAX_FILTERS} filters`}
          disabled={!first || filters.length >= MAX_FILTERS}
          onClick={() =>
            changeLines(
              { filters: [...filters, { column: first, operator: 'eq', value: '' }] },
              lastFilter,
            )
          }
        >
          <PlusIcon size={14} />
          Filter
        </Button>
        <Button
          ref={addSort}
          look="ghost"
          size="sm"
          disabled={!first || orderBy !== ''}
          onClick={() => changeLines({ orderBy: table.primary_key[0] ?? first }, sort)}
        >
          Sort
        </Button>
        <Button
          look="ghost"
          size="sm"
          aria-expanded={listed}
          aria-controls={listId}
          onClick={() => setListed((open) => !open)}
        >
          Columns{' '}
          <span className="font-normal tabular-nums text-muted">{table.columns.length}</span>
        </Button>
        <div className={`${BAR} ml-auto`}>
          <label className="flex">
            <span className="sr-only">Rows per page</span>
            <Select
              className={INPUT}
              value={String(limit)}
              onValueChange={(next) => onChange({ limit: Number(next) })}
              options={ROWS_PER_PAGE.map((size) => ({
                value: String(size),
                label: `${size} rows`,
              }))}
            />
          </label>
          <Button type="submit" look="primary" busy={running} aria-label="Run query">
            Run
          </Button>
        </div>
      </div>
      {filters.length > 0 && (
        <fieldset className="flex flex-col gap-2">
          <legend className="sr-only">Filters</legend>
          {filters.map((filter, index) => (
            <FilterFields
              key={index}
              table={table}
              filter={filter}
              index={index}
              onChange={(next) => setFilter(index, next)}
              columnRef={index === filters.length - 1 ? lastFilter : undefined}
              onRemove={() =>
                changeLines({ filters: filters.filter((_, at) => at !== index) }, addFilter)
              }
            />
          ))}
        </fieldset>
      )}
      {orderBy !== '' && (
        <Condition
          name="Sort by"
          remove="Remove sorting"
          onRemove={() => changeLines({ orderBy: '', direction: 'asc' }, addSort)}
        >
          <label className="flex">
            <span className="sr-only">Sort by</span>
            <Select
              ref={sort}
              className={`${INPUT} font-mono`}
              value={orderBy}
              onValueChange={(next) => onChange({ orderBy: next })}
              options={columnOptions(table)}
            />
          </label>
          <label className="flex">
            <span className="sr-only">Sort direction</span>
            <Select
              className={INPUT}
              value={direction}
              onValueChange={(next) => onChange({ direction: next })}
              options={[
                { value: 'asc', label: 'Ascending' },
                { value: 'desc', label: 'Descending' },
              ]}
            />
          </label>
        </Condition>
      )}
      <div id={listId} hidden={!listed}>
        {listed && <Columns table={table} />}
      </div>
    </div>
  );
}

/** One part of the query on a line of its own, after the word that joins it to the others. */
function Condition({
  name,
  remove,
  onRemove,
  children,
}: {
  name: string;
  /** What its cross is called. */
  remove: string;
  onRemove: () => void;
  children: ReactNode;
}) {
  return (
    <div className="flex items-start gap-2">
      <span className="flex min-h-8 w-14 shrink-0 items-center text-[13px] text-secondary [@media(pointer:coarse)]:min-h-11">
        {name}
      </span>
      <div className="flex min-w-0 flex-wrap items-start gap-2 max-sm:flex-1">{children}</div>
      <IconButton label={remove} title={remove} onClick={onRemove}>
        <CloseIcon />
      </IconButton>
    </div>
  );
}

function Columns({ table }: { table: DatabaseTable }) {
  return (
    <TableScroll label={`Columns in ${table.name}`}>
      <table className={DATA_TABLE}>
        <caption className="sr-only">Columns in {table.name}</caption>
        <thead>
          <tr className={EDGES}>
            {['Column', 'Type', 'Nullable', 'Primary key'].map((name) => (
              <th key={name} scope="col" className={DATA_TH}>
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.columns.map((column) => (
            <tr key={column.name} className={`${DATA_ROW} ${EDGES}`}>
              <th scope="row" className={`${DATA_TD} font-mono text-xs font-normal`}>
                {column.name}
              </th>
              <td className={`${DATA_TD} font-mono text-xs`}>{column.data_type}</td>
              <td className={DATA_TD}>{column.nullable ? 'Yes' : 'No'}</td>
              <td className={DATA_TD}>{table.primary_key.includes(column.name) ? 'Yes' : 'No'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </TableScroll>
  );
}

function FilterFields({
  table,
  filter,
  index,
  columnRef,
  onChange,
  onRemove,
}: {
  table: DatabaseTable;
  filter: DatabaseFilter;
  index: number;
  columnRef?: Ref<HTMLButtonElement>;
  onChange: (filter: DatabaseFilter) => void;
  onRemove: () => void;
}) {
  const column = table.columns.find((candidate) => candidate.name === filter.column);
  const hint = valueHint(column?.data_type);
  return (
    <Condition
      name={index === 0 ? 'Where' : 'and'}
      remove={`Remove filter ${index + 1}`}
      onRemove={onRemove}
    >
      <label className="flex">
        <span className="sr-only">Column {index + 1}</span>
        <Select
          ref={columnRef}
          className={`${INPUT} font-mono`}
          value={filter.column}
          onValueChange={(next) => onChange(withColumn(filter, table, next))}
          options={columnOptions(table)}
        />
      </label>
      <label className="flex">
        <span className="sr-only">Operator {index + 1}</span>
        <Select
          className={INPUT}
          value={filter.operator}
          onValueChange={(operator) => onChange({ ...filter, operator })}
          options={operatorsFor(column?.data_type ?? '').map(([operator, name]) => ({
            value: operator,
            label: name,
          }))}
        />
      </label>
      {needsValue(filter.operator) && (
        <div className="w-56 min-w-0 max-sm:w-full">
          <label className="flex">
            <span className="sr-only">Value {index + 1}</span>
            <input
              className={`${INPUT} w-full font-mono`}
              value={filter.value ?? ''}
              onChange={(event) => onChange({ ...filter, value: event.target.value })}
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
    </Condition>
  );
}
