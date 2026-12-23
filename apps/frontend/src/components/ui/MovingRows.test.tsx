// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { arriveInOrder, glideAround } from '@/lib/glide';
import { MovingRows } from './MovingRows';

vi.mock('@/lib/glide', () => ({ glideAround: vi.fn(), arriveInOrder: vi.fn() }));

const glide = vi.mocked(glideAround);
const arrive = vi.mocked(arriveInOrder);

beforeEach(() => vi.clearAllMocks());
afterEach(cleanup);

function List({ rows, note = '' }: { rows: string[] | null; note?: string }) {
  return (
    <MovingRows as="ul" rows={rows} aria-label="Rows">
      {rows?.length === 0 ? <li>None</li> : null}
      {rows?.map((id) => (
        <li key={id}>
          {id}
          {note}
        </li>
      ))}
    </MovingRows>
  );
}

const texts = (rows: readonly (Element | null | undefined)[] | undefined) =>
  rows?.map((row) => row?.textContent);

describe('MovingRows', () => {
  it('leaves the first read alone, and one that brings the same rows', () => {
    const { rerender } = render(<List rows={null} />);
    rerender(<List rows={['a', 'b']} />);
    rerender(<List rows={['a', 'b']} note=" again" />);
    expect(glide).not.toHaveBeenCalled();
    expect(arrive).not.toHaveBeenCalled();
  });

  it('leaves another list alone, as on another project or page', () => {
    const { rerender } = render(<List rows={['a', 'b']} />);
    rerender(<List rows={['c', 'd']} />);
    rerender(<List rows={null} />);
    rerender(<List rows={['e']} />);
    expect(glide).not.toHaveBeenCalled();
  });

  it.each([
    { change: 'a deletion', to: ['a', 'c'], added: [] },
    { change: 'an addition', to: ['a', 'x', 'b', 'c'], added: ['x'] },
    { change: 'another order', to: ['b', 'a', 'c'], added: [] },
    { change: 'the last row going', to: [], added: ['None'] },
  ])('moves the rows it had for $change, and brings in what is new', ({ to, added }) => {
    const { rerender, getByRole } = render(<List rows={['a', 'b', 'c']} />);
    const drawn: unknown[] = [];
    glide.mockImplementationOnce((list, options) => {
      // Before the change: the rows are still where the reader saw them.
      drawn.push(texts([...list!.children]), texts(options?.rows));
    });
    rerender(<List rows={to} />);
    expect(drawn).toEqual([
      ['a', 'b', 'c'],
      ['a', 'b', 'c'],
    ]);
    expect(glide.mock.calls[0]![0]).toBe(getByRole('list', { name: 'Rows' }));
    expect(texts(arrive.mock.calls[0]![0])).toEqual(added);
  });

  it('compares with the rows last drawn, whatever came between', () => {
    const { rerender } = render(<List rows={['a']} />);
    rerender(<List rows={['b']} />);
    expect(glide).not.toHaveBeenCalled();
    rerender(<List rows={['b', 'c']} />);
    expect(glide).toHaveBeenCalledTimes(1);
    expect(texts(arrive.mock.calls[0]![0])).toEqual(['c']);
  });
});
