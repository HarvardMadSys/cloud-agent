// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useRef, useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';

import { press } from '@/test/heldRequest';
import { ShowMore } from './ShowMore';

afterEach(cleanup);

const button = () => screen.getByRole('button');

/** A list that shows `pages` one by one, the newest first with `above`. */
function Paged({ pages, above = false }: { pages: string[][]; above?: boolean }) {
  const list = useRef<HTMLUListElement>(null);
  const [read, setRead] = useState(1);
  const more =
    read < pages.length ? (
      <ShowMore list={list} onClick={() => setRead(read + 1)}>
        Show more
      </ShowMore>
    ) : null;
  const shown = pages.slice(0, read);
  return (
    <>
      <ul ref={list}>
        {above && more ? <li>{more}</li> : null}
        {(above ? shown.reverse() : shown).flat().map((row) => (
          <li key={row}>{row}</li>
        ))}
      </ul>
      {above ? null : more}
    </>
  );
}

const pressMore = async () => {
  press(button());
  await act(async () => {});
};

it('says whether the rest is shown and what it opens, only where it folds again', () => {
  const { rerender } = render(
    <ShowMore open controls="rest" onClick={vi.fn()}>
      Show less
    </ShowMore>,
  );
  expect(button()).toHaveAttribute('aria-expanded', 'true');
  expect(button()).toHaveAttribute('aria-controls', 'rest');
  expect(button()).toHaveAttribute('type', 'button');
  rerender(<ShowMore onClick={vi.fn()}>Show more</ShowMore>);
  expect(button()).not.toHaveAttribute('aria-expanded');
  expect(button()).not.toHaveAttribute('aria-disabled');
});

it('keeps the focus and ignores a press while more is read', () => {
  const read = vi.fn();
  const { rerender } = render(<ShowMore onClick={read}>Show more</ShowMore>);
  press(button());
  rerender(
    <ShowMore busy onClick={read}>
      Loading…
    </ShowMore>,
  );
  expect(button()).toHaveFocus();
  expect(button()).toHaveAttribute('aria-disabled', 'true');
  expect(button()).toBeEnabled();
  fireEvent.click(button());
  expect(read).toHaveBeenCalledTimes(1);
});

it.each(['text', 'button', 'compact', 'row'] as const)(
  'has no hover of its own while more is read, as %s',
  (look) => {
    render(
      <ShowMore busy look={look} onClick={vi.fn()}>
        Loading…
      </ShowMore>,
    );
    // Every hover asks for a control that is `ready:`.
    expect(button().className).not.toMatch(/(?:^|\s)(?:hover|active):/);
  },
);

it('keeps the focus while there is more, then hands it to the first row of the last page', async () => {
  render(<Paged pages={[['a'], ['b'], ['c', 'd']]} />);
  await pressMore();
  expect(screen.getByText('b')).toBeInTheDocument();
  expect(button()).toHaveFocus();
  await pressMore();
  expect(screen.queryByRole('button')).toBeNull();
  expect(screen.getByText('c')).toHaveFocus();
});

it('finds the first new row above the others too', async () => {
  render(
    <Paged
      above
      pages={[
        ['c', 'd'],
        ['a', 'b'],
      ]}
    />,
  );
  await pressMore();
  expect(screen.getByText('a')).toHaveFocus();
});

it('leaves the focus where the reader took it', async () => {
  render(
    <>
      <input aria-label="Elsewhere" />
      <Paged pages={[['a'], ['b']]} />
    </>,
  );
  const elsewhere = screen.getByRole('textbox');
  // A pointer press on a button that Safari does not focus.
  act(() => elsewhere.focus());
  fireEvent.click(button());
  await act(async () => {});
  expect(elsewhere).toHaveFocus();
});

it('says nothing to a list that goes away with it', async () => {
  const { unmount } = render(<Paged pages={[['a'], ['b'], ['c']]} />);
  await pressMore();
  unmount();
  await act(async () => {});
  expect(document.body).toHaveFocus();
});
