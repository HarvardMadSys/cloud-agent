'use client';

import Link from 'next/link';
import { memo, useRef, useState, type MouseEvent, type ReactNode } from 'react';
import { About } from '@/components/ui/About';
import { Bone } from '@/components/ui/Bone';
import { Button } from '@/components/ui/Button';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH } from '@/components/ui/dataTable';
import { EmptyState } from '@/components/ui/EmptyState';
import { Outlined } from '@/components/ui/Outlined';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { SortMark } from '@/components/ui/SortMark';
import { FOLDS, type ListFold } from './listFolds';
import { ROW_OPENER, useRowKeys, useRowWalk } from './listKeyboard';
import { useListWords } from './listWords';
import {
  rememberRow,
  rowToReturnTo,
  useOpenedRow,
  useReturnToRow,
  type OpenedRow,
} from './openedRow';
import { RowRoom, useRowSteps } from './rowSteps';

export interface ListColumn<Row> {
  key: string;
  label: string;
  /** The heading is for screen readers alone, as over a row's menu. */
  labelHidden?: boolean;
  /** What its values are of, behind an (i) after the heading. */
  hint?: string;
  /** Where the column goes. Its value then stands under the row's name, or in its detail. */
  folds?: ListFold;
  /**
   * The class of its width, and of its width in a narrower list. Every column has one but the
   * first, which takes what is left: the outline and the rows then line up, whatever is in them.
   */
  width?: string;
  /** Its values stand at the far edge, as numbers and times do. */
  end?: boolean;
  /** The heading sorts the list by it. */
  sorts?: boolean;
  /** Pass a stable function: a row is drawn again when it changes. */
  cell: (row: Row) => ReactNode;
  /** The widths of its grey bars while the list is read, one for each line. */
  bones?: readonly string[];
}

export interface ListSort {
  key: string;
  direction: 'asc' | 'desc';
  onSort: (key: string) => void;
}

export interface TickedRows<Row> {
  /** The keys of the rows that are ticked. */
  ticked: ReadonlySet<string>;
  onTick: (keys: string[], ticked: boolean) => void;
  /** Names a row's box. */
  name: (row: Row) => string;
  /** The boxes wait while something is done with the rows. */
  busy?: boolean;
}

/** The interactive parts of a row, whose clicks are their own, and what opens over it. */
const OWN_CLICKS =
  'a, button, input, textarea, select, label, [role="combobox"], [role="menu"], [role="dialog"], [data-account-card]';

const EDGES = '[&>*:first-child]:pl-0 [&>*:last-child]:pr-0';
const FIRST_LINE = 'flex h-5 items-center';
const LATER_LINE = 'mt-0.5 flex h-4 items-center';

const columnClass = ({ folds, end }: ListColumn<never>) =>
  `${folds ? FOLDS[folds] : ''} ${end ? 'text-right tabular-nums' : ''}`;

/** A click anywhere on a row does what its name does, with the keys that open a link elsewhere. */
function openRow(event: MouseEvent<HTMLElement>) {
  if (!(event.target instanceof Element) || event.target.closest(OWN_CLICKS)) return;
  if (window.getSelection()?.toString()) return;
  const { ctrlKey, metaKey, shiftKey } = event;
  const opener = event.target.closest('tr')?.querySelector<HTMLElement>(`[${ROW_OPENER}]`);
  // As after a press on the name itself, so that a drawer gives the focus back to it.
  opener?.focus({ preventScroll: true });
  opener?.dispatchEvent(
    new window.MouseEvent('click', { bubbles: true, cancelable: true, ctrlKey, metaKey, shiftKey }),
  );
}

/**
 * The name of a row, which opens it: with `href` a page of its own, with `onOpen` a drawer.
 * `reach` gives it a finger's height, over the quiet line below. Leave it out where that line has a
 * link of its own.
 */
export function RowName({
  href,
  onOpen,
  reach = false,
  name,
  children,
}: {
  reach?: boolean;
  /** Said in place of the words, where other rows have the same ones. It starts with them. */
  name?: string;
  children: ReactNode;
} & ({ href: string; onOpen?: undefined } | { onOpen: () => void; href?: undefined })) {
  const look = {
    [ROW_OPENER]: '',
    'aria-label': name,
    className: `ui-focus-ring max-w-full rounded text-left font-medium text-foreground transition-colors duration-fast group-hover/row:text-accent ${reach ? 'relative [@media(pointer:coarse)]:-my-3 [@media(pointer:coarse)]:py-3' : ''}`,
  };
  return href === undefined ? (
    <button {...look} type="button" onClick={onOpen}>
      {children}
    </button>
  ) : (
    <Link {...look} href={href}>
      {children}
    </Link>
  );
}

