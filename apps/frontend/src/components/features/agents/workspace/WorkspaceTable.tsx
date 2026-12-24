'use client';

import { useMemo, useRef, useState } from 'react';

import { useLocale } from '@/components/providers';
import { SCROLL_AREA_BOTH, SCROLL_FOCUS } from '@/components/ui/ScrollArea';
import { ShowMore } from '@/components/ui/ShowMore';
import { SortMark } from '@/components/ui/SortMark';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';

import { numericColumns, sortedRows, type DelimitedTable, type TableSort } from './delimitedTable';

/** Rows drawn at a time; a phone takes seconds to lay out thousands. */
const DRAWN_ROWS = 500;

const EDGE = 'border-b border-r border-border';

/** Up, then down, then the file's own order. */
function nextSort(sort: TableSort | null, column: number): TableSort | null {
  if (sort?.column !== column) return { column, direction: 'asc' };
  return sort.direction === 'asc' ? { column, direction: 'desc' } : null;
}

/** A CSV or TSV file in a scroll of its own, so its header row and the file's bar both stay. */
export function WorkspaceTable({ name, table }: { name: string; table: DelimitedTable }) {
  const { locale, t } = useLocale();
  const [sort, setSort] = useState<TableSort | null>(null);
  const [drawn, setDrawn] = useState(DRAWN_ROWS);
  const body = useRef<HTMLTableSectionElement>(null);
  const numeric = useMemo(() => numericColumns(table), [table]);
  const rows = useMemo(
    () => sortedRows(table.rows, sort, sort !== null && numeric[sort.column]),
    [table, sort, numeric],
  );
  const count = (value: number) => value.toLocaleString(LOCALE_HTML_LANG[locale]);
  const { header, rowCount, columnCount } = table;
  const more = Math.min(rows.length - drawn, DRAWN_ROWS);
  return (
    <>
      <p className="flex shrink-0 flex-wrap gap-x-3 border-b border-border px-4 py-1.5 text-[12px] text-secondary">
        <span>
          {t(rowCount === 1 ? 'fileTable.rows.one' : 'fileTable.rows.other', {
            count: count(rowCount),
          })}
        </span>
        <span>
          {t(columnCount === 1 ? 'fileTable.columns.one' : 'fileTable.columns.other', {
            count: count(columnCount),
          })}
        </span>
        {rowCount > rows.length ? (
          <span>{t('fileTable.firstRows', { count: count(rows.length) })}</span>
        ) : null}
        {columnCount > header.length ? (
          <span>{t('fileTable.firstColumns', { count: count(header.length) })}</span>
        ) : null}
      </p>
      <div
        role="region"
        aria-label={t('fileTable.label', { name })}
        tabIndex={0}
        className={`min-h-0 flex-1 ${SCROLL_AREA_BOTH} ${SCROLL_FOCUS}`}
      >
        <table className="w-max min-w-full border-separate border-spacing-0 text-left text-[13px] leading-5">
          <thead>
            <tr>
              {header.map((title, column) => {
                const label = title.trim() || t('fileTable.column', { number: column + 1 });
                const direction = sort?.column === column ? sort.direction : undefined;
                return (
                  <th
                    key={column}
                    scope="col"
                    aria-sort={direction && (direction === 'asc' ? 'ascending' : 'descending')}
                    className={`sticky top-0 z-[1] bg-surface-muted p-0 font-medium ${EDGE}`}
                  >
                    <button
                      type="button"
                      onClick={() => setSort(nextSort(sort, column))}
                      className={`ui-focus-ring flex min-h-8 w-full items-center gap-1.5 px-3 py-1 -outline-offset-2 transition-colors hover:bg-surface-hover [@media(pointer:coarse)]:min-h-11 ${
                        numeric[column] ? 'justify-end text-right' : 'text-left'
                      }`}
                    >
                      <span className="max-w-[20rem] break-words">{label}</span>
                      <SortMark direction={direction} />
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody ref={body}>
            {rows.slice(0, drawn).map((row, index) => (
              <tr key={index} className="hover:bg-surface-muted/50">
                {row.map((cell, column) => (
                  <td
                    key={column}
                    className={`px-3 py-1 align-top ${EDGE} ${
                      numeric[column] ? 'text-right tabular-nums' : ''
                    }`}
                  >
                    {/* A cell's own maximum width is not dependable; its content's is. */}
                    <div className="max-w-[24rem] whitespace-pre-wrap break-words">{cell}</div>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {more > 0 ? (
          <div className="sticky left-0 w-fit px-4 py-3">
            <ShowMore look="button" list={body} onClick={() => setDrawn(drawn + DRAWN_ROWS)}>
              {t(more === 1 ? 'fileTable.showMore.one' : 'fileTable.showMore.other', {
                count: count(more),
              })}
            </ShowMore>
          </div>
        ) : null}
      </div>
    </>
  );
}
