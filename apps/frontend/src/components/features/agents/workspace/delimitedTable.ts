/** Rows kept to show and sort. A preview's bytes are already capped, so all of them are counted. */
export const MAX_TABLE_ROWS = 5000;
/** Columns kept: one line of a few hundred thousand commas would otherwise freeze the page. */
export const MAX_TABLE_COLUMNS = 100;

export interface DelimitedTable {
  header: string[];
  /** At most `MAX_TABLE_ROWS`, each as many cells as `header`. */
  rows: string[][];
  rowCount: number;
  columnCount: number;
  /** The mark before a number's fraction. */
  decimal: '.' | ',';
}

/** A `.csv` is often written with semicolons where the comma is the decimal mark. */
function delimiterOf(text: string, path: string): string {
  if (/\.tsv$/i.test(path)) return '\t';
  const first = text.slice(0, text.indexOf('\n') >>> 0).replace(/"[^"]*"/g, '');
  if (first.includes(',')) return ',';
  return [';', '\t'].find((mark) => first.includes(mark)) ?? ',';
}

const DECIMAL_COMMA = /^\s*[-+]?(?:\d{1,3}(?:\.\d{3})+|\d+)?,\d+%?\s*$/;

/** A file with semicolons may still write its numbers with a point, so its cells decide. */
function decimalOf(delimiter: string, rows: string[][]): '.' | ',' {
  if (delimiter !== ';') return '.';
  return rows.some((row) => row.some((cell) => DECIMAL_COMMA.test(cell))) ? ',' : '.';
}

/** Each record of the text, as RFC 4180 reads it. A quote inside a bare field is a character. */
function* records(text: string, delimiter: string): Generator<string[]> {
  let at = 0;
  while (at < text.length) {
    const record: string[] = [];
    for (let ended = false; !ended; ) {
      let field = '';
      if (text[at] === '"') {
        at += 1;
        for (;;) {
          const close = text.indexOf('"', at);
          field += text.slice(at, close < 0 ? text.length : close);
          at = close < 0 ? text.length : close + 1;
          if (text[at] !== '"') break;
          field += '"';
          at += 1;
        }
      }
      const start = at;
      while (at < text.length && text[at] !== delimiter && text[at] !== '\n' && text[at] !== '\r')
        at += 1;
      record.push(field + text.slice(start, at));
      if (text[at] === delimiter) {
        at += 1;
        continue;
      }
      at += text[at] === '\r' && text[at + 1] === '\n' ? 2 : 1;
      ended = true;
    }
    yield record;
  }
}

/** The text as a table under its first line, or null where it has none. */
export function parseDelimited(source: string, path: string): DelimitedTable | null {
  const text = source.replace(/^\ufeff/, '');
  const rows: string[][] = [];
  let header: string[] | null = null;
  const delimiter = delimiterOf(text, path);
  let rowCount = 0;
  let columnCount = 0;
  for (const record of records(text, delimiter)) {
    // A blank line is no row.
    if (record.length === 1 && record[0] === '') continue;
    columnCount = Math.max(columnCount, record.length);
    const kept = record.slice(0, MAX_TABLE_COLUMNS);
    if (!header) {
      header = kept;
      continue;
    }
    rowCount += 1;
    if (rows.length < MAX_TABLE_ROWS) rows.push(kept);
  }
  if (!header) return null;
  // Rows past the kept ones may be the only ones this wide.
  const width = Math.min(columnCount, MAX_TABLE_COLUMNS);
  const padded = (cells: string[]) =>
    cells.length === width ? cells : [...cells, ...Array<string>(width - cells.length).fill('')];
  return {
    header: padded(header),
    rows: rows.map(padded),
    rowCount,
    columnCount,
    decimal: decimalOf(delimiter, rows),
  };
}

const NUMBER = /^[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)?(?:\.\d*)?(?:e[-+]?\d+)?%?$/i;
const MISSING = /^(?:|nan|na|n\/a|null|none)$/i;
const INFINITE = /^([-+]?)inf(?:inity)?$/i;

const SWAPPED: Record<string, string> = { ',': '.', '.': ',' };

function numberOf(cell: string, decimal: '.' | ','): number | null {
  const written = cell.trim();
  const text = decimal === ',' ? written.replace(/[.,]/g, (mark) => SWAPPED[mark]) : written;
  const infinite = INFINITE.exec(text);
  if (infinite) return infinite[1] === '-' ? -Infinity : Infinity;
  if (!NUMBER.test(text) || !/\d/.test(text)) return null;
  const value = Number(text.replace(/[,%]/g, ''));
  return Number.isNaN(value) ? null : value;
}

/** Which columns hold numbers and nothing else but missing values. */
export function numericColumns({
  header,
  rows,
  decimal,
}: Pick<DelimitedTable, 'header' | 'rows' | 'decimal'>): boolean[] {
  return header.map((_, column) => {
    let found = false;
    for (const row of rows) {
      if (numberOf(row[column], decimal) !== null) found = true;
      else if (!MISSING.test(row[column].trim())) return false;
    }
    return found;
  });
}

export interface TableSort {
  column: number;
  direction: 'asc' | 'desc';
}

const NUMERIC_COLLATOR = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });

/** The rows in the sort's order; those with no value there come last in either direction. */
export function sortedRows(
  { rows, decimal }: Pick<DelimitedTable, 'rows' | 'decimal'>,
  sort: TableSort | null,
  numeric: boolean,
): string[][] {
  if (!sort) return rows;
  const sign = sort.direction === 'asc' ? 1 : -1;
  const numbers = (a: string, b: string) => {
    const [left, right] = [numberOf(a, decimal) ?? 0, numberOf(b, decimal) ?? 0];
    return left === right ? 0 : left < right ? -1 : 1;
  };
  const compare = numeric ? numbers : NUMERIC_COLLATOR.compare;
  const missing = (cell: string) => (numeric ? MISSING.test(cell.trim()) : cell === '');
  const [empty, full] = [[] as string[][], [] as string[][]];
  for (const row of rows) (missing(row[sort.column]) ? empty : full).push(row);
  full.sort((a, b) => sign * compare(a[sort.column], b[sort.column]));
  return [...full, ...empty];
}
