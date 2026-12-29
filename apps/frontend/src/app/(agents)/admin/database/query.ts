// What a query over one table is made of.

import type {
  DatabaseFilter,
  DatabaseFilterOperator,
  DatabaseQuery,
  DatabaseTable,
} from '@/lib/api/adminDatabase';

export const MAX_FILTERS = 12;
export const ROWS_PER_PAGE = [25, 50, 100, 200];

export interface QueryDraft {
  filters: DatabaseFilter[];
  /** The table's own order while it is empty. */
  orderBy: string;
  direction: 'asc' | 'desc';
  limit: number;
}

export const NEW_DRAFT: QueryDraft = { filters: [], orderBy: '', direction: 'asc', limit: 50 };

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

/** Those that a column of this type can be compared by. */
export function operatorsFor(dataType: string) {
  return OPERATORS.filter(([operator]) => {
    if (operator === 'contains') return TEXT_TYPES.has(dataType);
    if (['gt', 'gte', 'lt', 'lte'].includes(operator)) return ORDERED_TYPES.has(dataType);
    return true;
  });
}

/** How a value of this type is written. */
export function valueHint(dataType: string | undefined): string | null {
  if (dataType === 'boolean') return 'Use true or false.';
  if (dataType === 'date') return 'Use an ISO date, e.g. 2026-10-10.';
  if (dataType === 'timestamp with time zone')
    return 'Use an ISO timestamp with a timezone, e.g. 2026-10-10T12:00:00Z.';
  if (dataType === 'timestamp without time zone')
    return 'Use an ISO timestamp without a timezone, e.g. 2026-10-10T12:00:00.';
  return null;
}

export function needsValue(operator: DatabaseFilterOperator): boolean {
  return operator !== 'is_null' && operator !== 'is_not_null';
}

/** Another column can take fewer operators than the one before. */
export function withColumn(filter: DatabaseFilter, table: DatabaseTable, name: string) {
  const column = table.columns.find((candidate) => candidate.name === name);
  const kept = column && operatorsFor(column.data_type).some(([key]) => key === filter.operator);
  return { ...filter, column: name, operator: kept ? filter.operator : ('eq' as const) };
}

export function queryOf(
  table: DatabaseTable,
  { filters, orderBy, direction, limit }: QueryDraft,
): DatabaseQuery {
  return {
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
  };
}
