// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { useRef, useState } from 'react';
import { afterEach, expect, it } from 'vitest';

import { useRefocus } from './useRefocus';

afterEach(cleanup);

let refocus!: ReturnType<typeof useRefocus>;
let setRows!: (rows: string[]) => void;

function List({ withFallback = true }: { withFallback?: boolean }) {
  const list = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const [rows, set] = useState(['one', 'two', 'off', 'folded']);
  setRows = set;
  refocus = useRefocus(list, withFallback ? heading : undefined);
  return (
    <>
      <h2 ref={heading} tabIndex={-1}>
        Servers
      </h2>
      <button data-focus="two">Outside the list</button>
      <div ref={list}>
        {rows.map((row) => (
          <div key={row} hidden={row === 'folded'}>
            <button data-focus={row} disabled={row === 'off'}>
              Remove {row}
            </button>
          </div>
        ))}
      </div>
    </>
  );
}

/** Takes the focused row away and asks for focus on `names`, as an action does. */
function remove(row: string, names: string | string[]) {
  act(() => screen.getByRole('button', { name: `Remove ${row}` }).focus());
  act(() => {
    setRows(['one', 'two', 'off', 'folded'].filter((each) => each !== row));
    refocus(names);
  });
}

it('gives focus to the control named, once the one that had it has gone', () => {
  render(<List />);
  remove('one', 'two');
  expect(screen.getByRole('button', { name: 'Remove two' })).toHaveFocus();
});

it('takes the first that can take focus: drawn, not disabled and not folded away', () => {
  render(<List />);
  remove('one', ['gone', 'off', 'folded', 'two']);
  expect(screen.getByRole('button', { name: 'Remove two' })).toHaveFocus();
});

it('falls back where none of them can, and leaves focus on the page without a fallback', () => {
  const { rerender } = render(<List />);
  remove('one', ['gone', 'off']);
  expect(screen.getByRole('heading')).toHaveFocus();
  rerender(<List withFallback={false} />);
  remove('two', []);
  expect(document.body).toHaveFocus();
});

it('leaves focus the owner has moved meanwhile, and asks again for the same name', () => {
  render(<List />);
  const outside = screen.getByRole('button', { name: 'Outside the list' });
  act(() => outside.focus());
  act(() => refocus('one'));
  expect(outside).toHaveFocus();
  act(() => outside.blur());
  expect(document.body).toHaveFocus();
  act(() => refocus('one'));
  expect(screen.getByRole('button', { name: 'Remove one' })).toHaveFocus();
});