/** The second line of a row, in smaller and quieter type. */
export function RowLine({ className = '', children }: { className?: string; children: ReactNode }) {
  return (
    <span className={`mt-0.5 block text-xs font-normal leading-4 text-muted ${className}`}>
      {children}
    </span>
  );
}

function Heading<Row>({ column, sort }: { column: ListColumn<Row>; sort?: ListSort }) {
  const { key, label, labelHidden, hint, sorts, width = '' } = column;
  const direction = sort?.key === key ? sort.direction : undefined;
  return (
    <th
      scope="col"
      // The (i) is not part of the name that a screen reader says with each cell.
      aria-label={hint ? label : undefined}
      aria-sort={direction && (direction === 'asc' ? 'ascending' : 'descending')}
      className={`${DATA_TH} ${width} ${columnClass(column)}`}
    >
      {sorts && sort ? (
        <button
          type="button"
          onClick={() => sort.onSort(key)}
          className="ui-focus-ring inline-flex items-center gap-1 rounded py-1 transition-colors hover:text-foreground [@media(pointer:coarse)]:-my-2.5 [@media(pointer:coarse)]:py-3.5"
        >
          {label}
          <SortMark direction={direction} />
        </button>
      ) : (
        <span className={labelHidden ? 'sr-only' : undefined}>{label}</span>
      )}
      {hint ? (
        // No taller than the words, so that these stay level with the other headings.
        <About name={label} className="-my-1">
          {hint}
        </About>
      ) : null}
    </th>
  );
}

const TICK = 'relative w-9 [@media(pointer:coarse)]:w-11';
/** It fills its cell: a press beside the box would open the row. */
const Tick = (props: {
  label: string;
  checked: boolean;
  mixed?: boolean;
  disabled?: boolean;
  /** In the heading, which is less high than a finger needs: it reaches into the gap above. */
  inHead?: boolean;
  onChange: (checked: boolean) => void;
}) => (
  <label
    className={`absolute inset-0 flex items-center ${props.inHead ? '[@media(pointer:coarse)]:-top-2.5 [@media(pointer:coarse)]:pt-2.5' : ''}`}
  >
    <input
      type="checkbox"
      aria-label={props.label}
      checked={props.checked}
      disabled={props.disabled}
      ref={(input) => {
        if (input) input.indeterminate = props.mixed === true;
      }}
      onChange={(event) => props.onChange(event.target.checked)}
      className="h-4 w-4"
    />
  </label>
);

function OutlineRows<Row>({
  columns,
  count,
  ticks,
}: {
  columns: ListColumn<Row>[];
  count: number;
  ticks: boolean;
}) {
  return (
    <>
      {Array.from({ length: count }, (_, row) => (
        // As in `DATA_ROW`, the last one has no hairline.
        <tr key={row} className={`${EDGES} [&:last-child>*]:border-b-0`}>
          {ticks ? <td className={DATA_TD} /> : null}
          {columns.map((column, at) => (
            <td key={column.key} className={`${DATA_TD} ${columnClass(column)}`}>
              {(column.bones ?? (at ? ['w-14'] : ['w-32', 'w-20'])).map((width, line) => (
                <span
                  key={line}
                  className={`${line ? LATER_LINE : FIRST_LINE} ${column.end ? 'justify-end' : ''}`}
                >
                  <Bone className={`max-w-full ${line ? 'h-2' : 'h-2.5'} ${width}`} />
                </span>
              ))}
            </td>
          ))}
        </tr>
      ))}
    </>
  );
}

function CellsOf<Row>({ row, columns }: { row: Row; columns: ListColumn<Row>[] }) {
  return (
    <>
      {columns.map((column, at) => {
        const className = `${DATA_TD} [overflow-wrap:anywhere] ${columnClass(column)}`;
        return at === 0 ? (
          <th key={column.key} scope="row" className={`${className} font-normal`}>
            {column.cell(row)}
          </th>
        ) : (
          <td key={column.key} className={className}>
            {column.cell(row)}
          </td>
        );
      })}
    </>
  );
}
const Cells = memo(CellsOf) as typeof CellsOf;

