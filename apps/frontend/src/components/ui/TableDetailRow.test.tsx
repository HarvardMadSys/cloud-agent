// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TableDetailRow } from './TableDetailRow';

afterEach(cleanup);

function Table({ open, details }: { open: boolean; details: () => string }) {
  return (
    <table>
      <tbody>
        <TableDetailRow open={open} columns={4} id="details" className="p-3">
          {details}
        </TableDetailRow>
      </tbody>
    </table>
  );
}

describe('TableDetailRow', () => {
  it('spans the table and fades in when it is opened, and asks for nothing before', () => {
    const details = vi.fn(() => 'Details');
    const { rerender } = render(<Table open={false} details={details} />);
    expect(screen.queryByRole('row')).toBeNull();
    expect(details).not.toHaveBeenCalled();
    rerender(<Table open details={details} />);
    const cell = screen.getByRole('cell', { name: 'Details' }) as HTMLTableCellElement;
    expect(cell.colSpan).toBe(4);
    expect(cell.className).toContain('p-3');
    expect(cell.className).toContain('ui-enter');
    expect(screen.getByRole('row').id).toBe('details');
    rerender(<Table open={false} details={details} />);
    expect(screen.queryByRole('row')).toBeNull();
  });

  it('is simply there when the page is drawn with it open', () => {
    render(<Table open details={() => 'Details'} />);
    expect(screen.getByRole('cell').className).not.toContain('ui-enter');
  });
});
