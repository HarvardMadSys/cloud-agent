// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { parseDelimited } from './delimitedTable';
import { WorkspaceTable } from './WorkspaceTable';

afterEach(cleanup);

const show = (text: string) =>
  render(<WorkspaceTable name="a.csv" table={parseDelimited(text, 'a.csv')!} />);
const firstCells = () =>
  within(screen.getAllByRole('rowgroup')[1])
    .getAllByRole('row')
    .map((row) => within(row).getAllByRole('cell')[0].textContent);

describe('a table file', () => {
  it('sorts by a column up, then down, then back in the order of the file', () => {
    show('id,name\n10,b\n9,c\n100,a\n');
    const header = screen.getByRole('columnheader', { name: 'id' });
    const press = () => fireEvent.click(within(header).getByRole('button'));

    expect(header).not.toHaveAttribute('aria-sort');
    press();
    expect(header).toHaveAttribute('aria-sort', 'ascending');
    expect(firstCells()).toEqual(['9', '10', '100']);
    press();
    expect(header).toHaveAttribute('aria-sort', 'descending');
    expect(firstCells()).toEqual(['100', '10', '9']);
    press();
    expect(header).not.toHaveAttribute('aria-sort');
    expect(firstCells()).toEqual(['10', '9', '100']);
  });

  it('names a column without a heading by its number', () => {
    show(',score\n0,1\n');
    expect(screen.getByRole('columnheader', { name: 'Column 1' })).toBeInTheDocument();
  });

  it('draws some rows at a time, and says when only the first were loaded', () => {
    show(`n\n${Array.from({ length: 5001 }, (_, row) => `${row}\n`).join('')}`);
    expect(screen.getByText('5,001 rows')).toBeInTheDocument();
    expect(screen.getByText('First 5,000 rows loaded')).toBeInTheDocument();
    expect(firstCells()).toHaveLength(500);
    fireEvent.click(screen.getByRole('button', { name: 'Show 500 more rows' }));
    expect(firstCells()).toHaveLength(1000);
  });
});