interface TableProps<Row> {
  /** The page and list, for `useSkeleton` and `rowOpener`. */
  name: string;
  /** What the table is of, for a screen reader. */
  label: string;
  /**
   * Pass the same array each time, from the module or `useMemo`: another one draws every row
   * again.
   */
  columns: ListColumn<Row>[];
  rowKey: (row: Row) => string;
  /** The row whose detail is open. */
  open?: string | null;
  /** Shows another row in the open drawer, for `j` and `k`. */
  onWalk?: (key: string) => void;
  sort?: ListSort;
  ticks?: TickedRows<Row>;
  /** For rows read page by page: how many pages there are after the first, and if more follow. */
  pages?: { later: number; hasMore: boolean };
}

function Head<Row>({
  columns,
  rows,
  rowKey,
  sort,
  ticks,
}: Pick<TableProps<Row>, 'columns' | 'rowKey' | 'sort' | 'ticks'> & { rows: Row[] }) {
  const words = useListWords();
  const count = ticks ? rows.filter((row) => ticks.ticked.has(rowKey(row))).length : 0;
  return (
    <thead>
      <tr className={EDGES}>
        {ticks ? (
          <th scope="col" className={`${DATA_TH} ${TICK} [@media(pointer:coarse)]:h-[45px]`}>
            <Tick
              inHead
              label={words.selectAll}
              checked={count > 0 && count === rows.length}
              mixed={count > 0 && count < rows.length}
              disabled={ticks.busy || rows.length === 0}
              onChange={(ticked) => ticks.onTick(rows.map(rowKey), ticked)}
            />
          </th>
        ) : null}
        {columns.map((column) => (
          <Heading key={column.key} column={column} sort={sort} />
        ))}
      </tr>
    </thead>
  );
}

/**
 * Counts the sets of rows shown one after another. Rows that share one with those before them, as
 * after a refresh or with more of them, are the same set: the rows that stay must not blink.
 */
function useRowSet<Row>(rows: Row[], rowKey: (row: Row) => string): number {
  const [last, setLast] = useState({ rows, set: 0 });
  if (last.rows === rows) return last.set;
  const before = new Set(last.rows.map(rowKey));
  const set = rows.some((row) => before.has(rowKey(row))) ? last.set : last.set + 1;
  setLast({ rows, set });
  return set;
}

