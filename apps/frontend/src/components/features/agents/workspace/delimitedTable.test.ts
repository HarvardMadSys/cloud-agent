import { describe, expect, it } from 'vitest';

import {
  MAX_TABLE_COLUMNS,
  MAX_TABLE_ROWS,
  numericColumns,
  parseDelimited,
  sortedRows,
} from './delimitedTable';

describe('a delimited file', () => {
  it('reads quoted fields with commas, quotes and line breaks in them', () => {
    expect(
      parseDelimited(
        '\ufeffname,note\r\n"Doe, J","said ""hi""\nand left"\r\nx,5" pipe\r\n',
        'a.csv',
      ),
    ).toEqual({
      header: ['name', 'note'],
      rows: [
        ['Doe, J', 'said "hi"\nand left'],
        ['x', '5" pipe'],
      ],
      rowCount: 2,
      columnCount: 2,
      decimal: '.',
    });
  });

  it('keeps empty fields, fills short rows and skips blank lines', () => {
    expect(parseDelimited('a,b,c\n1,,\n\n2\n,,3', 'a.csv')?.rows).toEqual([
      ['1', '', ''],
      ['2', '', ''],
      ['', '', '3'],
    ]);
  });

  it('gives a row wider than the header columns of its own', () => {
    expect(parseDelimited('a\n1,2', 'a.csv')).toMatchObject({
      header: ['a', ''],
      rows: [['1', '2']],
      columnCount: 2,
    });
  });

  it('separates by tab in a TSV, and by semicolon where the header has no comma', () => {
    expect(parseDelimited('a,b\tc\n1\t2', 'a.tsv')?.header).toEqual(['a,b', 'c']);
    expect(parseDelimited('a;b\n1,5;2', 'a.csv')?.rows).toEqual([['1,5', '2']]);
    expect(parseDelimited('"a;b",c\n1,2', 'a.csv')?.header).toEqual(['a;b', 'c']);
  });

  it('ends an unclosed quote with the file', () => {
    expect(parseDelimited('a\n"open,\n1', 'a.csv')?.rows).toEqual([['open,\n1']]);
  });

  it('is no table without a line', () => {
    expect(parseDelimited('', 'a.csv')).toBeNull();
    expect(parseDelimited('\n\n', 'a.csv')).toBeNull();
  });

  it('counts every row and column but keeps a bounded part of them', () => {
    const long = parseDelimited(`n\n${'1\n'.repeat(MAX_TABLE_ROWS + 7)}`, 'a.csv');
    expect(long?.rowCount).toBe(MAX_TABLE_ROWS + 7);
    expect(long?.rows).toHaveLength(MAX_TABLE_ROWS);
    const wide = parseDelimited(`${','.repeat(300)}\n1`, 'a.csv');
    expect(wide?.columnCount).toBe(301);
    expect(wide?.header).toHaveLength(MAX_TABLE_COLUMNS);
    expect(wide?.rows[0]).toHaveLength(MAX_TABLE_COLUMNS);
  });
});

describe('sorting a table', () => {
  const column = (cells: string[], direction: 'asc' | 'desc', decimal: '.' | ',' = '.') => {
    const rows = cells.map((cell) => [cell]);
    const [numeric] = numericColumns({ header: ['x'], rows, decimal });
    return sortedRows({ rows, decimal }, { column: 0, direction }, numeric).map(([cell]) => cell);
  };

  it('orders numbers by value, with missing ones last either way', () => {
    const cells = ['10', '-2', 'nan', '1e3', '', '1,200', '.5', '-inf'];
    expect(column(cells, 'asc')).toEqual(['-inf', '-2', '.5', '10', '1e3', '1,200', 'nan', '']);
    expect(column(cells, 'desc')).toEqual(['1,200', '1e3', '10', '.5', '-2', '-inf', 'nan', '']);
  });

  it('reads decimal commas where a file with semicolons has them', () => {
    expect(parseDelimited('a;b\n1.200,5;x', 'a.csv')?.decimal).toBe(',');
    expect(parseDelimited('a;b\n1.5;2', 'a.csv')?.decimal).toBe('.');
    expect(parseDelimited('a,b\n"1,5",2', 'a.csv')?.decimal).toBe('.');
    expect(column(['2', '1,5', '0,125', '1.200,5', '1,25'], 'asc', ',')).toEqual([
      '0,125',
      '1,25',
      '1,5',
      '2',
      '1.200,5',
    ]);
  });

  it('orders words as words, and the numbers within them by value', () => {
    expect(column(['run10', 'Run2', '', 'alpha', '7'], 'asc')).toEqual([
      '7',
      'alpha',
      'Run2',
      'run10',
      '',
    ]);
  });

  it('leaves the rows of the file as they were', () => {
    const rows = [['2'], ['1']];
    const table = { rows, decimal: '.' as const };
    sortedRows(table, { column: 0, direction: 'asc' }, true);
    expect(rows).toEqual([['2'], ['1']]);
    expect(sortedRows(table, null, false)).toBe(rows);
  });

  it('does not call a column of missing values, or of dates, numeric', () => {
    const rows = [
      ['', '2026-01-02', '5%'],
      ['NA', '2026-01-03', ''],
    ];
    expect(numericColumns({ header: ['a', 'b', 'c'], rows, decimal: '.' })).toEqual([
      false,
      false,
      true,
    ]);
  });
});
