// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { RowDisclosureProvider, useRowDisclosure } from './rowDisclosure';

afterEach(cleanup);

function Row({
  name,
  row = 'row',
  byDefault = false,
}: Record<'name', string> & {
  row?: string;
  byDefault?: boolean;
}) {
  const { open, setOpen, arrive } = useRowDisclosure(row, byDefault);
  return (
    <button type="button" aria-expanded={open} data-arrive={arrive} onClick={() => setOpen(!open)}>
      {name}
    </button>
  );
}

const row = (name: string) => screen.getByRole('button', { name });
const open = (name: string) => row(name).getAttribute('aria-expanded') === 'true';
const arrives = (name: string) => row(name).getAttribute('data-arrive') === 'true';

describe('what the reader opened or closed', () => {
  it('is one choice wherever the row is drawn, and arrives only where it was pressed', () => {
    render(
      <RowDisclosureProvider>
        <Row name="transcript" />
        <Row name="pane" />
        <Row name="another" row="another" />
      </RowDisclosureProvider>,
    );
    fireEvent.click(row('transcript'));
    expect([open('transcript'), open('pane'), open('another')]).toEqual([true, true, false]);
    expect([arrives('transcript'), arrives('pane')]).toEqual([true, false]);

    fireEvent.click(row('pane'));
    expect([open('transcript'), open('pane')]).toEqual([false, false]);
    fireEvent.click(row('pane'));
    expect([open('transcript'), open('pane')]).toEqual([true, true]);
    expect([arrives('transcript'), arrives('pane')]).toEqual([false, true]);
  });

  it('outlives a change of the default, and the row being drawn again', () => {
    const view = (shown: boolean, byDefault = false) => (
      <RowDisclosureProvider>
        {shown ? <Row name="row" byDefault={byDefault} /> : null}
      </RowDisclosureProvider>
    );
    const { rerender } = render(view(true, true));
    fireEvent.click(row('row'));
    rerender(view(true, false));
    rerender(view(true, true));
    expect(open('row')).toBe(false);
    fireEvent.click(row('row'));
    rerender(view(false));
    rerender(view(true));
    expect(open('row')).toBe(true);
    expect(arrives('row')).toBe(false);
  });

  it('is kept by the row itself without a provider', () => {
    render(
      <>
        <Row name="one" />
        <Row name="other" />
      </>,
    );
    fireEvent.click(row('one'));
    expect([open('one'), open('other')]).toEqual([true, false]);
    expect(arrives('one')).toBe(true);
  });
});