function Rows<Row>({
  name,
  label,
  columns,
  rows,
  rowKey,
  open,
  onWalk,
  sort,
  ticks,
  pages,
  opened,
  waiting,
}: TableProps<Row> & {
  name: string;
  /** The row to return to. */
  opened: OpenedRow | null;
  rows: Row[];
  /** Other rows are on their way. */
  waiting: boolean;
}) {
  const words = useListWords();
  const table = useRef<HTMLTableElement>(null);
  const returned = rowToReturnTo(rows.map(rowKey), opened, !pages?.hasMore);
  const drawn = useRowSteps(rows.length, useRowSet(rows, rowKey), returned);
  useReturnToRow(table, opened, !pages?.hasMore);
  useRowKeys(table);
  useRowWalk(rows.map(rowKey), open, onWalk);
  return (
    <table
      ref={table}
      data-list={name}
      aria-label={label}
      aria-busy={waiting || undefined}
      className={`${DATA_TABLE} table-fixed transition-opacity duration-fast ${waiting ? 'pointer-events-none opacity-50' : ''}`}
    >
      <Head columns={columns} rows={rows} rowKey={rowKey} sort={sort} ticks={ticks} />
      {/* The row's name is the control; a press on the row beside it does the same. */}
      <tbody
        onClickCapture={(event) => rememberRow(event, { list: name, later: pages?.later ?? 0 })}
        onClick={openRow}
      >
        {rows.map((row, at) => {
          const key = rowKey(row);
          return (
            <tr
              key={key}
              data-row={key}
              data-open={key === open || undefined}
              className={`group/row ${DATA_ROW} ${EDGES} has-[[data-row-opener]:focus-visible]:bg-surface-muted has-[[data-row-opener]]:cursor-pointer data-[open]:bg-surface-muted`}
            >
              {at >= drawn ? (
                <RowRoom />
              ) : (
                <>
                  {ticks ? (
                    <td className={`${DATA_TD} relative`}>
                      <Tick
                        label={words.select(ticks.name(row))}
                        checked={ticks.ticked.has(key)}
                        disabled={ticks.busy}
                        onChange={(ticked) => ticks.onTick([key], ticked)}
                      />
                    </td>
                  ) : null}
                  <Cells row={row} columns={columns} />
                </>
              )}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

interface ListTableProps<Row> extends TableProps<Row> {
  /** What the rows are, such as `entries`. */
  what: string;
  /** Null until they are read, for each search and filter anew. */
  rows: Row[] | null;
  loading: boolean;
  /** How many grey rows stand for them. For a list whose length is known, so that nothing moves. */
  outlineRows?: number;
  /** Why they could not be read. Beside rows from before, `ListStale` says it over them. */
  error?: string | null;
  onRetry?: () => void;
  /** Whether a search, a view or a filter leaves some out. */
  filtered?: boolean;
  onClearFilters?: () => void;
  /** What stands in place of rows where there are none at all: one line, and what to do next. */
  empty: ReactNode;
  /** Where else something matches, for where nothing does here. */
  elsewhere?: ReactNode;
  /** Under the rows, or what stands in their place: the way to more of them, or to other pages. */
  more?: ReactNode;
}

function NoRows({
  what,
  filtered,
  onClearFilters,
  empty,
  elsewhere,
  opened,
}: Pick<ListTableProps<never>, 'what' | 'filtered' | 'onClearFilters' | 'empty' | 'elsewhere'> & {
  /** The row that was the only one. */
  opened: OpenedRow | null;
}) {
  const words = useListWords();
  const place = useRef<HTMLDivElement>(null);
  useReturnToRow(place, opened, true);
  return (
    <div ref={place}>
      <EmptyState as="div" className="flex flex-col items-center gap-3 py-10 text-sm">
        {filtered ? <p role="status">{words.noMatch(what)}</p> : empty}
        {filtered ? elsewhere : null}
        {filtered && onClearFilters ? (
          <Button onClick={onClearFilters}>{words.clearFilters}</Button>
        ) : null}
      </EmptyState>
    </div>
  );
}

/**
 * The rows of a list, one line between them and no frame, or what stands in their place: grey bars
 * while they are first read, why they could not be, that nothing matches, or that there are none.
 * While other rows are read, as after another filter, the ones on screen stay, dimmed.
 */
export function ListTable<Row>({
  name,
  what,
  rows,
  loading,
  outlineRows = 8,
  error = null,
  onRetry,
  filtered = false,
  onClearFilters,
  empty,
  elsewhere,
  more,
  ...table
}: ListTableProps<Row>) {
  const words = useListWords();
  const opened = useOpenedRow(name);
  const [last, setLast] = useState(rows);
  if (rows && rows !== last) setLast(rows);
  const waiting = rows === null && loading && Boolean(last?.length);
  const shown = waiting ? last : rows;
  let body: ReactNode = null;
  if (shown?.length)
    body = (
      <>
        {waiting ? (
          <p role="status" className="sr-only">
            {words.loading(what)}
          </p>
        ) : null}
        <Rows {...table} {...{ name, opened, waiting }} rows={shown} />
      </>
    );
  else if (shown)
    body = <NoRows {...{ what, filtered, onClearFilters, empty, elsewhere, opened }} />;
  const reading = loading && shown === null;
  const list = (
    <Outlined
      name={name}
      loading={reading}
      label={words.loading(what)}
      outline={
        <table className={`${DATA_TABLE} table-fixed`}>
          <Head columns={table.columns} rows={[]} rowKey={table.rowKey} ticks={table.ticks} />
          <tbody>
            <OutlineRows
              columns={table.columns}
              count={outlineRows}
              ticks={table.ticks !== undefined}
            />
          </tbody>
        </table>
      }
    >
      {body}
    </Outlined>
  );
  return (
    <>
      {shown === null && error !== null ? (
        <RetryNotice
          layout="center"
          className="py-10 text-sm"
          message={words.failed(what)}
          detail={error}
          label={words.retry}
          onRetry={onRetry}
        />
      ) : (
        list
      )}
      {reading ? null : more}
    </>
  );
}
